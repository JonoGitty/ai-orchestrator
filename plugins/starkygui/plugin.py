from __future__ import annotations

import sys
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Tuple

PLUGIN_NAME = "starkygui"
ABOUT = "Launch and manage the StarkyGUI mission-control UI."


class StarkyGUIPlugin:
    name = "starkygui"
    about = "Launch and manage the StarkyGUI mission-control UI."

    def __init__(self, env: Dict[str, Any]) -> None:
        self.env = env
        self.BASE_DIR: Path = env.get("BASE_DIR")  # type: ignore[assignment]
        self.run_cmd = env.get("run_cmd")
        self.spawn_cmd = env.get("spawn_cmd")

    # ----- Command handling -----
    def handle_command(self, line: str, cache: List[Path]) -> Tuple[bool, List[Path]]:  # noqa: ARG002
        if not line.startswith("/starkygui"):
            return False, cache
        try:
            parts = line.split()
            if len(parts) > 1 and parts[1].lower() == "install":
                try:
                    res = self.run_cmd([sys.executable, "-m", "pip", "install", "PySide6", "PySide6-QtWebEngine", "PySide6-QtMultimedia"], mode="write")
                    if res.get("rc") == 0:
                        print("PySide6 + QtWebEngine + QtMultimedia installed.")
                    else:
                        print("Install failed. See logs.")
                except Exception as e:  # pragma: no cover - best effort
                    print(f"Install error: {e}")
                return True, cache
            if len(parts) > 1 and parts[1].lower() == "vs":
                script = self.BASE_DIR / "scripts" / "launch_starkygui.py"
                if script.exists():
                    print("Building and opening StarkyGUI VS Code extension (dev host)…")
                    subprocess.Popen([sys.executable, str(script), "--open"], cwd=str(self.BASE_DIR))
                    print("If VS Code opens, look for the StarkyGUI activity and Dashboard.")
                else:
                    print("VS Code launcher not found.")
                return True, cache
            want_desktop = len(parts) > 1 and parts[1].lower() == "desktop"
            if want_desktop:
                try:
                    import PySide6  # type: ignore
                except Exception:
                    print("PySide6 not installed. Run '/starkygui install' first.")
                    return True, cache
                print("Launching StarkyGUI desktop (PySide6)…")
                subprocess.Popen([sys.executable, "-m", "starkygui_app.main"], cwd=str(self.BASE_DIR))
                print("StarkyGUI desktop started.")
                return True, cache
            # Default: web UI
            try:
                import PySide6  # type: ignore
                from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
            except Exception:
                print("QtWebEngine not installed. Run '/starkygui install' first.")
                return True, cache
            print("Launching StarkyGUI web shell (QtWebEngine)…")
            subprocess.Popen([sys.executable, "-m", "starkygui_app.web_main"], cwd=str(self.BASE_DIR))
            print("StarkyGUI web shell started.")
        except Exception as e:  # pragma: no cover - defensive
            print(f"StarkyGUI launch error: {e}")
        return True, cache

    # ----- Natural intents -----
    def handle_natural(self, text: str) -> bool:
        low = (text or "").strip().lower()
        if low in {"open gui","launch gui","start gui","gui","open starkygui","launch starkygui"}:
            try:
                # Launch StarkyGUI web shell (QtWebEngine)
                subprocess.Popen([sys.executable, "-m", "starkygui_app.web_main"], cwd=str(self.BASE_DIR))
                print("Launched StarkyGUI web shell.")
            except Exception as e:
                print(f"StarkyGUI launch error: {e}")
            return True
        return False

    # ----- Help text -----
    def print_help_topic(self, topic: str) -> bool:
        if (topic or "").strip().lower() != "starkygui":
            return False
        print("StarkyGUI (desktop + web) — mission control:")
        print("  /starkygui           Launch the web-based StarkyGUI (QtWebEngine)")
        print("  /starkygui web       Launch the web-based StarkyGUI (QtWebEngine)")
        print("  /starkygui desktop   Launch the legacy PySide6 desktop GUI")
        print("  /starkygui install   Install PySide6 + QtWebEngine + QtMultimedia via pip (approval-gated)")
        print("  /starkygui vs        Open the optional VS Code dev dashboard")
        print("  Features: Command box, live pipeline, logs, approval modal, export report")
        return True

    def print_extra_help(self) -> None:
        print("    /starkygui [web|desktop|vs|install]  Launch StarkyGUI (web) | legacy desktop | 'vs' dev extension | 'install' deps")

    def llm_context(self) -> str:
        return (
            "StarkyGUIPlugin: A local mission-control UI is available; it handles approvals for OS actions.\n"
            "Generated apps should provide clear run commands; the host can launch and monitor them."
        )

    def commands_schema(self) -> list[str]:
        return [
            "/starkygui",
            "/starkygui web",
            "/starkygui desktop",
            "/starkygui install",
            "/starkygui vs",
        ]


def get_plugin(env: Dict[str, Any]) -> StarkyGUIPlugin:
    return StarkyGUIPlugin(env)
