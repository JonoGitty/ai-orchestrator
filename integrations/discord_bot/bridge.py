from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


BASE_DIR = Path(__file__).resolve().parents[2]
RUNTIME_DIR = BASE_DIR / "runtime"
BRIDGE_PATH = RUNTIME_DIR / "bridge.json"


@dataclass
class BridgeState:
    url: str
    token: str


def load_bridge_state() -> Optional[BridgeState]:
    try:
        if not BRIDGE_PATH.exists():
            return None
        obj = json.loads(BRIDGE_PATH.read_text(encoding="utf-8") or "{}")
        url = str(obj.get("url") or "").strip()
        token = str(obj.get("token") or "").strip()
        if not url or not token:
            return None
        return BridgeState(url=url.rstrip("/"), token=token)
    except Exception:
        return None


def _req(
    bridge: BridgeState,
    method: str,
    path: str,
    payload: Dict[str, Any] | None = None,
    timeout: float = 15.0,
) -> Tuple[int, str]:
    url = urllib.parse.urljoin(bridge.url + "/", path.lstrip("/"))
    data = None
    headers = {"Authorization": f"Bearer {bridge.token}"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url=url, data=data, method=method.upper(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), body
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        return int(e.code or 0), body
    except Exception as e:
        return 0, str(e)


def start_run(
    bridge: BridgeState,
    prompt: str,
    *,
    controller: str = "hummingbird",
    ui_target: str = "",
    ui_panel: str = "",
    origin: str = "discord",
    actor: Dict[str, str] | None = None,
) -> Tuple[str, str]:
    payload = {
        "prompt": str(prompt or ""),
        "context": "",
        "options": {
            "controller": controller,
            "ui_target": ui_target,
            "ui_panel": ui_panel,
            "origin": origin,
            "actor": actor or {},
        },
    }
    status, body = _req(bridge, "POST", "/v1/run", payload=payload, timeout=20.0)
    if status != 200:
        return "", f"Bridge error {status}: {body}".strip()
    try:
        obj = json.loads(body or "{}")
        run_id = str(obj.get("run_id") or "").strip()
        return run_id, ""
    except Exception:
        return "", "Bridge returned invalid JSON."


def poll_events(
    bridge: BridgeState,
    run_id: str,
    since: int,
    *,
    timeout: float = 15.0,
) -> Tuple[List[Dict[str, Any]], int, str]:
    rid = str(run_id or "").strip()
    if not rid:
        return [], since, "missing run_id"
    path = f"/v1/runs/{urllib.parse.quote(rid)}/events?since={int(max(0, since))}"
    status, body = _req(bridge, "GET", path, payload=None, timeout=timeout)
    if status != 200:
        return [], since, f"Bridge error {status}: {body}".strip()
    try:
        obj = json.loads(body or "{}")
        events = obj.get("events") or []
        next_idx = int(obj.get("next") or since)
        if not isinstance(events, list):
            events = []
        return [e for e in events if isinstance(e, dict)], next_idx, ""
    except Exception:
        return [], since, "Bridge returned invalid JSON."


def decide_approval(bridge: BridgeState, approval_id: str, allow: bool) -> Tuple[bool, str]:
    payload = {"id": str(approval_id or ""), "allow": bool(allow)}
    status, body = _req(bridge, "POST", "/v1/approve_decision", payload=payload, timeout=15.0)
    if status != 200:
        return False, f"Bridge error {status}: {body}".strip()
    return True, ""

