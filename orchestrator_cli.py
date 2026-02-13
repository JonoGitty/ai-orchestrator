#!/usr/bin/env python3
"""
Interactive command wrapper for AI Orchestrator.

Non-destructive: keeps tests passing by relying on the stable symbols
from orchestrator, while providing a simple command loop users can run.

Supported commands:
- /help                 Show help
- /history              List recent projects
- /open N               Open project N in file manager
- /run N                Run project N via ./run.sh
- /quit                 Exit

This is intentionally minimal but functional.
"""
from __future__ import annotations

import os
import sys
import subprocess
import json
import shutil
from pathlib import Path
from typing import List, Tuple

from orchestrator import SAVED_DIR, RUNNING_DIR, BASE_DIR, agent_setup, openai_key_status, openai_key_set, core_commands_schema, execute_command
from runtime.task_broker import TaskBroker
from runtime.hummingbird import HummingbirdController
from utils.backup import create_backup
from utils.ui_dashboard import run_dashboard
from utils.runner import spawn_cmd, run_cmd
from plugins import get_plugin_registry


def _pkg_manager() -> str | None:
    for name in ("dnf", "apt", "pacman"):
        if shutil.which(name):
            return name
    return None


def _read_plugin_deps(plugin_dir: Path) -> tuple[list[str], dict[str, list[str]], Path | None]:
    pip_list: list[str] = []
    sys_map: dict[str, list[str]] = {}
    req = plugin_dir / "requirements.txt"
    if req.exists():
        return pip_list, sys_map, req
    manifest = plugin_dir / "plugin.json"
    if manifest.exists():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                pip_list = [str(x) for x in (data.get("pip") or []) if str(x).strip()]
                sys_raw = data.get("sys") or {}
                if isinstance(sys_raw, dict):
                    for k, v in sys_raw.items():
                        sys_map[str(k)] = [str(x) for x in (v or []) if str(x).strip()]
        except Exception:
            pass
    return pip_list, sys_map, (req if req.exists() else None)


def _gather_projects(limit: int = 100) -> List[Path]:
    roots = [SAVED_DIR, RUNNING_DIR]
    projects: List[Tuple[float, Path]] = []
    for root in roots:
        try:
            for p in root.iterdir():
                if p.is_dir():
                    try:
                        mt = p.stat().st_mtime
                    except Exception:
                        mt = 0.0
                    projects.append((mt, p))
        except Exception:
            pass
    projects.sort(key=lambda t: t[0], reverse=True)
    return [p for _, p in projects[:limit]]


def _print_history(projects: List[Path]) -> None:
    if not projects:
        print("No projects found in SAVED/ or RUNNING/.")
        return
    print("Recent projects:")
    for i, p in enumerate(projects, 1):
        print(f"  {i:2d}. {p}")


def _open_path(p: Path) -> None:
    try:
        if sys.platform.startswith("linux"):
            subprocess.Popen(["xdg-open", str(p)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)])
        elif os.name == "nt":
            subprocess.Popen(["explorer", str(p)])
    except Exception as e:
        print(f"Open failed: {e}")


def _run_project(p: Path) -> None:
    runner = p / "run.sh"
    if not runner.exists():
        print("No run.sh in project.")
        return
    try:
        print(f"▶ Running {runner}…")
        subprocess.Popen(["bash", str(runner)], cwd=str(p))
    except Exception as e:
        print(f"Run failed: {e}")


def print_help(plugins=None) -> None:
    print(r"""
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
""")
    print("Commands:")
    print("  /help                            Show this help")
    print("  /history                         List recent projects")
    print("  /open N                          Open project N in file manager")
    print("  /run N                           Run project N via ./run.sh")
    print("  /backup                          Create a backup snapshot now")
    print("  /agent-setup                     Enable coworker features + install deps")
    print("  /task [auto|manual] TASK_TEXT    Run a multi-step task via broker")
    print("  /capabilities                    Dump current capability snapshot (json)")
    print("  /hummingbird [auto|manual]       Enter conversational mode (Jarvis-style)")
    print("  /install-nightly-backup [HH:MM]  Install daily backup cron (default 02:30)")
    print("  /uninstall-nightly-backup        Remove daily backup cron entry")
    print("  /dashboard                       Open the log dashboard (terminal UI)")
    print("  /starkygui [web|desktop|vs|install]  Launch StarkyGUI (web) | legacy desktop | 'vs' dev extension | 'install' deps")
    print("  /install pip PKGS                 Install Python packages (approval-gated)")
    print("  /install sys PKGS                 Install system packages via dnf/apt/pacman (approval-gated)")
    print("  /tools list|install|enable|disable  Capabilities management")
    print("  /set model ID | /set temperature X  Persist default LLM settings")
    print("  /set system_model ID | /set system_temperature X  Set fast controller model/temperature")
    print("  /set appgen_model ID | /set appgen_temperature X  Set app generation model/temperature")
    print("  /openai-key status|set KEY       Configure OpenAI API key")
    print("  /help safety                      Show safety/approval help")
    print("  /help starkygui                   Show StarkyGUI usage help")
    print("  /help tools                       Show tools/capabilities help")
    print("  /web QUERY|URL                   Open web browser to URL or search")
    print("  /webiso QUERY|URL                Open isolated browser (Flatpak or firejail)")
    print("  /plugins list [--about]          List plugins")
    print("  /plugins enable NAME|disable NAME  Toggle a plugin")
    print("  /plugins reload                   Reload plugins")
    print("  /plugins install NAME             Install deps from plugin folder")
    print("  /plugins install-all              Install deps for all plugins")
    print("  /plugins disconnect NAME          Disable a plugin")
    print("  /plugins uninstall NAME           Disable and delete a plugin folder")
    print("  /plugins install-git URL          Install plugin from Git repository")
    print("  /plugins scaffold NAME            Create a local plugin skeleton")
    print("  /about NAME                       Show what a plugin does")
    print("  /quit or /exit                   Exit")
    try:
        if plugins is not None:
            plugins.print_extra_help()
    except Exception:
        pass


def _print_help_topic(topic: str) -> None:
    t = (topic or '').strip().lower()
    if t == 'safety':
        print("Safety & approvals:")
        print("  Risky OS actions are gated. Approvals show command, CWD, risk.")
        print("  Allow once | Allow for session | Always allow (persisted).")
        return
    if t == 'starkygui':
        print("StarkyGUI (desktop):")
        print("  /starkygui           Launch the PySide6 desktop GUI")
        print("  /starkygui install   Install PySide6 + QtWebEngine + QtMultimedia via pip")
        print("  /starkygui vs        Open the optional VS Code dev dashboard")
        return
    if t == 'tools':
        print("Tools & capabilities:")
        print("  /tools list                         Show capability status")
        print("  /tools install NAME                 Install deps (approval-gated)")
        print("  /tools enable NAME | /tools disable NAME")
        print("  Names: filesystem, terminal, screen, window, ocr, audio, bluetooth, devtools, media, ocr-langs, wayland, containers")
        print("  Generic installs: /install pip PKGS | /install sys PKGS")
        return
    print("Unknown help topic. Try: /help, /help safety, /help starkygui")

def main() -> None:
    print("AI Orchestrator CLI — type /help for commands.\n")
    # Initialize plugins (CLI context)
    from utils.runner import run_cmd as _run_cmd
    plugin_env = {"BASE_DIR": BASE_DIR, "run_cmd": _run_cmd, "spawn_cmd": spawn_cmd}
    plugins = get_plugin_registry(plugin_env)
    cached: List[Path] = _gather_projects()
    while True:
        try:
            line = input("> ").strip()
        except EOFError:
            print()
            break
        if not line:
            continue
        if line in ("/quit", "/exit"):
            break
        if line.startswith("/help"):
            parts = line.split(None, 1)
            if len(parts) > 1:
                # Try plugin help topics first
                try:
                    plugin_env = {"BASE_DIR": BASE_DIR}
                    plugins = get_plugin_registry(plugin_env)
                    if plugins.print_help_topic(parts[1]):
                        continue
                except Exception:
                    pass
                _print_help_topic(parts[1])
            else:
                print_help(plugins)
            continue
        if line.startswith("/about"):
            parts = line.split(None, 1)
            if len(parts) < 2:
                print("Usage: /about PLUGIN_NAME")
                continue
            name = parts[1].strip()
            try:
                about = plugins.get_about(name)
                if not about:
                    print("Unknown plugin. Use /plugins list.")
                    continue
                status = "enabled" if plugins.is_enabled(name) else "disabled"
                print(f"{name} ({status}): {about}")
            except Exception:
                print("Unable to load plugin info.")
            continue
        # Give plugins first chance to handle any slash command
        try:
            handled, cached = plugins.handle_command(line, cached)
            if handled:
                continue
        except Exception:
            pass

        if line == "/history":
            cached = _gather_projects()
            _print_history(cached)
            continue
        if line == "/backup":
            try:
                snap = create_backup(retain=14, only_if_changed=True)
                if snap is None:
                    print("No changes since last backup; skipped.")
                else:
                    print(f"Backup created: {snap}")
            except Exception as e:
                print(f"Backup failed: {e}")
            continue
        if line == "/agent-setup":
            agent_setup()
            continue
        if line.startswith("/agent "):
            if line.split(None, 1)[1].strip() == "setup":
                agent_setup()
                continue
        if line.startswith("/capabilities"):
            try:
                from runtime.task_broker import CapabilityRegistry
                from plugins import get_plugin_registry
                plugin_env = {"BASE_DIR": BASE_DIR, "run_cmd": run_cmd, "spawn_cmd": spawn_cmd}
                plugins = get_plugin_registry(plugin_env)
                reg = CapabilityRegistry(plugins)
                print(json.dumps(reg.snapshot(core_commands_schema()), ensure_ascii=True, indent=2))
            except Exception as e:
                print(f"Capabilities error: {e}")
            continue
        if line.startswith("/task"):
            parts = line.split(None, 2)
            mode = None
            text = ""
            if len(parts) == 1:
                print("Usage: /task [auto|manual] TASK_TEXT")
                continue
            if len(parts) == 2:
                if parts[1] in {"auto", "manual"}:
                    mode = parts[1]
                else:
                    text = parts[1]
            else:
                if parts[1] in {"auto", "manual"}:
                    mode = parts[1]
                    text = parts[2]
                else:
                    text = " ".join(parts[1:])
            if mode and not text:
                from config import get_config_manager
                cfg = get_config_manager().config.to_dict() or {}
                beh = cfg.get("behavior") or {}
                beh["task_auto_run"] = (mode == "auto")
                cfg["behavior"] = beh
                get_config_manager().update_config(cfg)
                print(f"Task mode set to: {mode}")
                continue
            if not text:
                print("Usage: /task [auto|manual] TASK_TEXT")
                continue
            plugin_env = {"BASE_DIR": BASE_DIR, "run_cmd": run_cmd, "spawn_cmd": spawn_cmd}
            plugins = get_plugin_registry(plugin_env)
            def _exec(cmd: str) -> bool:
                handled, new_cache = execute_command(cmd, cached)
                cached[:] = new_cache
                return handled
            broker = TaskBroker(plugins, _exec, core_commands_schema())
            auto_run = None if mode is None else (mode == "auto")
            broker.run_task(text, auto_run=auto_run)
            continue
        if line.startswith("/hummingbird") or line.startswith("/hb"):
            parts = line.split(None, 1)
            if len(parts) > 1 and parts[1].strip() in {"auto", "manual"}:
                from config import get_config_manager
                mode = parts[1].strip()
                cfg = get_config_manager().config.to_dict() or {}
                beh = cfg.get("behavior") or {}
                beh["hummingbird_auto_run"] = (mode == "auto")
                cfg["behavior"] = beh
                get_config_manager().update_config(cfg)
                print(f"Hummingbird auto-run: {mode}")
                continue
            def _exec(cmd: str) -> bool:
                handled, new_cache = execute_command(cmd, cached)
                cached[:] = new_cache
                return handled
            hb = HummingbirdController(plugins, _exec, core_commands_schema())
            print("Hummingbird active. Type 'exit' or /quit to leave.")
            while True:
                try:
                    hline = input("hummingbird> ").strip()
                except EOFError:
                    print()
                    break
                if not hline:
                    continue
                if hline in {"exit", "quit", "/quit", "/exit"}:
                    break
                hb.handle(hline)
            continue
        if line == "/dashboard":
            try:
                run_dashboard(BASE_DIR)
            except Exception as e:
                print(f"Dashboard error: {e}")
            continue
        if line.startswith("/starkygui"):
            # Let plugins handle it first
            try:
                handled, cached = plugins.handle_command(line, cached)
                if handled:
                    continue
            except Exception:
                pass
            try:
                parts = line.split()
                if len(parts) > 1 and parts[1].lower() == 'install':
                    # Install PySide6 via pip with approval gating
                    try:
                        from utils.runner import run_cmd
                        res = run_cmd([sys.executable, '-m', 'pip', 'install', 'PySide6', 'PySide6-QtWebEngine', 'PySide6-QtMultimedia'], mode='write')
                        if res.get('rc') == 0:
                            print('PySide6 + QtWebEngine + QtMultimedia installed.')
                        else:
                            print('Install failed. See logs.')
                    except Exception as e:
                        print(f'Install error: {e}')
                    continue
                if len(parts) > 1 and parts[1].lower() == 'vs':
                    script = BASE_DIR / 'scripts' / 'launch_starkygui.py'
                    if script.exists():
                        print("Building and opening StarkyGUI VS Code extension (dev host)…")
                        subprocess.Popen([sys.executable, str(script), '--open'], cwd=str(BASE_DIR))
                        print("If VS Code opens, look for the StarkyGUI activity and Dashboard.")
                    else:
                        print("VS Code launcher not found.")
                    continue
                want_desktop = len(parts) > 1 and parts[1].lower() == 'desktop'
                if want_desktop:
                    try:
                        import PySide6  # type: ignore
                    except Exception:
                        print("PySide6 not installed. Run '/starkygui install' first.")
                        continue
                    print("Launching StarkyGUI desktop (PySide6)…")
                    subprocess.Popen([sys.executable, '-m', 'starkygui_app.main'], cwd=str(BASE_DIR))
                    print("StarkyGUI desktop started.")
                    continue
                # Default: web UI
                try:
                    import PySide6  # type: ignore
                    from PySide6.QtWebEngineWidgets import QWebEngineView  # type: ignore
                except Exception:
                    print("QtWebEngine not installed. Run '/starkygui install' first.")
                    continue
                print("Launching StarkyGUI web shell (QtWebEngine)…")
                subprocess.Popen([sys.executable, '-m', 'starkygui_app.web_main'], cwd=str(BASE_DIR))
                print("StarkyGUI web shell started.")
            except Exception as e:
                print(f"StarkyGUI launch error: {e}")
            continue
        if line.startswith("/webiso"):
            parts = line.split(None, 1)
            if len(parts) > 1:
                spawn_cmd(["xdg-open", parts[1]])
            else:
                print("Usage: /webiso QUERY|URL")
            continue
        if line.startswith("/web"):
            parts = line.split(None, 1)
            if len(parts) > 1:
                spawn_cmd(["xdg-open", parts[1]])
            else:
                print("Usage: /web QUERY|URL")
            continue
        if line.startswith("/set "):
            try:
                _, key, val = line.split(None, 2)
                from config import get_config_manager
                mgr = get_config_manager()
                try:
                    cfg = mgr.config.to_dict() or {}
                except Exception:
                    cfg = {}
                if key == "model":
                    cfg.setdefault("llm", {})["model"] = val
                elif key in {"temp", "temperature"}:
                    cfg.setdefault("llm", {})["temperature"] = float(val)
                elif key in {"system_model", "system-model"}:
                    cfg.setdefault("llm", {})["system_model"] = val
                elif key in {"system_temperature", "system-temperature", "system_temp"}:
                    cfg.setdefault("llm", {})["system_temperature"] = float(val)
                elif key in {"appgen_model", "appgen-model"}:
                    cfg.setdefault("llm", {})["app_gen_model"] = val
                elif key in {"appgen_temperature", "appgen-temperature", "appgen_temp"}:
                    cfg.setdefault("llm", {})["app_gen_temperature"] = float(val)
                else:
                    print("Unknown key. Use: model, temperature, system_model, system_temperature, appgen_model, appgen_temperature")
                    continue
                mgr.update_config(cfg)
                print("Updated.")
            except Exception as e:
                print(f"/set error: {e}")
            continue
        if line.startswith("/openai-key") or line.startswith("/apikey"):
            parts = line.split(None, 2)
            if len(parts) == 1 or (len(parts) > 1 and parts[1] == "status"):
                print("OpenAI API key:", "configured" if openai_key_status() else "missing")
                continue
            if len(parts) >= 3 and parts[1] == "set":
                openai_key_set(parts[2])
                continue
            print("Usage: /openai-key status | /openai-key set YOUR_KEY")
            continue
        if line.startswith("/plugins"):
            parts = line.split()
            sub = parts[1] if len(parts) > 1 else "list"
            if sub == "list":
                items = plugins.list_plugins()
                print("Plugins:")
                for it in items:
                    flag = "on" if it.get("enabled") else "off"
                    src = it.get("source", "built-in")
                    name = it.get("name")
                    if "--about" in parts:
                        about = plugins.get_about(name)
                        msg = f" - {about}" if about else ""
                        print(f"  {name:15} {flag:3}  ({src}){msg}")
                    else:
                        print(f"  {name:15} {flag:3}  ({src})")
                print("Third-party plugins can be installed via pip and expose entry points under 'ai_orchestrator.plugins'.")
            elif sub in {"enable","disable"} and len(parts) > 2:
                name = parts[2]
                plugins.set_enabled(name, sub == "enable")
                print(f"Plugin '{name}' {'enabled' if sub=='enable' else 'disabled'}. Restart recommended.")
            elif sub == "reload":
                plugins.reload()
                print("Plugins reloaded.")
            elif sub == "disconnect" and len(parts) > 2:
                name = parts[2]
                plugins.set_enabled(name, False)
                print(f"Plugin '{name}' disabled. Restart recommended.")
            elif sub == "install" and len(parts) > 2:
                name = parts[2]
                pdir = plugins.get_plugin_path(name)
                if not pdir or not pdir.exists():
                    print("Plugin not found in plugins/. Use /plugins list.")
                    continue
                pip_list, sys_map, req = _read_plugin_deps(pdir)
                mgr = _pkg_manager()
                sys_pkgs = sys_map.get(mgr or "", [])
                if req and req.exists():
                    print(f"Installing plugin deps from {req} …")
                    run_cmd([sys.executable, "-m", "pip", "install", "-r", str(req)], mode="write")
                if pip_list:
                    print("Installing plugin pip deps:", ", ".join(pip_list))
                    run_cmd([sys.executable, "-m", "pip", "install", *pip_list], mode="write")
                if sys_pkgs:
                    print(f"Installing plugin system deps ({mgr}):", ", ".join(sys_pkgs))
                    if mgr == "dnf":
                        run_cmd(["sudo", "dnf", "install", "-y", *sys_pkgs], mode="write")
                    elif mgr == "apt":
                        run_cmd(["sudo", "apt", "update"], mode="write")
                        run_cmd(["sudo", "apt", "install", "-y", *sys_pkgs], mode="write")
                    elif mgr == "pacman":
                        run_cmd(["sudo", "pacman", "-S", "--noconfirm", *sys_pkgs], mode="write")
                if not (req and req.exists()) and not pip_list and not sys_pkgs:
                    print("No plugin dependencies found (requirements.txt or plugin.json).")
            elif sub in {"install-all", "install_all"}:
                names = [it.get("name") for it in plugins.list_plugins()]
                for name in names:
                    if not name:
                        continue
                    parts = ["/plugins", "install", name]
                    line = " ".join(parts)
                    print(f"Installing deps for {name}…")
                    # Reuse handler by setting line and continuing
                    pdir = plugins.get_plugin_path(name)
                    if not pdir or not pdir.exists():
                        continue
                    pip_list, sys_map, req = _read_plugin_deps(pdir)
                    mgr = _pkg_manager()
                    sys_pkgs = sys_map.get(mgr or "", [])
                    if req and req.exists():
                        run_cmd([sys.executable, "-m", "pip", "install", "-r", str(req)], mode="write")
                    if pip_list:
                        run_cmd([sys.executable, "-m", "pip", "install", *pip_list], mode="write")
                    if sys_pkgs:
                        if mgr == "dnf":
                            run_cmd(["sudo", "dnf", "install", "-y", *sys_pkgs], mode="write")
                        elif mgr == "apt":
                            run_cmd(["sudo", "apt", "update"], mode="write")
                            run_cmd(["sudo", "apt", "install", "-y", *sys_pkgs], mode="write")
                        elif mgr == "pacman":
                            run_cmd(["sudo", "pacman", "-S", "--noconfirm", *sys_pkgs], mode="write")
            elif sub in {"uninstall", "remove"} and len(parts) > 2:
                name = parts[2]
                pdir = plugins.get_plugin_path(name)
                if not pdir or not pdir.exists():
                    print("Plugin not found in plugins/. Use /plugins list.")
                    continue
                ans = input(f"Uninstall plugin '{name}' and delete {pdir}? [y/N]: ").strip().lower()
                if ans not in {"y", "yes"}:
                    print("Cancelled.")
                    continue
                plugins.set_enabled(name, False)
                try:
                    shutil.rmtree(pdir)
                    print(f"Deleted plugin folder: {pdir}")
                except Exception as e:
                    print(f"Delete failed: {e}")
            elif sub == "install-git" and len(parts) > 2:
                url = parts[2]
                try:
                    from utils.runner import run_cmd as _run_cmd
                    print(f"Installing plugin from {url} …")
                    _run_cmd([sys.executable, "-m", "pip", "install", f"git+{url}"], mode="write")
                    plugins.reload()
                    print("Installed and reloaded plugins.")
                except Exception as e:
                    print(f"Install failed: {e}")
            elif sub == "scaffold" and len(parts) > 2:
                name = parts[2]
                try:
                    pkg_dir = BASE_DIR / "plugins" / name
                    init_py = pkg_dir / "__init__.py"
                    plugin_py = pkg_dir / "plugin.py"
                    if pkg_dir.exists():
                        print("Plugin package already exists.")
                    else:
                        pkg_dir.mkdir(parents=True, exist_ok=True)
                        init_py.write_text("from .plugin import get_plugin\n", encoding="utf-8")
                        class_name = f"{name.capitalize()}Plugin"
                        skeleton = (
                            "from __future__ import annotations\n\n"
                            "from pathlib import Path\n"
                            "from typing import Any, Dict, List, Tuple\n\n"
                            f"class {class_name}:\n"
                            f"    name = \"{name}\"\n\n"
                            "    def __init__(self, env: Dict[str, Any]) -> None:\n"
                            "        self.env = env\n"
                            "        self.BASE_DIR: Path = env.get(\"BASE_DIR\")  # type: ignore[assignment]\n"
                            "        self.run_cmd = env.get(\"run_cmd\")\n"
                            "        self.spawn_cmd = env.get(\"spawn_cmd\")\n\n"
                            "    def handle_command(self, line: str, cache: List[Path]) -> Tuple[bool, List[Path]]:\n"
                            f"        if line.startswith('/{name}'):\n"
                            f"            print('Hello from {name} plugin!')\n"
                            "            return True, cache\n"
                            "        return False, cache\n\n"
                            "    def handle_natural(self, text: str) -> bool:\n"
                            "        return False\n\n"
                            "    def print_extra_help(self) -> None:\n"
                            f"        print(\"    /{name}                      Example command from {name} plugin\")\n\n"
                            "    def llm_context(self) -> str:\n"
                            f"        return \"{name} plugin available. Prefer using its slash commands.\"\n\n"
                            "    def commands_schema(self) -> list[str]:\n"
                            f"        return [\"/{name}\"]\n\n\n"
                            f"def get_plugin(env: Dict[str, Any]) -> {class_name}:\n"
                            f"    return {class_name}(env)\n"
                        )
                        plugin_py.write_text(skeleton, encoding="utf-8")
                        print(f"Created plugin skeleton: {pkg_dir}")
                except Exception as e:
                    print(f"Scaffold failed: {e}")
            elif sub == "scan":
                try:
                    found = plugins.scan_filesystem()
                    print("Discovered plugin packages/modules:")
                    for it in found:
                        print(f"  - {it.get('module')}  ({it.get('type')})")
                    print("Use '/plugins enable NAME' to enable by plugin name (if applicable).")
                except Exception as e:
                    print(f"Scan failed: {e}")
            elif sub == "docs" and len(parts) > 2:
                name = parts[2]
                p = BASE_DIR / "docs" / "plugins" / f"{name}.md"
                if p.exists():
                    print(f"Plugin docs: {p}")
                else:
                    print("No docs found for that plugin.")
            else:
                print("Usage: /plugins list | /plugins enable NAME | /plugins disable NAME")
            continue
        if line.startswith("/install-nightly-backup"):
            try:
                parts = line.split()
                when = parts[1] if len(parts) > 1 else "02:30"
                hh, mm = when.split(":", 1)
                hh_i = max(0, min(23, int(hh)))
                mm_i = max(0, min(59, int(mm)))
                cron_line = f"{mm_i} {hh_i} * * * {sys.executable} {BASE_DIR / 'scripts' / 'backup_now.py'} >/dev/null 2>&1"
                # Fetch existing crontab (may fail if none)
                try:
                    existing = subprocess.check_output(["crontab", "-l"], text=True)
                except Exception:
                    existing = ""
                # Remove any previous installs of our backup line
                filtered = []
                for ln in existing.splitlines():
                    if "scripts/backup_now.py" in ln:
                        continue
                    filtered.append(ln)
                new_tab = "\n".join([*(l for l in filtered if l.strip()), cron_line]) + "\n"
                p = subprocess.Popen(["crontab", "-"], stdin=subprocess.PIPE, text=True)
                p.communicate(new_tab)
                if p.returncode == 0:
                    print(f"Installed nightly backup at {hh_i:02d}:{mm_i:02d}.")
                else:
                    print("Failed to install crontab entry.")
            except Exception as e:
                print(f"Install failed: {e}")
            continue
        if line == "/uninstall-nightly-backup":
            try:
                try:
                    existing = subprocess.check_output(["crontab", "-l"], text=True)
                except Exception:
                    existing = ""
                filtered = [ln for ln in existing.splitlines() if "scripts/backup_now.py" not in ln]
                new_tab = "\n".join([l for l in filtered if l.strip()]) + ("\n" if filtered else "")
                p = subprocess.Popen(["crontab", "-"], stdin=subprocess.PIPE, text=True)
                p.communicate(new_tab)
                if p.returncode == 0:
                    print("Removed nightly backup entry.")
                else:
                    print("Failed to update crontab.")
            except Exception as e:
                print(f"Uninstall failed: {e}")
            continue
        if line.startswith("/open "):
            try:
                idx = int(line.split()[1]) - 1
                if 0 <= idx < len(cached):
                    _open_path(cached[idx])
                else:
                    print("Invalid index")
            except Exception:
                print("Usage: /open N")
            continue
        if line.startswith("/run "):
            try:
                idx = int(line.split()[1]) - 1
                if 0 <= idx < len(cached):
                    _run_project(cached[idx])
                else:
                    print("Invalid index")
            except Exception:
                print("Usage: /run N")
            continue
        # Allow natural language intents via plugin handlers when input is not a slash command
        if not line.startswith("/"):
            try:
                if plugins.handle_natural(line):
                    continue
            except Exception:
                pass
            # Fallback: try lightweight controller to translate into slash commands
            try:
                from cloud_agent.system_controller import translate_to_actions
                core_commands = [
                    "/plugins list",
                    "/plugins list --about",
                    "/plugins enable NAME",
                    "/plugins disable NAME",
                    "/plugins reload",
                    "/plugins install NAME",
                    "/plugins install-all",
                    "/about NAME",
                    "/help",
                    "/openapp NAME",
                    "/apps [FILTER]",
                    "/web QUERY|URL",
                    "/webiso QUERY|URL",
                    "/openlast",
                    "/winlist",
                    "/focus NAME|N",
                    "/max NAME|N",
                    "/openfile PATH",
                    "/openpath NAME",
                    "/which NAME",
                ]
                allowed = core_commands + plugins.get_commands_schema()
                if allowed:
                    print("🤖 Interpreting request via fast controller…")
                    plan_cmds = translate_to_actions(line, allowed, plugins.get_llm_context())[:5]
                    did = False
                    for cmd in plan_cmds:
                        s = cmd if cmd.startswith('/') else '/' + cmd
                        handled, cached = plugins.handle_command(s, cached)
                        did = did or handled
                    if did:
                        print("✅ Executed actions via controller.")
                        continue
            except Exception:
                pass
        print("Unknown command. Type /help.")


if __name__ == "__main__":
    main()
