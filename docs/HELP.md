AI Orchestrator — Help Center

 █████╗ ██╗
██╔══██╗██║
███████║██║
██╔══██║██║
██║  ██║██║
╚═╝  ╚═╝╚═╝

 ██████╗ ██████╗  ██████╗ ██╗  ██╗ ███████╗ ███████╗████████╗██████╗  █████╗ ████████╗███████╗
██╔═══██╗██╔══██╗██╔════╝ ██║  ██║ ██╔════╝ ██╔════╝╚══██╔══╝██╔══██╗██╔══██╗╚══██╔══╝██╔════╝
██║   ██║██████╔╝██║      ███████║ █████╗   ███████╗   ██║   ██████╔╝███████║   ██║   █████╗  
██║   ██║██╔══██╗██║      ██╔══██║ ██╔══╝   ╚════██║   ██║   ██╔══██╗██╔══██║   ██║   ██╔══╝  
╚██████╔╝██║  ██║╚██████╗ ██║  ██║ ███████╗ ███████║   ██║   ██║  ██║██║  ██║   ██║   ███████╗
 ╚═════╝ ╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═╝ ╚══════╝ ╚══════╝   ╚═╝   ╚═╝  ╚═╝╚═╝  ╚═╝   ╚═╝   ╚══════╝

AI ORCHESTRATE — AI-powered full system controller

Quick Start (2 minutes)
1) /agent-setup
2) /openai-key set YOUR_KEY
3) /task "open browser, search cats, download 3 images"
4) /uicontrol status  (confirm UI control is allowed/armed)

Overview
AI Orchestrator is a modular system controller. Core features always work,
and plugins add capabilities like a hardware upgrade. When a plugin is
removed, the system adapts and keeps running with fewer options.

How it works
- Intent routing: Natural language is translated into safe slash commands.
- Task Broker: Breaks a request into subtasks, runs, and verifies.
- Capability Registry: Live map of what is available right now.
- UI control: When enabled, it can act like a user (screenshots, OCR, clicks).
- Approvals: Risky actions require explicit confirmation and are logged.

Quick start
- /agent-setup            Enable coworker features + install deps
- /openai-key set KEY     Configure OpenAI key for planning + self-prompting
- /task "do X then Y"     Run a full multi-step task
- /starkygui              Launch the desktop mission-control (PySide6)

Core concepts
- Task Broker: Self-prompts into subtasks, runs them automatically by default.
- Capabilities: "What I can do right now" from core + plugins.
- Plugins: Drop-in folders under plugins/; enable/disable without breaking core.
- UI control: Consent-first. Can be auto-armed after approval.

Safety & approvals
- Risky OS actions require approval and are logged.
- Approvals include command, cwd, and risk label.
- Options: Allow once / Allow for session / Always allow.
- Always allow persists at runtime/starkygui_allowlist.json.

Task Broker
- /task TASK_TEXT                    Run a full task (auto by default).
- /task manual TASK_TEXT             Ask before executing planned actions.
- /task auto                          Set default back to auto.
- /capabilities                      Dump live capability snapshot (json).

Hummingbird (conversational controller)

   __/\__
  (  o o )
  /  --  \
   \/\/\//
- /hummingbird                       Enter conversational mode.
- /hummingbird auto                  Auto-run tasks (default).
- /hummingbird manual                Ask before running actions.
- /hb                                Shortcut to /hummingbird.
- Hummingbird is the default input layer for non-slash commands.
- Use /orch or /classic to disable Hummingbird default.
- In Hummingbird mode, you can chain tasks with "then" or ";".
  Example: "download 3 cat images; move them to Downloads".
- Say "tasks" to list tracked tasks and statuses.
- Say "timeline <id>" to see step-by-step events for a task.
- Say "cancel <id>" to stop a queued or running task.
- Background mode runs tasks while you keep chatting.
- Say "queue" to list queued tasks.
- Say "pause <id>" and "resume <id>" to control running tasks.
- Say "verbose on/off" to show or hide step-by-step background output.
- Say "settings" for a friendly Hummingbird settings menu.
- Use "sparrow: ..." to hand off a request to StarkyGUI (requires StarkyGUI running).

OpenAI configuration
- /openai-key status                 Show key status.
- /openai-key set YOUR_KEY           Store key at ~/.config/ai_orchestrator/openai_api_key.

UI control (on-screen actions)
Setup notes
- First use asks for consent; it is remembered.
- Wayland: uses grim for screenshots, with fallback to portal/gnome-screenshot/spectacle/grimshot when available; ydotool/wtype for input.
- Run ydotool daemon: sudo systemctl enable --now ydotoold.

Commands
- /uicontrol help                    Full UI control help.
- /uicontrol allow | /uicontrol deny Enable/disable UI control.
- /uicontrol autoarm on|off          Auto-arm UI control (default: on after consent).
- /uicontrol arm [--force] | CODE    Arm mouse/keyboard actions.
- /uicontrol shot [--json]           Screenshot.
- /uicontrol ocr [--json]            OCR text from screen.
- /uicontrol find TEXT               Find text on screen (no coordinates).
- /uicontrol click-text TEXT         Click text on screen (user-like).
- /uicontrol safe-click X Y          Safe coordinate click.

Plugins (drop-in capability upgrades)
- /plugins list [--about]            List plugins and descriptions.
- /plugins enable NAME               Enable a plugin.
- /plugins disable NAME              Disable a plugin.
- /plugins reload                    Reload plugins from disk.
- /plugins install NAME              Install plugin deps.
- /plugins install-all               Install deps for all plugins.
- /plugins uninstall NAME            Disable and delete plugin folder.

Capabilities (system deps + toggles)
- /tools list                         Show capability status.
- /tools install NAME                 Install deps for capability.
- /tools enable NAME | /tools disable NAME
- /tools help NAME
Capabilities: audio, bluetooth, containers, devtools, filesystem, media, ocr,
ocr-langs, screen, terminal, wayland, window.

Files & apps
- /ls [PATH]                         List files (default: $HOME).
- /openfile PATH                      Open a file or folder.
- /openpath NAME                      Find a file in home and open it.
- /cat PATH                           Print file contents.
- /write PATH "TEXT"                  Write text to a file (overwrites).
- /append PATH "TEXT"                 Append text to a file.
- /mkdir PATH                         Create a folder.
- /rm PATH                            Delete file/folder (recursive).
- /mv SRC DST                         Move/rename.
- /cp SRC DST                         Copy.
- /find ROOT NAME                     Find files by substring match.
- /grep ROOT PATTERN                  Search file contents (regex).
- /smartopen QUERY                    Smart open by name with "under" chaining.
- /choose N                           Open nth smart result.
- /apps [FILTER]                      List GUI apps.
- /openapp X|NAME                     Open app by index or name.
- /which NAME                         Show executable path.

Web & browser
- /web QUERY|URL                      Open browser with URL or search.
- /webiso QUERY|URL                   Open isolated browser.
- /openlast                           Open last dev server URL.

Windows & system
- /winlist                            List windows (wmctrl).
- /focus NAME|N                       Focus window.
- /max NAME|N                         Maximize window.
- /movews NAME N                      Move window to workspace N.
- /dnd on|off                          Toggle Do Not Disturb.
- /wifi on|off | list | connect        Wi-Fi controls.
- /vpn up NAME | /vpn down NAME        VPN controls.
- /ps                                  Short process list.
- /sysinfo [full]                      Hardware info.

Projects & app generation

   [APP]
  (  o )
  /_==_\
- /appgen PROMPT                      Generate a project/app (plugin).
- /edit N|NAME "DESC"                 Update an existing project.
- /planfrom PATH "DESC"               Build from a document spec.
- /editfrom PATH N|NAME "DESC"        Update using a document spec.
- /history                            List recent projects.
- /open N                             Open and run recent project N.
- /run N                              Run recent project N (./run.sh).
- /prune N                            Delete RUNNING/ older than N days.

Email & calendar (requires keyring)
- /email setup ALIAS                  Configure IMAP account.
- /email inbox [ALIAS] [N]            Show last N messages.
- /calendar setup ALIAS               Configure CalDAV calendar.
- /calendar today [ALIAS]             Show today's events.
- /calendar week [ALIAS]              Show next 7 days.

Backups & logs
- /backup                             Change-aware snapshot to BACKUP/.
- /install-nightly-backup [HH:MM]     Install daily backup.
- /uninstall-nightly-backup           Remove daily backup entry.
- /log [N]                            Show last N command logs.
- /dashboard                          Terminal log dashboard.

StarkyGUI

    *
   * *
  *   *
   \|/
   /|\
- /starkygui                           Launch GUI (QtWebEngine).
- /starkygui install                   Install GUI deps via pip.
- /starkygui vs                        Open VS Code extension (dev).
- Sparrow is the StarkyGUI controller (Workbench-first).
- Use "hummingbird: ..." in StarkyGUI to hand off host actions to Hummingbird (CLI).

StarkyGUI (What it will feel like)
Starky is the friendly shell around the same engine. It shows the task plan,
streams each step as it runs, and asks only when necessary. You get a timeline
of actions, approvals, and results with a clean "mission control" view.

Tips
- Natural language works: "open browser and search cats".
- Use /task for multi-step requests; it self-plans and executes.
- Plugins are drag-and-drop: add/remove folders under plugins/, then /plugins reload.

Platform Support Snapshot
Core (all OS)
- CLI, Task Broker, Hummingbird, plugins, backups, logs.
- /openapp, /openfile, /web use native openers on Linux/macOS/Windows.

Linux
- System controls (Wi‑Fi/Bluetooth/brightness) use nmcli/bluetoothctl/brightnessctl.
- Window control uses wmctrl (X11/XWayland).
- UI control depends on session:
  - X11: pyautogui + mss are typically enough.
  - Wayland: needs grim or portal capture + ydotool/wtype for input.

macOS
- Basic open commands work.
- UI control and system controls are limited until macOS-specific backends are added.

Windows
- Basic open commands work.
- Installer uses winget/choco when available.
- UI control and system controls are limited until Windows-specific backends are added.

Note
- Hummingbird detects and stores your desktop/session and should only install the tools that match your OS and desktop.

Command Cheat Sheet (printable)
Core
  /agent-setup, /openai-key status|set KEY, /task [auto|manual] TEXT, /capabilities
UI Control
  /uicontrol allow|deny|autoarm, /uicontrol arm, /uicontrol shot, /uicontrol find, /uicontrol click-text
Web
  /web QUERY|URL, /webiso QUERY|URL, /openapp NAME
Files
  /ls, /openfile, /openpath, /cat, /write, /append, /mkdir, /rm, /mv, /cp, /find, /grep
Plugins
  /plugins list|enable|disable|reload|install
Projects
  /appgen, /edit, /planfrom, /history, /open N, /run N
