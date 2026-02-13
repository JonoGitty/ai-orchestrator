from __future__ import annotations

from pathlib import Path
import shutil
from typing import Any, Dict, List


def run_cmd_stub(cmd: List[str], mode: str = "read") -> Dict[str, Any]:
    print(f"[run_cmd_stub] mode={mode} cmd={cmd}")
    return {"ok": True, "cmd": cmd, "mode": mode}


def main() -> None:
    base_dir = Path(__file__).resolve().parents[1]
    env = {
        "BASE_DIR": base_dir,
        "run_cmd": run_cmd_stub,
    }
    from plugins.uicontrol.plugin import get_plugin

    plugin = get_plugin(env)
    cache: List[Any] = []

    plugin.handle_command("/uicontrol status", cache)
    plugin.handle_command("/uicontrol shot --json", cache)
    if shutil.which("tesseract"):
        plugin.handle_command("/uicontrol ocr --json", cache)
    else:
        print("[skip] tesseract not found; skipping OCR test")


if __name__ == "__main__":
    main()
