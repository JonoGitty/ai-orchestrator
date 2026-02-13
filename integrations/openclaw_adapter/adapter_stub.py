from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple


BASE_DIR = Path(__file__).resolve().parents[2]
RUNTIME_DIR = BASE_DIR / "runtime"
BRIDGE_STATE_PATH = RUNTIME_DIR / "bridge.json"
GATEWAY_AUDIT_PATH = RUNTIME_DIR / "openclaw_gateway.jsonl"


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _append_gateway_audit(event: Dict[str, Any]) -> None:
    try:
        record = dict(event or {})
        record.setdefault("ts", _now_iso())
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        with GATEWAY_AUDIT_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        try:
            os.chmod(str(GATEWAY_AUDIT_PATH), 0o600)
        except Exception:
            pass
    except Exception:
        # Gateway audit should never break planner flow.
        pass


def _safe_json_load(path: Path) -> Dict[str, Any]:
    try:
        if not path.exists():
            return {}
        raw = path.read_text(encoding="utf-8") or "{}"
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _sanitize_actor(actor: Dict[str, Any] | None) -> Dict[str, str]:
    src = actor or {}
    if not isinstance(src, dict):
        return {"display": str(src)}
    out: Dict[str, str] = {}
    for key in ("platform", "user_id", "username", "display", "email"):
        val = src.get(key)
        if val is None:
            continue
        out[key] = str(val)
    return out


class StarkyGateway:
    """Planner-only adapter to Tool_Factory orchestrator bridge.

    OpenClaw (or any planner) should call only this gateway; it never executes
    raw OS commands itself.
    """

    def __init__(self, bridge_url: str, bridge_token: str, *, timeout: float = 20.0) -> None:
        self.bridge_url = str(bridge_url or "").strip().rstrip("/")
        self.bridge_token = str(bridge_token or "").strip()
        self.timeout = float(timeout or 20.0)
        if not self.bridge_url or not self.bridge_token:
            raise ValueError("Bridge URL/token missing. Start bridge and ensure runtime/bridge.json exists.")

    @classmethod
    def from_bridge_file(cls, path: Path | None = None, *, timeout: float = 20.0) -> "StarkyGateway":
        bridge_path = path or BRIDGE_STATE_PATH
        data = _safe_json_load(bridge_path)
        url = str(data.get("url") or "").strip()
        token = str(data.get("token") or "").strip()
        return cls(url, token, timeout=timeout)

    def _request(
        self,
        method: str,
        path: str,
        payload: Dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Tuple[int, str]:
        url = urllib.parse.urljoin(self.bridge_url + "/", path.lstrip("/"))
        headers = {"Authorization": f"Bearer {self.bridge_token}"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url=url, method=method.upper(), headers=headers, data=body)
        try:
            with urllib.request.urlopen(req, timeout=float(timeout or self.timeout)) as resp:
                return int(getattr(resp, "status", 0)), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as err:
            try:
                msg = err.read().decode("utf-8", errors="replace")
            except Exception:
                msg = str(err)
            return int(getattr(err, "code", 0) or 0), msg
        except Exception as exc:
            return 0, str(exc)

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Tuple[int, Dict[str, Any]]:
        code, text = self._request(method, path, payload=payload, timeout=timeout)
        try:
            obj = json.loads(text or "{}")
            if not isinstance(obj, dict):
                obj = {"raw": text}
        except Exception:
            obj = {"raw": text}
        return code, obj

    def status(self) -> Dict[str, Any]:
        code, obj = self._request_json("GET", "/v1/status", None, timeout=6.0)
        out = {"ok": code == 200, "code": code, "bridge_url": self.bridge_url}
        out.update(obj)
        _append_gateway_audit({"op": "status", "ok": out["ok"], "code": code})
        return out

    def run(
        self,
        prompt: str,
        origin: str = "openclaw",
        actor: Dict[str, Any] | None = None,
        *,
        ui_target: str = "",
        ui_panel: str = "",
        controller: str = "hummingbird",
    ) -> str:
        user_prompt = str(prompt or "").strip()
        if not user_prompt:
            raise ValueError("prompt is required")
        actor_norm = _sanitize_actor(actor)
        if "platform" not in actor_norm:
            actor_norm["platform"] = "openclaw"
        payload = {
            "prompt": user_prompt,
            "context": "",
            "options": {
                "controller": str(controller or "hummingbird"),
                "ui_target": str(ui_target or ""),
                "ui_panel": str(ui_panel or ""),
                "origin": str(origin or "openclaw"),
                "actor": actor_norm,
            },
        }
        code, obj = self._request_json("POST", "/v1/run", payload)
        run_id = str(obj.get("run_id") or "").strip()
        ok = code == 200 and bool(run_id)
        _append_gateway_audit(
            {
                "op": "run",
                "ok": ok,
                "code": code,
                "run_id": run_id,
                "origin": payload["options"]["origin"],
                "actor": actor_norm,
            }
        )
        if not ok:
            raise RuntimeError(f"Bridge run failed ({code}): {obj}")
        return run_id

    def events(self, run_id: str, since: int = 0) -> Dict[str, Any]:
        rid = str(run_id or "").strip()
        if not rid:
            raise ValueError("run_id is required")
        index = max(0, int(since or 0))
        code, obj = self._request_json("GET", f"/v1/runs/{urllib.parse.quote(rid)}/events?since={index}")
        ok = code == 200
        _append_gateway_audit(
            {
                "op": "events",
                "ok": ok,
                "code": code,
                "run_id": rid,
                "since": index,
                "count": len(obj.get("events") or []) if isinstance(obj.get("events"), list) else 0,
            }
        )
        if not ok:
            raise RuntimeError(f"Bridge events failed ({code}): {obj}")
        return obj

    def approve(self, approval_id: str, allow: bool) -> bool:
        req_id = str(approval_id or "").strip()
        if not req_id:
            raise ValueError("approval_id is required")
        payload = {"id": req_id, "allow": bool(allow)}
        code, obj = self._request_json("POST", "/v1/approve_decision", payload)
        ok = code == 200 and bool(obj.get("ok"))
        _append_gateway_audit({"op": "approve", "ok": ok, "code": code, "id": req_id, "allow": bool(allow)})
        return ok

    def watch(
        self,
        run_id: str,
        *,
        since: int = 0,
        interval: float = 1.0,
        timeout: float = 300.0,
    ) -> Iterable[Dict[str, Any]]:
        rid = str(run_id or "").strip()
        if not rid:
            raise ValueError("run_id is required")
        idx = max(0, int(since or 0))
        started = time.time()
        while True:
            data = self.events(rid, idx)
            events = data.get("events") or []
            next_idx = int(data.get("next") or idx)
            if isinstance(events, list):
                for ev in events:
                    if isinstance(ev, dict):
                        yield ev
                        stage = str(ev.get("stage") or "")
                        etype = str(ev.get("type") or "")
                        if stage in {"end", "error"}:
                            return
                        if etype == "run_end":
                            return
            idx = max(idx, next_idx)
            if timeout > 0 and (time.time() - started) > timeout:
                return
            time.sleep(max(0.2, float(interval or 1.0)))
