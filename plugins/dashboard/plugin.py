from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

from utils.ui_dashboard import run_dashboard

PLUGIN_NAME = "dashboard"
ABOUT = "Terminal dashboard for command and run logs."


class DashboardPlugin:
    name = "dashboard"
    about = "Terminal dashboard for command and run logs."

    def __init__(self, env: Dict[str, Any]) -> None:
        self.BASE_DIR: Path = env.get("BASE_DIR")  # type: ignore[assignment]

    def handle_command(self, line: str, cache: List[Path]) -> Tuple[bool, List[Path]]:  # noqa: ARG002
        if line == "/dashboard":
            try:
                run_dashboard(self.BASE_DIR)
            except Exception as e:
                print(f"Dashboard error: {e}")
            return True, cache
        return False, cache

    def handle_natural(self, text: str) -> bool:
        low = (text or "").strip().lower()
        if low in {"dashboard","open dashboard","show dashboard"}:
            self.handle_command("/dashboard", [])
            return True
        return False

    def print_help_topic(self, topic: str) -> bool:
        return False

    def print_extra_help(self) -> None:
        print("    /dashboard                      Open the log dashboard (terminal UI)")

    def commands_schema(self) -> list[str]:
        return ["/dashboard"]


def get_plugin(env: Dict[str, Any]) -> DashboardPlugin:
    return DashboardPlugin(env)
