from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

from utils.connected import setup_email, list_inbox, setup_caldav, list_events

PLUGIN_NAME = "connected"
ABOUT = "Email (IMAP) and calendar (CalDAV) integration commands."


class EmailCalendarPlugin:
    name = "connected"
    about = "Email (IMAP) and calendar (CalDAV) integration commands."

    def __init__(self, env: Dict[str, Any]) -> None:
        self.env = env

    def handle_command(self, line: str, cache: List[Path]) -> Tuple[bool, List[Path]]:  # noqa: ARG002
        if line.startswith("/email"):
            parts = line.split()
            if len(parts) >= 3 and parts[1] == "setup":
                alias = parts[2]
                try:
                    host = input("IMAP server (e.g., imap.gmail.com): ").strip()
                    user = input("Username (email address): ").strip()
                    pwd = input("App password (not stored in config): ").strip()
                    setup_email(alias, host, user, pwd)
                    print(f"Email '{alias}' configured.")
                except Exception as e:
                    print(f"Setup failed: {e}")
                return True, cache
            if len(parts) >= 2 and parts[1] == "inbox":
                alias = parts[2] if len(parts) >= 3 else "default"
                try:
                    n = int(parts[3]) if len(parts) >= 4 else 10
                except Exception:
                    n = 10
                try:
                    rows = list_inbox(alias, n)
                    if not rows:
                        print("No messages or alias not configured.")
                    else:
                        for d, frm, sub in rows:
                            print(f"- {d}  {frm}  {sub}")
                except Exception as e:
                    print(f"Inbox error: {e}")
                return True, cache
            print("Usage: /email setup ALIAS | /email inbox [ALIAS] [N]")
            return True, cache
        if line.startswith("/calendar"):
            parts = line.split()
            if len(parts) >= 3 and parts[1] == "setup":
                alias = parts[2]
                try:
                    url = input("CalDAV server URL: ").strip()
                    user = input("Username: ").strip()
                    pwd = input("Password/App password: ").strip()
                    setup_caldav(alias, url, user, pwd)
                    print(f"Calendar '{alias}' configured.")
                except Exception as e:
                    print(f"Setup failed: {e}")
                return True, cache
            if len(parts) >= 2 and parts[1] in {"today","week"}:
                alias = parts[2] if len(parts) >= 3 else "default"
                days = 1 if parts[1] == "today" else 7
                try:
                    events = list_events(alias, days)
                    if not events:
                        print("No events or alias not configured.")
                    else:
                        for ln in events:
                            print(ln)
                except Exception as e:
                    print(f"Calendar error: {e}")
                return True, cache
            print("Usage: /calendar setup ALIAS | /calendar today [ALIAS] | /calendar week [ALIAS]")
            return True, cache
        return False, cache

    def handle_natural(self, text: str) -> bool:
        low = (text or "").strip().lower()
        if low in {"read my email","show inbox","check email"}:
            self.handle_command("/email inbox default 10", [])
            return True
        if low in {"show my calendar","today's calendar","calendar today"}:
            self.handle_command("/calendar today default", [])
            return True
        if low in {"calendar this week","show my week","calendar week"}:
            self.handle_command("/calendar week default", [])
            return True
        return False

    def print_help_topic(self, topic: str) -> bool:
        return False

    def print_extra_help(self) -> None:
        print("    /email setup ALIAS               Configure IMAP account")
        print("    /email inbox [ALIAS] [N]         Show last N messages (default 10)")
        print("    /calendar setup ALIAS            Configure CalDAV calendar")
        print("    /calendar today [ALIAS]          Show today's events")
        print("    /calendar week [ALIAS]           Show next 7 days")

    def llm_context(self) -> str:
        return (
            "EmailCalendarPlugin: Email/CalDAV integrations are available from the host.\n"
            "Generated apps should not embed credentials; use host-side setup when needed."
        )

    def commands_schema(self) -> list[str]:
        return [
            "/email setup ALIAS",
            "/email inbox [ALIAS] [N]",
            "/calendar setup ALIAS",
            "/calendar today [ALIAS]",
            "/calendar week [ALIAS]",
        ]


def get_plugin(env: Dict[str, Any]) -> EmailCalendarPlugin:
    return EmailCalendarPlugin(env)
