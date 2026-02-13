#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import queue
import random
import socket
import string
import subprocess
import threading
import time
import sys
from dataclasses import dataclass, asdict
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config import get_config
RUNTIME_DIR = BASE_DIR / "runtime"
RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
RUN_EVENTS_PATH = RUNTIME_DIR / "starky_run_events.jsonl"
_audit_lock = threading.Lock()

# Event schema
# { timestamp, run_id, stage, message, level, data, command?, cwd?, exit_code? }


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _gen_id(prefix: str) -> str:
    s = ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))
    return f"{prefix}_{s}"


def _append_jsonl(path: Path, record: Dict[str, Any]) -> None:
    try:
        line = json.dumps(record, ensure_ascii=False)
        with _audit_lock:
            fd = os.open(str(path), os.O_APPEND | os.O_CREAT | os.O_WRONLY)
            try:
                with os.fdopen(fd, "a", encoding="utf-8", newline="\n") as handle:
                    handle.write(line + "\n")
            finally:
                try:
                    os.chmod(str(path), 0o600)
                except Exception:
                    pass
    except Exception:
        # Audit logging should never break the bridge
        pass


@dataclass
class Event:
    timestamp: str
    run_id: str
    stage: str
    message: str
    level: str = "info"
    data: Dict[str, Any] | None = None
    command: str | None = None
    cwd: str | None = None
    exit_code: int | None = None


@dataclass
class ApprovalRequest:
    id: str
    timestamp: str
    run_id: str | None
    cmd_str: str
    cmd: List[str] | None
    cwd: str
    risk: str = "medium"


def _sanitize_actor(actor: Any) -> Dict[str, str]:
    """Normalize actor metadata (best-effort, never raises)."""
    if isinstance(actor, dict):
        out = {}
        for k in ("platform", "user_id", "username", "display", "email"):
            v = actor.get(k)
            if v is None:
                continue
            out[k] = str(v)
        return out
    if actor is None:
        return {}
    return {"display": str(actor)}


class State:
    def __init__(self) -> None:
        self.token = _gen_id("tok")
        self.port = 0
        self.lock = threading.RLock()
        self.runs: Dict[str, Dict[str, Any]] = {}
        # per-run event buffer
        self.events: Dict[str, List[Dict[str, Any]]] = {}
        # global approval waiting map: id -> Condition, decision, and request info
        self.approvals_wait: Dict[str, Tuple[threading.Condition, Dict[str, Any], ApprovalRequest]] = {}
        self.approval_events: List[Dict[str, Any]] = []
        # run queue and runner
        self.run_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self.runner_started = False

    def post_event(self, run_id: str, ev: Dict[str, Any]) -> None:
        with self.lock:
            self.events.setdefault(run_id, []).append(ev)
        _append_jsonl(RUN_EVENTS_PATH, ev)

    def list_runs(self) -> List[Dict[str, Any]]:
        with self.lock:
            out = []
            for rid, r in self.runs.items():
                out.append({"run_id": rid, **{k: v for k, v in r.items() if k != "proc"}})
            return out


STATE = State()


def run_worker() -> None:
    while True:
        job = STATE.run_queue.get()
        if not isinstance(job, dict):
            continue
        run_id = job.get("run_id")
        cmd = job.get("cmd")
        env = job.get("env")
        cwd = job.get("cwd")
        prompt = job.get("prompt") or ''
        ui_target = job.get("ui_target") or ''
        ui_panel = job.get("ui_panel") or ''
        origin = str(job.get("origin") or "").strip()
        actor = _sanitize_actor(job.get("actor"))
        try:
            # Update run to running
            with STATE.lock:
                if run_id in STATE.runs:
                    STATE.runs[run_id]["started"] = _now_iso()
                    STATE.runs[run_id]["status"] = "running"
            STATE.post_event(
                run_id,
                asdict(
                    Event(
                        timestamp=_now_iso(),
                        run_id=run_id,
                        stage="start",
                        message=f"Run started: {prompt}",
                        level="info",
                        data={
                            "cmd": cmd,
                            "cwd": cwd,
                            "ui_target": ui_target,
                            "ui_panel": ui_panel,
                            "origin": origin,
                            "actor": actor,
                        },
                    )
                ),
            )
            # Launch
            proc = subprocess.Popen(
                cmd,
                cwd=str(cwd),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
            # Stream
            assert proc.stdout is not None
            for line in proc.stdout:
                msg = line.rstrip("\n")
                ev = asdict(Event(timestamp=_now_iso(), run_id=run_id, stage="log", message=msg, level="info"))
                STATE.post_event(run_id, ev)
        except Exception as e:
            STATE.post_event(run_id, asdict(Event(timestamp=_now_iso(), run_id=run_id, stage="error", message=str(e), level="error")))
            rc = -1
        else:
            rc = proc.wait()
        status = "success" if rc == 0 else "failed"
        with STATE.lock:
            if run_id in STATE.runs:
                STATE.runs[run_id]["status"] = status
                STATE.runs[run_id]["exit_code"] = rc
                STATE.runs[run_id]["ended"] = _now_iso()
        STATE.post_event(run_id, asdict(Event(timestamp=_now_iso(), run_id=run_id, stage="end", message=f"Run ended rc={rc}", level="info", exit_code=rc)))
        STATE.run_queue.task_done()


class BridgeHandler(BaseHTTPRequestHandler):
    server_version = "StarkyBridge/0.1"

    def _auth(self) -> bool:
        auth = self.headers.get("Authorization", "")
        return auth == f"Bearer {STATE.token}"

    def _send_json(self, obj: Any, code: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _parse_json(self) -> Dict[str, Any]:
        ln = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(ln) if ln else b""
        try:
            return json.loads(body.decode("utf-8")) if body else {}
        except Exception:
            return {}

    # Routes
    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()
        return

    def do_GET(self) -> None:  # noqa: N802
        if not self._auth():
            self._send_json({"error": "unauthorized"}, 401)
            return
        parsed_path = self.path.split("?", 1)[0]
        if parsed_path.startswith("/v1/runs/") and parsed_path.endswith("/events"):
            parts = parsed_path.split("/")
            try:
                rid = parts[3]
            except Exception:
                self._send_json({"error": "bad run id"}, 400)
                return
            # Optional query ?since=n
            since = 0
            if "?" in self.path:
                try:
                    qs = self.path.split("?", 1)[1]
                    for kv in qs.split("&"):
                        if kv.startswith("since="):
                            since = int(kv.split("=", 1)[1])
                except Exception:
                    since = 0
            with STATE.lock:
                buf = STATE.events.get(rid, [])
                if since < 0:
                    since = 0
                data = {"events": buf[since:], "next": len(buf)}
            self._send_json(data)
            return
        if self.path == "/v1/status":
            cfg = get_config()
            self._send_json({
                "behavior": {
                    "hummingbird_default": bool(cfg.behavior.hummingbird_default),
                    "hummingbird_auto_run": bool(cfg.behavior.hummingbird_auto_run),
                    "hummingbird_background": bool(cfg.behavior.hummingbird_background),
                    "hummingbird_verbose": bool(cfg.behavior.hummingbird_verbose),
                    "hummingbird_progress_dots": bool(cfg.behavior.hummingbird_progress_dots),
                    "hummingbird_dots_delay": float(cfg.behavior.hummingbird_dots_delay),
                    "hummingbird_auto_approve": bool(cfg.behavior.hummingbird_auto_approve),
                    "starky_internet_policy": str(cfg.behavior.starky_internet_policy),
                    "starky_appgen_target": str(cfg.behavior.starky_appgen_target),
                },
                "security": {
                    "allow_ui_control": bool(cfg.security.allow_ui_control),
                    "auto_arm_ui_control": bool(cfg.security.auto_arm_ui_control),
                },
            })
            return
        if self.path == "/v1/runs":
            self._send_json({"runs": STATE.list_runs()})
            return
        # Default
        self._send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        if not self._auth():
            self._send_json({"error": "unauthorized"}, 401)
            return
        if self.path == "/v1/run":
            payload = self._parse_json()
            prompt = str(payload.get("prompt", "")).strip()
            context = str(payload.get("context", "")).strip()
            opts = payload.get("options", {}) or {}
            ui_target = str(opts.get("ui_target") or "").strip()
            ui_panel = str(opts.get("ui_panel") or "").strip()
            origin = str(opts.get("origin") or "").strip()
            actor = _sanitize_actor(opts.get("actor"))
            if not prompt:
                self._send_json({"error": "prompt required"}, 400)
                return
            prompt_full = prompt
            if context and not prompt.lstrip().startswith("/"):
                prompt_full = f"[StarkyGUI context]\n{context}\n\nUser request:\n{prompt}"
            run_id = _gen_id("run")
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            # Ensure UTF-8 console encoding so Unicode logs don't break on Windows
            env.setdefault("PYTHONIOENCODING", "utf-8")
            env["ORCHESTRATOR_APPROVAL_URL"] = f"http://127.0.0.1:{STATE.port}"
            env["ORCHESTRATOR_TOKEN"] = STATE.token
            env["ORCH_RUN_ID"] = run_id
            if origin:
                env["ORCH_ORIGIN"] = origin
            if actor:
                env["ORCH_ACTOR_PLATFORM"] = actor.get("platform", "")
                env["ORCH_ACTOR_ID"] = actor.get("user_id", "")
                env["ORCH_ACTOR_NAME"] = actor.get("username", actor.get("display", ""))
            if context:
                env["ORCH_UI_CONTEXT"] = context
            if ui_target:
                env["ORCH_UI_TARGET"] = ui_target
            if ui_panel:
                env["ORCH_UI_PANEL"] = ui_panel
            if ui_target == "starky":
                env.setdefault("ORCH_HB_WAIT", "300")
            # Build command: call orchestrator.py with prompt as argv
            py = os.environ.get("PYTHON_EXECUTABLE")
            if not py:
                venv = os.environ.get("VIRTUAL_ENV")
                if venv:
                    if os.name == "nt":
                        venv_py = os.path.join(venv, "Scripts", "python.exe")
                    else:
                        venv_py = os.path.join(venv, "bin", "python")
                    if os.path.exists(venv_py):
                        py = venv_py
            if not py:
                py = sys.executable or "python"
            cmd = [py, str(BASE_DIR / "orchestrator.py"), prompt_full]
            # Optional flags mapping
            if opts.get("verbose"):
                cmd.append("--verbose")
            controller = str(opts.get("controller") or "").strip().lower()
            if controller == "sparrow":
                cmd.append("--sparrow")
            elif controller == "hummingbird":
                cmd.append("--hummingbird")
            elif controller == "classic":
                cmd.append("--classic")
            else:
                if opts.get("sparrow"):
                    cmd.append("--sparrow")
                elif opts.get("hummingbird"):
                    cmd.append("--hummingbird")
            with STATE.lock:
                STATE.runs[run_id] = {
                    "cmd": cmd,
                    "cwd": str(BASE_DIR),
                    "queued": _now_iso(),
                    "status": "queued",
                    "prompt": prompt,
                    "context": context,
                    "ui_target": ui_target or None,
                    "ui_panel": ui_panel or None,
                    "origin": origin or None,
                    "actor": actor or None,
                }
                STATE.events[run_id] = []
            # Enqueue job and start runner if needed
            STATE.run_queue.put({
                "run_id": run_id,
                "cmd": cmd,
                "env": env,
                "cwd": str(BASE_DIR),
                "prompt": prompt,
                "ui_target": ui_target,
                "ui_panel": ui_panel,
                "origin": origin,
                "actor": actor,
            })
            if not STATE.runner_started:
                STATE.runner_started = True
                threading.Thread(target=run_worker, daemon=True).start()
            self._send_json({"run_id": run_id})
            return

        if self.path == "/v1/approve":
            payload = self._parse_json()
            # Expect: timestamp, run_id, cmd_str, cmd, cwd, env_keys, risk
            req = ApprovalRequest(
                id=_gen_id("apr"),
                timestamp=str(payload.get("timestamp") or _now_iso()),
                run_id=payload.get("run_id"),
                cmd_str=str(payload.get("cmd_str")),
                cmd=list(payload.get("cmd")) if payload.get("cmd") else None,
                cwd=str(payload.get("cwd")),
                risk=str(payload.get("risk") or "medium"),
            )
            cond = threading.Condition()
            with STATE.lock:
                STATE.approvals_wait[req.id] = (cond, {}, req)
                # also publish as an event on the related run, if any
                origin = ""
                actor = {}
                if req.run_id:
                    meta = STATE.runs.get(str(req.run_id)) or {}
                    origin = str(meta.get("origin") or "")
                    actor = _sanitize_actor(meta.get("actor"))
                ev = {
                    "type": "approval_request",
                    "id": req.id,
                    "timestamp": req.timestamp,
                    "run_id": req.run_id,
                    "cmd_str": req.cmd_str,
                    "cwd": req.cwd,
                    "risk": req.risk,
                    "origin": origin or None,
                    "actor": actor or None,
                }
                if req.run_id:
                    STATE.post_event(req.run_id, ev)
                else:
                    _append_jsonl(RUN_EVENTS_PATH, ev)
                STATE.approval_events.append(ev)
            # Wait for decision up to 5 minutes
            with cond:
                cond.wait(timeout=300)
                _, info, _ = STATE.approvals_wait.get(req.id, (cond, {}, req))
            allow = bool(info.get("allow"))
            reason = str(info.get("reason") or "timeout") if "allow" not in info else str(info.get("reason") or "user")
            # Cleanup
            with STATE.lock:
                STATE.approvals_wait.pop(req.id, None)
            if reason == "timeout":
                ev = {
                    "type": "approval_decision",
                    "id": req.id,
                    "timestamp": _now_iso(),
                    "run_id": req.run_id,
                    "cmd_str": req.cmd_str,
                    "cwd": req.cwd,
                    "allow": False,
                    "reason": "timeout",
                    "origin": origin or None,
                    "actor": actor or None,
                }
                if req.run_id:
                    STATE.post_event(req.run_id, ev)
                else:
                    _append_jsonl(RUN_EVENTS_PATH, ev)
            self._send_json({"allow": allow})
            return

        if self.path == "/v1/approve_decision":
            payload = self._parse_json()
            req_id = str(payload.get("id"))
            allow = bool(payload.get("allow"))
            with STATE.lock:
                tup = STATE.approvals_wait.get(req_id)
            if not tup:
                self._send_json({"error": "unknown request"}, 404)
                return
            cond, info, req = tup
            with cond:
                info["allow"] = allow
                info["reason"] = "user"
                cond.notify_all()
            origin = ""
            actor = {}
            if req.run_id:
                with STATE.lock:
                    meta = STATE.runs.get(str(req.run_id)) or {}
                origin = str(meta.get("origin") or "")
                actor = _sanitize_actor(meta.get("actor"))
            ev = {
                "type": "approval_decision",
                "id": req.id,
                "timestamp": _now_iso(),
                "run_id": req.run_id,
                "cmd_str": req.cmd_str,
                "cwd": req.cwd,
                "allow": allow,
                "reason": "user",
                "origin": origin or None,
                "actor": actor or None,
            }
            if req.run_id:
                STATE.post_event(req.run_id, ev)
            else:
                _append_jsonl(RUN_EVENTS_PATH, ev)
            self._send_json({"ok": True})
            return

        if self.path == "/v1/simulate_run":
            # Generate a fake run with staged events for UI testing
            payload = self._parse_json()
            prompt = str(payload.get("prompt", "Build a hello world app"))
            run_id = _gen_id("run")
            with STATE.lock:
                STATE.runs[run_id] = {
                    "cmd": ["simulate"],
                    "cwd": str(BASE_DIR),
                    "started": _now_iso(),
                    "status": "running",
                    "proc": None,
                }
                STATE.events[run_id] = []
            stages = [
                ("plan", "Planning steps"),
                ("generate", "Generating code"),
                ("install", "Installing deps"),
                ("run", "Starting app"),
                ("tests", "Running tests"),
                ("finalize", "Packaging artifacts"),
            ]

            def simulate() -> None:
                STATE.post_event(run_id, asdict(Event(timestamp=_now_iso(), run_id=run_id, stage="start", message=f"Run started: {prompt}", level="info")))
                for stg, msg in stages:
                    STATE.post_event(run_id, asdict(Event(timestamp=_now_iso(), run_id=run_id, stage=stg, message=msg, level="info")))
                    time.sleep(0.8)
                    if stg == "install":
                        # Issue an approval request
                        req = {
                            "timestamp": _now_iso(),
                            "run_id": run_id,
                            "cmd_str": "pip install -r requirements.txt",
                            "cmd": ["pip","install","-r","requirements.txt"],
                            "cwd": str(BASE_DIR),
                            "risk": "medium",
                        }
                        # Mimic the same behavior as runner by calling our own endpoint in a thread
                        def ask():
                            import urllib.request
                            import urllib.parse
                            data = json.dumps(req).encode("utf-8")
                            req_u = urllib.request.Request(
                                url=f"http://127.0.0.1:{STATE.port}/v1/approve",
                                data=data,
                                method="POST",
                                headers={"Content-Type": "application/json", "Authorization": f"Bearer {STATE.token}"},
                            )
                            with urllib.request.urlopen(req_u, timeout=300) as resp:
                                resp.read()
                        threading.Thread(target=ask, daemon=True).start()
                    # Add a log line
                    STATE.post_event(run_id, asdict(Event(timestamp=_now_iso(), run_id=run_id, stage="log", message=f"{stg}: ok", level="info")))
                with STATE.lock:
                    STATE.runs[run_id]["status"] = "success"
                    STATE.runs[run_id]["ended"] = _now_iso()
                STATE.post_event(run_id, asdict(Event(timestamp=_now_iso(), run_id=run_id, stage="end", message="Run finished", level="info", exit_code=0)))

            threading.Thread(target=simulate, daemon=True).start()
            self._send_json({"run_id": run_id})
            return

        self._send_json({"error": "not found"}, 404)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        # Keep server quiet; logs go via events
        pass


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="StarkyGUI Orchestrator Bridge")
    parser.add_argument("--port", type=int, default=0, help="Port to listen on (0 = auto)")
    args = parser.parse_args()

    STATE.port = args.port or find_free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", STATE.port), BridgeHandler)
    # Print a ready line for the extension to parse
    print(f"BRIDGE_READY port={STATE.port} token={STATE.token}")
    print(flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
