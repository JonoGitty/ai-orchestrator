from __future__ import annotations

import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


BASE_DIR = Path(__file__).resolve().parents[2]
RUNTIME_DIR = BASE_DIR / "runtime"
RUNTIME_DIR.mkdir(parents=True, exist_ok=True)

ALLOWLIST_PATH = RUNTIME_DIR / "discord_allowlist.json"
PAIRING_PATH = RUNTIME_DIR / "discord_pair.json"
CHAT_LOG_PATH = RUNTIME_DIR / "discord_chat.jsonl"


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _safe_load_json(path: Path) -> Dict[str, Any]:
    try:
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return {}


def _safe_write_json(path: Path, data: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(str(path), 0o600)
        except Exception:
            pass
    except Exception:
        pass


def append_chat_log(record: Dict[str, Any]) -> None:
    try:
        record = dict(record or {})
        record.setdefault("ts", _now_iso())
        with CHAT_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        try:
            os.chmod(str(CHAT_LOG_PATH), 0o600)
        except Exception:
            pass
    except Exception:
        # best-effort
        pass


@dataclass
class PairedUser:
    user_id: str
    username: str = ""
    paired_at: str = ""


def list_allowlisted_users() -> List[PairedUser]:
    data = _safe_load_json(ALLOWLIST_PATH)
    items = data.get("users") or []
    out: List[PairedUser] = []
    if isinstance(items, list):
        for it in items:
            if not isinstance(it, dict):
                continue
            uid = str(it.get("user_id") or "").strip()
            if not uid:
                continue
            out.append(
                PairedUser(
                    user_id=uid,
                    username=str(it.get("username") or ""),
                    paired_at=str(it.get("paired_at") or ""),
                )
            )
    return out


def is_user_allowlisted(user_id: str) -> bool:
    uid = str(user_id or "").strip()
    if not uid:
        return False
    return any(u.user_id == uid for u in list_allowlisted_users())


def add_allowlisted_user(user_id: str, username: str = "") -> None:
    uid = str(user_id or "").strip()
    if not uid:
        return
    data = _safe_load_json(ALLOWLIST_PATH)
    items = data.get("users") or []
    if not isinstance(items, list):
        items = []
    if any(str(it.get("user_id") or "") == uid for it in items if isinstance(it, dict)):
        return
    items.append({"user_id": uid, "username": str(username or ""), "paired_at": _now_iso()})
    data["users"] = items
    _safe_write_json(ALLOWLIST_PATH, data)


def remove_allowlisted_user(user_id: str) -> bool:
    uid = str(user_id or "").strip()
    if not uid:
        return False
    data = _safe_load_json(ALLOWLIST_PATH)
    items = data.get("users") or []
    if not isinstance(items, list):
        return False
    before = len(items)
    items = [it for it in items if not (isinstance(it, dict) and str(it.get("user_id") or "") == uid)]
    if len(items) == before:
        return False
    data["users"] = items
    _safe_write_json(ALLOWLIST_PATH, data)
    return True


def create_pairing_code(ttl_seconds: int = 600) -> str:
    ttl = max(30, min(int(ttl_seconds or 0), 3600))
    code = secrets.token_urlsafe(6).replace("-", "").replace("_", "")[:8]
    _safe_write_json(PAIRING_PATH, {"code": code, "expires_at": time.time() + ttl})
    return code


def validate_pairing_code(code: str) -> bool:
    raw = str(code or "").strip()
    if not raw:
        return False
    data = _safe_load_json(PAIRING_PATH)
    expected = str(data.get("code") or "").strip()
    try:
        expires_at = float(data.get("expires_at") or 0)
    except Exception:
        expires_at = 0.0
    if not expected or time.time() > expires_at:
        return False
    # constant-time compare
    return secrets.compare_digest(raw, expected)


def clear_pairing_code() -> None:
    try:
        if PAIRING_PATH.exists():
            PAIRING_PATH.unlink()
    except Exception:
        pass

