#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

# Allow running without package install
BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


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


def main() -> int:
    """
    Headless runner for orchestrator_bridge.

    StarkyGUI normally starts the bridge and writes runtime/bridge.json.
    For remote-only usage (e.g., Discord bot on a headless machine), this script
    starts the bridge directly and writes the state file.
    """
    from http.server import ThreadingHTTPServer

    from orchestrator_bridge.server import BridgeHandler, STATE, find_free_port

    ap = argparse.ArgumentParser(description="Run Starky orchestrator bridge (writes runtime/bridge.json).")
    ap.add_argument("--port", type=int, default=0, help="Port to listen on (0 = auto)")
    ap.add_argument("--force", action="store_true", help="Start a new bridge even if one is already running")
    args = ap.parse_args()

    # If StarkyGUI already started a bridge, reuse it (don't clobber runtime/bridge.json)
    # unless the user explicitly forces a new instance.
    if not args.force:
        try:
            state_path = BASE_DIR / "runtime" / "bridge.json"
            if state_path.exists():
                obj = json.loads(state_path.read_text(encoding="utf-8") or "{}")
                url = str(obj.get("url") or "").strip()
                token = str(obj.get("token") or "").strip()
                if _bridge_alive(url, token):
                    print(f"Bridge already running at {url} (reuse). Use --force to start a new one.")
                    return 0
        except Exception:
            pass

    STATE.port = int(args.port or 0) or find_free_port()

    # Persist the bridge URL + token for local clients (Discord bot, StarkyGUI, etc.).
    try:
        state_path = BASE_DIR / "runtime" / "bridge.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps(
                {"url": f"http://127.0.0.1:{STATE.port}", "token": STATE.token, "updated_at": time.time()},
                ensure_ascii=True,
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass

    httpd = ThreadingHTTPServer(("127.0.0.1", STATE.port), BridgeHandler)
    print(f"BRIDGE_READY port={STATE.port} token={STATE.token}")
    print(flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
