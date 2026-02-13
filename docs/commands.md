# AI Orchestrator — Commands Reference

This page lists the built‑in commands available in the CLI and via plugins.

Core CLI commands:
- /help — Show help
- /history — List recent projects in SAVED/ and RUNNING/
- /open N — Open project N in file manager
- /run N — Run project N via ./run.sh
- /backup — Create a backup snapshot now
- /install-nightly-backup [HH:MM] — Install daily backup cron (default 02:30)
- /uninstall-nightly-backup — Remove daily backup cron entry
- /dashboard — Open the log dashboard (terminal UI)
- /starkygui [web|desktop|vs|install] — Launch StarkyGUI web UI | legacy desktop | VS Code dev extension | install deps
- /install pip PKGS — Install Python packages (approval-gated)
- /install sys PKGS — Install system packages via dnf/apt/pacman (approval-gated)
- /tools list|install|enable|disable — Capabilities management
- /set model ID — Persist default chat model
- /set temperature X — Persist default temperature
- /set system_model ID — Persist fast controller model
- /set system_temperature X — Persist fast controller temperature
- /set appgen_model ID — Persist app generation model
- /set appgen_temperature X — Persist app generation temperature
- /help safety — Safety & approvals help
- /help starkygui — StarkyGUI usage help
- /help tools — Tools/capabilities help
- /web QUERY|URL — Open web browser to URL or search
- /webiso QUERY|URL — Open isolated browser
- /plugins list [--about] — List plugins
- /plugins enable NAME — Enable a plugin
- /plugins disable NAME — Disable a plugin
- /plugins reload — Reload plugins
- /plugins install NAME — Install deps from plugin folder (requirements.txt or plugin.json)
- /plugins install-all — Install deps for all plugins
- /plugins disconnect NAME — Disable a plugin
- /plugins uninstall NAME — Disable and delete a plugin folder
- /plugins install-git URL — Install plugin from Git repository
- /plugins scaffold NAME — Create a local plugin skeleton (creates plugins/NAME/)
- /about NAME — Show what a plugin does (or /about all)
- /quit — Exit CLI

Plugin commands:

Backup plugin (plugins/backup):
- /backup — Create a backup snapshot now
- /install-nightly-backup [HH:MM] — Install daily backup
- /uninstall-nightly-backup — Remove daily backup entry

Dashboard plugin (plugins/dashboard):
- /dashboard — Open the log dashboard (terminal UI)

App Generation plugin (plugins/orchy_app_gen):
- /appgen PROMPT — Generate a project/app via the app-gen plugin (alias: /app gen)
  Config: plugins/orchy_app_gen/config.json

Email & Calendar plugin (plugins/email_calendar):
- /email setup ALIAS — Configure IMAP account
- /email inbox [ALIAS] [N] — Show last N emails (default 10)
- /calendar setup ALIAS — Configure CalDAV calendar
- /calendar today [ALIAS] — Show today’s events
- /calendar week [ALIAS] — Show next 7 days

StarkyGUI plugin (plugins/starkygui):
- /starkygui — Launch the web-based StarkyGUI (QtWebEngine)
- /starkygui web — Launch the web-based StarkyGUI (QtWebEngine)
- /starkygui desktop — Launch the legacy PySide6 desktop GUI
- /starkygui install — Install PySide6 + QtWebEngine + QtMultimedia
- /starkygui vs — Open the optional VS Code dev dashboard

System plugin (plugins/system):
- /winlist — List windows (wmctrl)
- /focus NAME|N — Focus window
- /max NAME|N — Maximize window (aliases: /winmax, /maximize)
- /movews NAME N — Move window to workspace N
- /dnd on — Enable Do Not Disturb
- /dnd off — Disable Do Not Disturb
- /wifi on — Turn Wi‑Fi on
- /wifi off — Turn Wi‑Fi off
- /wifi list — List nearby Wi‑Fi networks
- /wifi connect SSID [PASSWORD] — Connect to Wi‑Fi
 - /brightness N — Set brightness to N (1–100)
 - /brightness up|down — Adjust brightness by 5%
 - /brightness [+N|-N] — Adjust brightness by N%
 - /bluetooth on — Turn Bluetooth on
 - /bluetooth off — Turn Bluetooth off

Tools plugin (plugins/tools):
- /tools list — List capabilities and status
- /tools help NAME — Show details for a capability
- /tools install NAME — Install required deps for capability
- /tools enable NAME — Enable capability
 - /tools scan — Detect and suggest missing deps
 - /tools setup — Install baseline system-control deps (controls, window, audio, bluetooth)
- /tools disable NAME — Disable capability
- /tools install-missing — Install all missing deps

Notes:
- Commands gated by approvals will prompt or log actions before execution.
- App generation requires the orchy_app_gen plugin to be enabled.
- Third‑party plugins can be installed via pip and expose entry points under ai_orchestrator.plugins.
