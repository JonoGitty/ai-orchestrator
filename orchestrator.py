#!/usr/bin/env python3
from __future__ import annotations

# Full-featured Orchestrator:
# - Reads prompt (CLI args > stdin > interactive)
# - Prompts for Save policy (A/S/D/K)
# - Routes natural commands and control intents via plugins
# - App generation is provided by the orchy_app_gen plugin (optional)

import os, sys, re, argparse, shutil, subprocess, time, json
import importlib.util
from pathlib import Path
from typing import Dict, Any
from urllib.request import Request, urlopen
from urllib.error import URLError

from utils.backup import create_backup
from utils.prompt import prompt_save_policy
from utils.runner import run_cmd, spawn_cmd
from utils.ui_dashboard import run_dashboard
from config import get_config_manager
from utils.connected import setup_email, list_inbox, setup_caldav, list_events
from plugins import get_plugin_registry
from cloud_agent.system_controller import translate_to_actions
from runtime.hummingbird import HummingbirdController
from runtime.sparrow import SparrowController
from runtime.origin import is_remote_origin

# ASCII banner shown in help/menu
BANNER = r"""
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
"""

# Universal project root: folder containing orchestrator.py
BASE_DIR = Path(__file__).resolve().parent

RUNNING_DIR = BASE_DIR / "RUNNING"
SAVED_DIR   = BASE_DIR / "SAVED"

RUNNING_DIR.mkdir(exist_ok=True, parents=True)
SAVED_DIR.mkdir(exist_ok=True, parents=True)

# Re-export app-gen helpers for tests and compatibility.
try:
    from plugins.orchy_app_gen.app_gen import classify_code as _classify_code
    from plugins.orchy_app_gen.app_gen import choose_root as _choose_root
except Exception:
    _classify_code = None
    _choose_root = None

def classify_code(code: str) -> str:
    if _classify_code:
        return _classify_code(code)
    if not code:
        return "PROGRAM"
    if any(re.search(p, code) for p in [
        r"\.mainloop\(", r"@app\.route", r"\bFlask\(", r"\bFastAPI\(",
        r"\bargparse\.ArgumentParser\(", r"\buvicorn\.run", r"\bgradio as gr",
        r"\bstreamlit as st", r"\bst\.", r"\bsubprocess\.(run|Popen)\("
    ]):
        return "PROGRAM"
    if sum(1 for ln in code.splitlines() if ln.strip()) >= 120:
        return "PROGRAM"
    return "ONE_OFF"

def choose_root(policy: str, is_program: bool) -> Path:
    if _choose_root:
        return _choose_root(policy, is_program, SAVED_DIR, RUNNING_DIR)
    if policy == "S":
        return SAVED_DIR
    if policy == "D":
        return RUNNING_DIR
    if policy == "K":
        return SAVED_DIR
    return SAVED_DIR if is_program else RUNNING_DIR

# Session state for interactive helpers
LAST_APPS: list[dict] = []
LAST_SERVER: dict = {"pid": 0, "url": ""}
LAST_WINDOWS: list[dict] = []  # [{id, cls, title}]
LAST_FS_RESULTS: list[Path] = []  # last smart search results for selection

# ---------- Plugins ----------
# Prepare a small environment dict that plugins can use (paths + helpers)
PLUGIN_ENV: dict[str, object] = {
    "BASE_DIR": BASE_DIR,
    "run_cmd": run_cmd,
    "spawn_cmd": spawn_cmd,
}
PLUGINS = get_plugin_registry(PLUGIN_ENV)
PLUGIN_ENV["get_llm_context"] = PLUGINS.get_llm_context


def _remote_policy_flag(name: str, default: bool = False) -> bool:
    try:
        sec = get_config_manager().config.security
        return bool(getattr(sec, name))
    except Exception:
        return default


def _remote_block(msg: str) -> None:
    print(f"[remote-policy] {msg}")


def _get_app_gen_plugin():
    try:
        return PLUGINS.get_plugin("orchy_app_gen")
    except Exception:
        return None


def _app_gen_unavailable() -> None:
    print("App generation is unavailable. Enable or install the orchy_app_gen plugin (use /plugins list).")

def _app_gen_ready() -> bool:
    if _get_app_gen_plugin() is None:
        _app_gen_unavailable()
        return False
    return True


def _app_gen_generate(user_prompt: str, policy: str) -> bool:
    plugin = _get_app_gen_plugin()
    if not plugin:
        _app_gen_unavailable()
        return False
    plugin.generate(user_prompt, policy)  # type: ignore[attr-defined]
    return True


def _app_gen_update(project_dir: Path, user_prompt: str) -> bool:
    plugin = _get_app_gen_plugin()
    if not plugin:
        _app_gen_unavailable()
        return False
    plugin.update(project_dir, user_prompt)  # type: ignore[attr-defined]
    return True


# ---------- Capability registry ----------
# Declare capabilities and their dependencies. Used by /tools and natural installs.
CAPABILITIES: dict[str, dict[str, object]] = {
    "filesystem": {"pip": [], "sys": {}, "binaries": []},
    "terminal":   {"pip": [], "sys": {}, "binaries": []},
    "screen":     {"pip": ["mss", "pyautogui"], "sys": {}, "binaries": []},
    "window":     {"pip": [], "sys": {"dnf": ["xdotool", "wmctrl"], "apt": ["xdotool", "wmctrl"], "pacman": ["xdotool", "wmctrl"]}, "binaries": ["xdotool", "wmctrl"]},
    "ocr":        {"pip": ["pytesseract", "opencv-python"], "sys": {"dnf": ["tesseract"], "apt": ["tesseract-ocr"], "pacman": ["tesseract"], "brew": ["tesseract"], "winget": ["Tesseract.Tesseract"], "choco": ["tesseract"]}, "binaries": ["tesseract"]},
    # New capabilities
    "audio":      {"pip": [], "sys": {"dnf": ["pavucontrol", "pulseaudio-utils"], "apt": ["pulseaudio-utils", "pavucontrol"], "pacman": ["pulseaudio", "pavucontrol"]}, "binaries": ["pactl"]},
    "bluetooth":  {"pip": [], "sys": {"dnf": ["bluez"], "apt": ["bluez"], "pacman": ["bluez"]}, "binaries": ["bluetoothctl"]},
    "devtools":   {"pip": [], "sys": {"dnf": ["gcc", "gcc-c++", "make", "cmake", "pkgconf-pkg-config", "python3-devel"], "apt": ["build-essential", "cmake", "pkg-config", "python3-dev"], "pacman": ["base-devel", "cmake", "pkgconf", "python"]}, "binaries": ["gcc", "make"]},
    "media":      {"pip": [], "sys": {"dnf": ["ffmpeg", "gstreamer1-plugins-base", "gstreamer1-plugins-good", "gstreamer1-plugins-bad-free"], "apt": ["ffmpeg", "gstreamer1.0-plugins-base", "gstreamer1.0-plugins-good", "gstreamer1.0-plugins-bad"], "pacman": ["ffmpeg", "gst-plugins-base", "gst-plugins-good", "gst-plugins-bad"]}, "binaries": ["ffmpeg"]},
    "ocr-langs":  {"pip": [], "sys": {"dnf": ["tesseract-langpack-eng"], "apt": ["tesseract-ocr-eng"], "pacman": ["tesseract-data", "tesseract-data-eng"], "brew": ["tesseract-lang"], "choco": ["tesseract"]}, "binaries": []},
    "wayland":    {"pip": [], "sys": {"dnf": ["wl-clipboard", "grim", "slurp", "wtype", "ydotool"], "apt": ["wl-clipboard", "grim", "slurp", "wtype", "ydotool"], "pacman": ["wl-clipboard", "grim", "slurp", "wtype", "ydotool"]}, "binaries": ["wl-copy", "grim", "slurp", "wtype", "ydotool"]},
    "containers": {"pip": [], "sys": {"dnf": ["podman", "docker", "docker-compose"], "apt": ["podman", "docker.io", "docker-compose"], "pacman": ["podman", "docker", "docker-compose"]}, "binaries": ["podman", "docker"]},
}

def _pkg_manager() -> str | None:
    for name in ("dnf", "apt", "pacman", "brew", "winget", "choco"):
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

def _pip_installed(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod.split("==")[0].replace("-","_")) is not None
    except Exception:
        return False

def _bin_present(name: str) -> bool:
    return shutil.which(name) is not None

def _pip_install(pkgs: list[str]) -> None:
    if not pkgs:
        return
    run_cmd([sys.executable, "-m", "pip", "install", *pkgs], mode="write")

def _sys_install(pkgs: list[str]) -> None:
    if not pkgs:
        return
    mgr = _pkg_manager()
    if mgr == "dnf":
        run_cmd(["sudo", "dnf", "install", "-y", *pkgs], mode="write")
    elif mgr == "apt":
        run_cmd(["sudo", "apt", "update"], mode="write")
        run_cmd(["sudo", "apt", "install", "-y", *pkgs], mode="write")
    elif mgr == "pacman":
        run_cmd(["sudo", "pacman", "-S", "--noconfirm", *pkgs], mode="write")
    elif mgr == "brew":
        run_cmd(["brew", "install", *pkgs], mode="write")
    elif mgr == "winget":
        for p in pkgs:
            run_cmd(["winget", "install", "--id", p, "-e"], mode="write")
    elif mgr == "choco":
        run_cmd(["choco", "install", "-y", *pkgs], mode="write")
    else:
        print("No supported system package manager detected (dnf/apt/pacman/brew/winget/choco).")

def _normalize_capability_name(name: str) -> str:
    n = name.strip().lower().replace(" ", "-")
    aliases = {
        "dev-tools": "devtools",
        "dev": "devtools",
        "ocr-languages": "ocr-langs",
        "ocr-langs": "ocr-langs",
        "wayland-tools": "wayland",
        "media-codecs": "media",
    }
    return aliases.get(n, n)

def _cap_status(name: str) -> tuple[bool, list[str]]:
    """Return (ready, missing_items) for a capability."""
    spec = CAPABILITIES.get(name) or {}
    missing: list[str] = []
    for p in (spec.get("pip") or []):
        if not _pip_installed(p):
            missing.append(f"pip:{p}")
    for b in (spec.get("binaries") or []):
        if not _bin_present(b):
            missing.append(f"bin:{b}")
    mgr = _pkg_manager()
    sys_map = spec.get("sys") or {}
    sys_pkgs = sys_map.get(mgr, []) if isinstance(sys_map, dict) else []
    for sp in sys_pkgs:
        # we can't fully verify package names, but if a required binary covers it, it will be ready
        pass
    return (len(missing) == 0, missing)

def _cap_list() -> list[tuple[str, str]]:
    rows: list[tuple[str,str]] = []
    try:
        enabled = (get_config_manager().config.to_dict() or {}).get("capabilities", {}) or {}
    except Exception:
        enabled = {}
    for name, spec in CAPABILITIES.items():
        status = "enabled" if enabled.get(name) else "disabled"
        pip_ok = all(_pip_installed(p) for p in (spec.get("pip") or []))
        bins = spec.get("binaries") or []
        bin_ok = all(_bin_present(b) for b in bins)
        ready = "ready" if (pip_ok and bin_ok) or (not spec.get("pip") and not bins) else "missing deps"
        rows.append((name, f"{status}, {ready}"))
    return rows

def _cap_enable(name: str, on: bool) -> None:
    mgr = get_config_manager()
    try:
        cfg = mgr.config.to_dict() or {}
    except Exception:
        cfg = {}
    caps = cfg.get("capabilities") or {}
    caps[name] = bool(on)
    cfg["capabilities"] = caps
    mgr.update_config(cfg)
    print(f"Capability '{name}' {'enabled' if on else 'disabled'}.")

def _cap_install(name: str) -> None:
    spec = CAPABILITIES.get(name)
    if not spec:
        print("Unknown capability. Use /tools list"); return
    sys_map = spec.get("sys") or {}
    mgr = _pkg_manager()
    sys_pkgs = sys_map.get(mgr, []) if isinstance(sys_map, dict) else []
    if sys_pkgs:
        print(f"Installing system packages for {name}: {', '.join(sys_pkgs)}")
        _sys_install(list(sys_pkgs))
    pip_pkgs = list(spec.get("pip") or [])
    if pip_pkgs:
        print(f"Installing Python packages for {name}: {', '.join(pip_pkgs)}")
        _pip_install(pip_pkgs)
    print("Done. You can now /tools enable", name)


# Known browsers (native and Flatpak ids)
BROWSER_BIN_CANDIDATES = [
    "brave", "brave-browser", "firefox", "chromium", "google-chrome",
    "microsoft-edge", "chrome", "vivaldi"
]
BROWSER_FLATPAK_APPIDS = [
    "com.brave.Browser", "org.mozilla.firefox", "org.chromium.Chromium",
    "com.google.Chrome", "com.vivaldi.Vivaldi"
]

# ---------- UI helpers ----------
def read_user_prompt() -> str:
    if len(sys.argv) > 1:
        return " ".join(sys.argv[1:])
    print(">> What would you like me to do?")
    if sys.stdin.isatty():
        try:
            return input("> ").strip()
        except EOFError:
            return ""
    return sys.stdin.read().strip()

# ---------- OS helpers & natural commands ----------
def _have(cmd: str) -> bool:
    return shutil.which(cmd) is not None

def _is_url(s: str) -> bool:
    return bool(re.match(r"^https?://", s.strip(), flags=re.I))

def _normalize_url_or_search(text: str) -> str:
    t = text.strip()
    if _is_url(t):
        return t
    # File path? leave to _open_path caller
    if "/" in t or t.startswith("~"):
        return t
    # Otherwise treat as web search
    q = re.sub(r"\s+", "+", t)
    return f"https://www.google.com/search?q={q}"

def _open_url(url: str) -> None:
    try:
        print(f"Opening URL: {url}")
        if sys.platform.startswith("linux"):
            spawn_cmd(["xdg-open", url])
        elif sys.platform == "darwin":
            spawn_cmd(["open", url])
        elif os.name == "nt":
            spawn_cmd(["cmd","/c","start","", url])
    except Exception:
        pass

def _open_path(p: Path) -> None:
    try:
        if sys.platform.startswith("linux"):
            spawn_cmd(["xdg-open", str(p)])
        elif sys.platform == "darwin":
            spawn_cmd(["open", str(p)])
        elif os.name == "nt":
            spawn_cmd(["explorer", str(p)])
    except Exception:
        pass

def _gtk_launch(app_id: str) -> bool:
    if not _have("gtk-launch"):
        return False
    try:
        spawn_cmd(["gtk-launch", app_id]); return True
    except Exception:
        return False

def _flatpak_find_app_id(query: str) -> str | None:
    if not _have("flatpak"):
        return None
    try:
        res = run_cmd(["flatpak","list","--app","--columns=name,application"], mode="read")
        out = res.get("stdout", "")
        q = query.lower()
        exact = None
        contains = None
        for ln in out.splitlines():
            parts = ln.split()
            if len(parts) < 2:
                continue
            name = " ".join(parts[:-1])
            appid = parts[-1]
            if name.lower() == q or appid.lower() == q:
                exact = appid
                break
            if q in name.lower() or q in appid.lower():
                if not contains:
                    contains = appid
        return exact or contains
    except Exception:
        return None

def _find_browser(isolated: bool = False) -> tuple[list[str], bool]:
    """Return (argv_prefix, is_flatpak). For isolated, prefer flatpak; else firejail+native.
    If nothing found, return ([], False)."""
    # Prefer Flatpak sandbox for isolated if available
    if _have("flatpak"):
        for appid in BROWSER_FLATPAK_APPIDS:
            try:
                out = subprocess.check_output(["flatpak", "info", appid], text=True, stderr=subprocess.DEVNULL)
                if out:
                    return (["flatpak", "run", appid], True)
            except Exception:
                continue
    # Native binaries
    for bin_name in BROWSER_BIN_CANDIDATES:
        path = shutil.which(bin_name)
        if path:
            if isolated and _have("firejail"):
                return (["firejail", "--private", path], False)
            return ([path], False)
    return ([], False)

def _launch_browser(url_or_query: str, isolated: bool = False) -> None:
    target = _normalize_url_or_search(url_or_query)
    # If given a path-like without schema, delegate to open path
    if not _is_url(target) and ("/" in target or target.startswith("~")):
        _open_path(Path(os.path.expanduser(target)))
        return
    launcher, is_flatpak = _find_browser(isolated=isolated)
    if launcher:
        try:
            print(f"Opening in browser{' (isolated)' if isolated else ''}: {target}")
            spawn_cmd([*launcher, target])
            return
        except Exception:
            pass
    # Fallback to system opener
    _open_url(target)

def _do_openapp(arg: str) -> bool:
    arg = arg.strip()
    if not arg:
        return False
    # Try direct binary
    try:
        if spawn_cmd([arg]) == 0:
            return True
    except Exception:
        pass
    # Try flatpak by id lookup
    app_id = _flatpak_find_app_id(arg)
    if app_id and _have("flatpak"):
        try:
            if spawn_cmd(["flatpak","run", app_id]) == 0:
                return True
        except Exception:
            pass
    # Try gtk-launch
    if _gtk_launch(arg):
        return True
    return False

def _list_desktop_apps(filter_text: str | None = None, *, quiet: bool = False) -> None:
    """Scan .desktop files and print a list; store in LAST_APPS for /openapp."""
    LAST_APPS.clear()
    roots = [
        Path.home()/".local/share/applications",
        Path("/usr/share/applications"),
    ]
    flt = (filter_text or "").strip().lower() or None
    seen = set()
    entries: list[tuple[str,str,str]] = []  # (name, app_id, exec)
    for r in roots:
        try:
            for f in r.glob("**/*.desktop"):
                try:
                    txt = f.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue
                name = ""
                exec_line = ""
                for ln in txt.splitlines():
                    if ln.startswith("Name=") and not name:
                        name = ln.split("=",1)[1].strip()
                    if ln.startswith("Exec=") and not exec_line:
                        exec_line = ln.split("=",1)[1].strip()
                app_id = f.stem
                if not name and app_id:
                    name = app_id
                if not name:
                    continue
                if flt and flt not in name.lower() and flt not in app_id.lower():
                    continue
                key = (name, app_id)
                if key in seen:
                    continue
                seen.add(key)
                # Strip desktop placeholders like %U %f
                exec_clean = re.sub(r"\s+%[UufF]", "", exec_line).strip()
                entries.append((name, app_id, exec_clean))
        except Exception:
            continue
    # sort and keep up to 200
    entries.sort(key=lambda t: t[0].lower())
    entries = entries[:200]
    for i, (name, app_id, exec_line) in enumerate(entries, 1):
        if not quiet:
            print(f"  {i:3d}. {name}    ({app_id})")
        LAST_APPS.append({"name": name, "app_id": app_id, "exec": exec_line})

def _openapp_by_index_or_name(tok: str) -> None:
    if tok.isdigit():
        idx = int(tok) - 1
        if 0 <= idx < len(LAST_APPS):
            ent = LAST_APPS[idx]
            # Prefer gtk-launch with app_id
            if ent.get("app_id") and _gtk_launch(ent["app_id"]):
                return
            # Fallback: flatpak run by id
            if ent.get("app_id") and _flatpak_find_app_id(ent["app_id"]):
                try:
                    if spawn_cmd(["flatpak","run", ent["app_id"]]) == 0: return
                except Exception:
                    pass
            # Exec fallback
            exe = (ent.get("exec") or "").split()
            if exe:
                try:
                    if spawn_cmd(exe) == 0: return
                except Exception:
                    pass
        print("Invalid index")
    else:
        if not _do_openapp(tok):
            if _try_open_app_by_name(tok):
                return
            # Try exact match in LAST_APPS by name
            for ent in LAST_APPS:
                if ent.get("name","" ).lower() == tok.lower():
                    _openapp_by_index_or_name(str(LAST_APPS.index(ent)+1)); return
            print("App not found")

def _normalize_app_name(name: str) -> str:
    n = (name or "").strip()
    n = re.sub(r"^the\s+", "", n, flags=re.I)
    n = re.sub(r"\s+(app|application|program)$", "", n, flags=re.I)
    return n.strip()

def _try_open_app_by_name(name: str) -> bool:
    n = _normalize_app_name(name)
    if not n:
        return False
    if _do_openapp(n):
        return True
    # Populate LAST_APPS with a filtered list without printing
    _list_desktop_apps(n, quiet=True)
    for i, ent in enumerate(LAST_APPS):
        nm = (ent.get("name") or "").lower()
        app_id = (ent.get("app_id") or "").lower()
        if n.lower() in nm or n.lower() in app_id:
            _openapp_by_index_or_name(str(i + 1))
            return True
    return False

def _audio_volume_set(percent: int) -> None:
    p = max(0, min(100, int(percent)))
    if _have("pactl"):
        run_cmd(["pactl","set-sink-volume","@DEFAULT_SINK@", f"{p}%"], mode="write", confirm=False)
    elif _have("amixer"):
        run_cmd(["amixer","-D","pulse","sset","Master", f"{p}%"], mode="write", confirm=False)

def _audio_volume_change(delta: int) -> None:
    d = int(delta)
    sign = "+" if d >= 0 else "-"
    val = abs(d)
    if _have("pactl"):
        run_cmd(["pactl","set-sink-volume","@DEFAULT_SINK@", f"{sign}{val}%"], mode="write", confirm=False)
    elif _have("amixer"):
        run_cmd(["amixer","-D","pulse","sset","Master", f"{val}%{sign}"], mode="write", confirm=False)

def _audio_mute(mute: bool) -> None:
    if _have("pactl"):
        run_cmd(["pactl","set-sink-mute","@DEFAULT_SINK@", "1" if mute else "0"], mode="write", confirm=False)
    elif _have("amixer"):
        run_cmd(["amixer","-D","pulse","sset","Master", "mute" if mute else "unmute"], mode="write", confirm=False)

def _brightness_set(percent: int) -> None:
    p = max(1, min(100, int(percent)))
    if _have("brightnessctl"):
        run_cmd(["brightnessctl","set", f"{p}%"], mode="write", confirm=False)
    else:
        # Fallback via sysfs (Linux)
        try:
            base = Path("/sys/class/backlight")
            for dev in base.iterdir():
                maxv = int((dev/"max_brightness").read_text().strip())
                val = int(maxv * (p/100.0))
                (dev/"brightness").write_text(str(val))
                break
        except Exception:
            pass

def _brightness_change(delta: int) -> None:
    if _have("brightnessctl"):
        sign = "+" if int(delta) >= 0 else "-"
        run_cmd(["brightnessctl","set", f"{abs(int(delta))}%{sign}"], mode="write", confirm=False)

# ---------- Bluetooth helpers ----------
def _btctl_lines(cmd_args: list[str]) -> list[str]:
    if not _have("bluetoothctl"):
        print("Bluetooth not available (missing bluetoothctl).")
        return []
    try:
        res = run_cmd(["bluetoothctl", *cmd_args], mode="read")
        return [ln.strip() for ln in res.get("stdout", "").splitlines() if ln.strip()]
    except Exception:
        return []

def _bluetooth_power(on: bool) -> None:
    if not _have("bluetoothctl"):
        print("Bluetooth not available (missing bluetoothctl).")
        return
    run_cmd(["bluetoothctl","power","on" if on else "off"], mode="write", confirm=False)
    print("Bluetooth:", "ON" if on else "OFF")

def _bluetooth_devices() -> list[tuple[str,str]]:
    # Returns list of (mac, name)
    lines = _btctl_lines(["devices"]) or []
    out: list[tuple[str,str]] = []
    for ln in lines:
        # Device XX:XX:... Name
        parts = ln.split(None, 2)
        if len(parts) >= 3 and parts[0].lower() == "device":
            out.append((parts[1], parts[2]))
    return out

def _bluetooth_print_devices() -> None:
    devs = _bluetooth_devices()
    if not devs:
        print("No Bluetooth devices discovered (try pairing first).")
        return
    print("Bluetooth devices:")
    for mac, name in devs[:50]:
        print(f"  {mac}  {name}")

def _resolve_bt_target(token: str) -> str | None:
    tok = token.strip().lower()
    # If looks like MAC
    if re.match(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$", tok):
        return token.strip()
    # Try fuzzy name match
    best = None; score = -1
    for mac, name in _bluetooth_devices():
        nm = (name or "").lower()
        sc = 0
        if nm == tok: sc = 100
        elif nm.startswith(tok): sc = 80
        elif tok in nm: sc = 60
        if sc > score:
            score = sc; best = mac
    return best

def _bluetooth_connect(token: str) -> None:
    mac = _resolve_bt_target(token)
    if not mac:
        print("Device not found."); return
    run_cmd(["bluetoothctl","connect", mac], mode="write", confirm=False)

def _bluetooth_disconnect(token: str) -> None:
    mac = _resolve_bt_target(token)
    if not mac:
        print("Device not found."); return
    run_cmd(["bluetoothctl","disconnect", mac], mode="write", confirm=False)

# ---------- Screenshot helpers ----------
def _screenshot_dir() -> Path:
    p = Path.home()/"Pictures"/"Screenshots"
    try: p.mkdir(parents=True, exist_ok=True)
    except Exception: pass
    return p

def _timestamp_name(prefix: str = "screenshot") -> str:
    import datetime
    return f"{prefix}-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.png"

def _screenshot(mode: str = "full", to_clipboard: bool = False, out_path: Path | None = None) -> None:
    # Prefer Wayland grim/slurp if present on Wayland
    wayland = bool(os.environ.get("WAYLAND_DISPLAY"))
    has_grim = _have("grim")
    has_slurp = _have("slurp")
    has_wlcopy = _have("wl-copy")
    has_gs = _have("gnome-screenshot")
    if out_path is None:
        out_path = _screenshot_dir()/ _timestamp_name()

    try:
        if wayland and has_grim:
            if to_clipboard and has_wlcopy:
                if mode == "area" and has_slurp:
                    # grim -g $(slurp) - | wl-copy
                    geom = run_cmd(["slurp"], mode="read").get("stdout", "").strip()
                    if geom:
                        run_cmd(["/bin/sh","-c", f"grim -g '{geom}' - | wl-copy"], shell=False, mode="write", confirm=False)
                        print("Screenshot copied to clipboard.")
                        return
                # full/window to clipboard
                run_cmd(["/bin/sh","-c", "grim - | wl-copy"], shell=False, mode="write", confirm=False)
                print("Screenshot copied to clipboard.")
                return
            # Save to file
            if mode == "area" and has_slurp:
                geom = run_cmd(["slurp"], mode="read").get("stdout", "").strip()
                if geom:
                    run_cmd(["grim","-g", geom, str(out_path)], mode="write", confirm=False)
                    print(f"Saved: {out_path}")
                    return
            # window fallback = area select
            run_cmd(["grim", str(out_path)], mode="write", confirm=False)
            print(f"Saved: {out_path}")
            return
        # Fallback to gnome-screenshot
        if has_gs:
            if to_clipboard:
                args = ["gnome-screenshot","-c"]
                if mode == "area": args += ["-a"]
                if mode == "window": args += ["-w"]
                run_cmd(args, mode="write", confirm=False)
                print("Screenshot copied to clipboard.")
                return
            args = ["gnome-screenshot","-f", str(out_path)]
            if mode == "area": args += ["-a"]
            if mode == "window": args += ["-w"]
            run_cmd(args, mode="write", confirm=False)
            print(f"Saved: {out_path}")
            return
    except Exception as e:
        print(f"Screenshot failed: {e}")
    print("Screenshot tools not available (need grim/slurp on Wayland or gnome-screenshot).")

# ---------- Audio device helpers ----------
def _list_audio_sinks() -> list[dict]:
    if not _have("pactl"):
        print("Audio control not available (missing pactl).")
        return []
    try:
        res = run_cmd(["pactl","list","short","sinks"], mode="read")
        items: list[dict] = []
        for ln in res.get("stdout", "").splitlines():
            parts = ln.split()  # idx, name, state, ...
            if not parts: continue
            idx = parts[0]; name = parts[1] if len(parts) > 1 else ""; items.append({"index": idx, "name": name})
        return items
    except Exception:
        return []

def _print_audio_sinks() -> None:
    sinks = _list_audio_sinks()
    if not sinks:
        print("No sinks found."); return
    print("Audio outputs (sinks):")
    for s in sinks:
        print(f"  {s['index']:>2}  {s['name']}")

def _match_sink(token: str) -> str | None:
    tok = token.strip().lower()
    sinks = _list_audio_sinks()
    # direct index
    if tok.isdigit():
        for s in sinks:
            if s["index"] == tok:
                return s["name"]
    # exact name or fuzzy
    best = None; score = -1
    for s in sinks:
        nm = s["name"].lower()
        sc = 0
        if nm == tok: sc = 100
        elif nm.startswith(tok): sc = 80
        elif tok in nm: sc = 60
        # common shortcuts
        elif tok in {"speakers","speaker"} and ("speaker" in nm or "analog-stereo" in nm): sc = 50
        elif tok in {"headphones","headset"} and ("headphone" in nm or "headset" in nm or "a2dp" in nm): sc = 50
        if sc > score:
            score = sc; best = s["name"]
    return best

def _set_default_sink(sink_name: str) -> None:
    run_cmd(["pactl","set-default-sink", sink_name], mode="write", confirm=False)
    # move running streams
    res = run_cmd(["pactl","list","short","sink-inputs"], mode="read")
    for ln in res.get("stdout", "").splitlines():
        parts = ln.split()
        if not parts: continue
        sid = parts[0]
        run_cmd(["pactl","move-sink-input", sid, sink_name], mode="write", confirm=False)
    print(f"Audio output switched to: {sink_name}")

def _audio_switch_output(token: str) -> None:
    nm = _match_sink(token)
    if not nm:
        print("Audio output not found.")
        return
    _set_default_sink(nm)

# ---------- Display helpers (X11/xrandr) ----------
def _xrandr_lines() -> list[str]:
    if not _have("xrandr"):
        print("Display control not available (missing xrandr).")
        return []
    try:
        res = run_cmd(["xrandr"], mode="read")
        return res.get("stdout", "").splitlines()
    except Exception:
        return []

def _list_displays() -> list[dict]:
    out: list[dict] = []
    cur = None
    for ln in _xrandr_lines():
        if not ln: continue
        if not ln.startswith(" "):
            parts = ln.split()
            if not parts: continue
            name = parts[0]; state = parts[1:3]
            connected = "connected" in state
            cur = {"name": name, "connected": connected, "modes": []}
            out.append(cur)
        else:
            if cur is None: continue
            m = ln.strip().split()[0]
            if "x" in m and m[0].isdigit():
                cur["modes"].append(m)
    return out

def _print_displays() -> None:
    lst = _list_displays()
    if not lst:
        print("No displays found or xrandr not available."); return
    print("Displays:")
    for d in lst:
        flag = "connected" if d["connected"] else "disconnected"
        print(f"  {d['name']}: {flag}  modes: {', '.join(d['modes'][:8])}")

def _set_resolution(output: str, resolution: str) -> None:
    run_cmd(["xrandr","--output", output, "--mode", resolution], mode="write", confirm=False)
    print(f"Resolution set: {output} -> {resolution}")

def _rotate_output(output: str, direction: str) -> None:
    direc = direction.lower()
    if direc in {"left","ccw"}: direc = "left"
    elif direc in {"right","cw"}: direc = "right"
    elif direc in {"inverted","flip"}: direc = "inverted"
    else: direc = "normal"
    run_cmd(["xrandr","--output", output, "--rotate", direc], mode="write", confirm=False)
    print(f"Rotated {output} -> {direc}")

def _display_mirror() -> None:
    # Best effort: choose first two connected outputs and mirror second to first
    ds = [d for d in _list_displays() if d.get("connected")]
    if len(ds) < 2:
        print("Need at least two connected displays."); return
    primary = ds[0]["name"]; other = ds[1]["name"]
    run_cmd(["xrandr","--output", other, "--same-as", primary, "--auto"], mode="write", confirm=False)
    print(f"Mirroring {other} to {primary}")

def _display_extend(direction: str = "right") -> None:
    ds = [d for d in _list_displays() if d.get("connected")]
    if len(ds) < 2:
        print("Need at least two connected displays."); return
    primary = ds[0]["name"]; other = ds[1]["name"]
    posflag = "--right-of" if direction.lower() != "left" else "--left-of"
    run_cmd(["xrandr","--output", other, posflag, primary, "--auto"], mode="write", confirm=False)
    print(f"Extended {other} {('to the right of' if posflag=='--right-of' else 'to the left of')} {primary}")

# ---------- System info (hardware) ----------
def _sysinfo(level: str = "basic") -> None:
    def _os_pretty() -> str:
        try:
            with open("/etc/os-release","r",encoding="utf-8") as f:
                data = f.read()
            m = re.search(r'^PRETTY_NAME=\"?([^\n\"]+)\"?', data, re.MULTILINE)
            return m.group(1) if m else "Linux"
        except Exception:
            return "Linux"
    print("System information:")
    try:
        res = run_cmd(["uname","-srmo"], mode="read")
        print("- Kernel:", (res.get("stdout") or "").strip())
    except Exception:
        pass
    print("- OS:", _os_pretty())
    # CPU
    cpu_model = ""; cores = ""
    try:
        res = run_cmd(["lscpu"], mode="read")
        out = res.get("stdout","")
        mm = re.search(r"Model name:\s*(.+)", out)
        if mm: cpu_model = mm.group(1).strip()
        mc = re.search(r"CPU\(s\):\s*(\d+)", out)
        if mc: cores = mc.group(1)
    except Exception:
        try:
            txt = Path("/proc/cpuinfo").read_text(errors="ignore")
            mm = re.search(r"model name\s*:\s*(.+)", txt)
            if mm: cpu_model = mm.group(1).strip()
            cores = str(len(re.findall(r"^processor\s*:.*$", txt, flags=re.MULTILINE)))
        except Exception:
            pass
    if cpu_model:
        print("- CPU:", cpu_model, (f"({cores} cores)" if cores else ""))
    # Memory
    try:
        mem = Path("/proc/meminfo").read_text(errors="ignore")
        mt = re.search(r"MemTotal:\s*(\d+) kB", mem)
        ma = re.search(r"MemAvailable:\s*(\d+) kB", mem)
        def kb_to_gb(k):
            return f"{(int(k)/1048576):.1f} GB"
        if mt:
            msg = f"- Memory: {kb_to_gb(mt.group(1))}"
            if ma:
                msg += f" (available {kb_to_gb(ma.group(1))})"
            print(msg)
    except Exception:
        pass
    # GPU
    try:
        # Use -E for extended regex to avoid shell-escaped alternation
        res = run_cmd(["sh","-lc","lspci | grep -Ei 'vga|3d' | head -n 2"], mode="read")
        g = (res.get("stdout") or "").strip()
        if g:
            print("- GPU:")
            for ln in g.splitlines():
                print("    ", ln)
    except Exception:
        pass
    # Disks
    try:
        res = run_cmd(["lsblk","-o","NAME,SIZE,TYPE,MOUNTPOINT","-e","7"], mode="read")
        out = (res.get("stdout") or "").splitlines()
        if out:
            print("- Disks:")
            for ln in out[:12]:
                print("    ", ln)
            if len(out) > 12:
                print("     …")
    except Exception:
        pass
    # USB count
    try:
        res = run_cmd(["lsusb"], mode="read")
        cnt = len([ln for ln in (res.get("stdout") or "").splitlines() if ln.strip()])
        print(f"- USB: {cnt} devices detected")
    except Exception:
        pass
    # Network brief
    try:
        if _have("ip"):
            res = run_cmd(["ip","-br","a"], mode="read")
            print("- Network:")
            for ln in (res.get("stdout") or "").splitlines()[:8]:
                print("    ", ln)
    except Exception:
        pass
    # Displays
    try:
        if _have("xrandr"):
            res = run_cmd(["xrandr","--listmonitors"], mode="read")
            out = (res.get("stdout") or "").strip()
            if out:
                first = out.splitlines()[0]
                print("- Monitors:", first)
    except Exception:
        pass
    # Audio outputs
    try:
        if _have("pactl"):
            res = run_cmd(["pactl","list","short","sinks"], mode="read")
            sinks = [ln for ln in (res.get("stdout") or "").splitlines() if ln.strip()]
            print(f"- Audio outputs: {len(sinks)}")
    except Exception:
        pass
    # Battery presence
    try:
        bat = any(p.name.startswith("BAT") for p in Path("/sys/class/power_supply").glob("BAT*"))
        if bat:
            print("- Battery: present")
    except Exception:
        pass

def _handle_natural_command(s: str) -> bool:
    t = s.strip()
    if not t:
        return True
    low = t.lower()
    # Let plugins intercept natural inputs first
    try:
        if PLUGINS.handle_natural(t):
            return True
    except Exception:
        pass
    # Freeform intent normalization: tolerate greetings/polite chatter
    def _strip_chatter(txt: str) -> str:
        txt2 = txt.strip()
        # Remove common leading chatter
        leaders = [
            r"^(hey|hi|hello|yo|hiya)[,!\s]+",
            r"^(please|pls|plz)\s+",
            r"^(can you|could you|would you|will you|may you|can u|could u|would u|i want you to|i'd like you to|i want to|i need you to)\s+",
            r"^(ok(?:ay)?|alright|so)\s+",
        ]
        for pat in leaders:
            txt2 = re.sub(pat, "", txt2, flags=re.I).strip()
        # Remove inline courtesies
        txt2 = re.sub(r"\bplease\b", "", txt2, flags=re.I)
        txt2 = re.sub(r"\bthanks?\b", "", txt2, flags=re.I)
        txt2 = re.sub(r"\bthank you\b", "", txt2, flags=re.I)
        # Collapse whitespace
        txt2 = re.sub(r"\s+", " ", txt2).strip()
        return txt2
    def _normalize_typos(txt: str) -> str:
        # Common typos and synonyms normalization (case-insensitive)
        pairs = [
            (r"\bpere?cent\b", "percent"),
            (r"\bprecent\b", "percent"),
            (r"\bbrigthness\b", "brightness"),
            (r"\bbrightnes\b", "brightness"),
            (r"\bbrughtness\b", "brightness"),
            (r"\bvolum\b", "volume"),
            (r"\bthne\b|\bhtne\b|\bhten\b|\btehn\b", "then"),
            (r"\bafterthat\b", "after that"),
            (r"afte\s*rthat", "after that"),
            (r"\bt\b", "to"),
        ]
        out = txt
        for pat, repl in pairs:
            out = re.sub(pat, repl, out, flags=re.I)
        return out
    t2 = _normalize_typos(_strip_chatter(t))
    low2 = t2.lower()
    # If the request is a multi-step browser/UI task, defer to controller
    try:
        ui_terms = {"ui control", "uicontrol"}
        browser_terms = {"browser", "firefox", "chrome", "chromium", "web"}
        multi_terms = {"download", "save", "find", "search", "look for", "open and", "then"}
        if any(k in low2 for k in ui_terms):
            return False
        if any(k in low2 for k in browser_terms) and any(k in low2 for k in multi_terms):
            return False
    except Exception:
        pass

    # Loose intent extraction anywhere in the sentence
    # e.g., "hello ai, i want you to search for cats on the internet"
    mabout = re.search(r"\b(?:about|describe|info|information)\b\s+(?:the\s+)?([A-Za-z0-9_\-]+)\s+plugin\b", low2)
    if mabout:
        name = mabout.group(1).strip()
        if name:
            _handle_command(f"/about {name}", []); return True
    if re.search(r"\babout\b", low2) and re.search(r"\bplugins?\b", low2):
        _handle_command("/plugins list --about", []); return True
    mloose = re.search(r"\b(search|look\s*up|google|duckduckgo)\b.*?\bfor\b\s+(.+)$", t2, flags=re.I)
    if mloose:
        q = mloose.group(2).strip()
        if q:
            _launch_browser(q, isolated=False)
            return True
    mloose2 = re.search(r"\bopen\b.*\b(browser|web\s*page|webpage|site)\b.*\b(to|for|about|at|with)\b\s+(.+)$", t2, flags=re.I)
    if mloose2:
        q = mloose2.group(3).strip()
        if q:
            _launch_browser(q, isolated=False)
            return True
    mloose2b = re.search(r"^(?:open|launch|start)(?:\s+up)?\s+(.+?)\s+(?:web\s*page|webpage|website|site)$", low2)
    if mloose2b:
        q = mloose2b.group(1).strip()
        if q:
            _launch_browser(q, isolated=False)
            return True
    mloose3 = re.search(r"\bopen\b.*\b(file|folder|directory)\b\s+(.+)$", t2, flags=re.I)
    if mloose3:
        path = mloose3.group(2).strip()
        if path:
            _open_path(Path(os.path.expanduser(path)))
            return True
    # ===== Web & search (rich translator) =====
    # Private/incognito intent
    if re.match(r"^(?:open|launch|start)\s+(?:private|incognito|isolated)\s+(?:browser|web\s*page|webpage|site)\s+(?:to|for|about|at|with)\s+.+$", low):
        q = re.sub(r"^(?:open|launch|start)\s+(?:private|incognito|isolated)\s+(?:browser|web\s*page|webpage|site)\s+(?:to|for|about|at|with)\s+", "", t, flags=re.I)
        _launch_browser(q.strip(), isolated=True); return True
    # "search for X and Y and Z" or comma-separated
    m_multi = re.match(r"^(?:search|websearch|look\s*up|google|duckduckgo)\s+(?:for\s+)?(.+)$", low)
    if m_multi:
        qs_raw = m_multi.group(1)
        parts = [p.strip() for p in re.split(r"\s+and\s+|,", qs_raw) if p.strip()]
        if parts:
            for q in parts[:5]:
                _launch_browser(q, isolated=False)
            return True
    def _open_targets(raw: str) -> bool:
        opened = False
        parts = [p.strip() for p in re.split(r"\s+and\s+", raw) if p.strip()]
        for q in parts[:5]:
            q2 = re.sub(r"^up\s+", "", q, flags=re.I)
            if "/" in q2 or q2.startswith("~"):
                _open_path(Path(os.path.expanduser(q2)))
                opened = True
                continue
            if _try_open_app_by_name(q2):
                opened = True
                continue
            # Try smart open (fuzzy filesystem search)
            if _smart_open(q2):
                opened = True
                continue
        if not opened:
            print("App not found. Use /apps to list installed apps or /web QUERY for browser.")
        return opened

    # "open X and Y" where X,Y look like app names
    m_open_multi = re.match(r"^(?:open|launch|start)\s+(?!app\s)(.+)$", low)
    if m_open_multi and " and " in low and not _is_url(t):
        qs_raw = m_open_multi.group(1)
        if len([p for p in re.split(r"\s+and\s+", qs_raw) if p.strip()]) >= 2:
            _open_targets(qs_raw)
            return True
    # Already added: combo open webpage to X and another searching for Y (kept above)
    # Quick natural synonyms for common slash commands
    if low in {"show windows","list windows","window list"}:
        _wm_list_windows(); return True
    mfocus = re.match(r"^focus\s+(.+)$", low)
    if mfocus:
        _wm_focus(mfocus.group(1).strip()); return True
    mmax = re.match(r"^(?:maximize|maximise)\s+(.+)$", low)
    if mmax:
        _wm_maximize(mmax.group(1).strip()); return True
    mmove = re.match(r"^move\s+(.+)\s+to\s+workspace\s+(\d+)$", low)
    if mmove:
        _wm_move_to_workspace(mmove.group(1).strip(), int(mmove.group(2))); return True
    if low.startswith("list apps") or low.startswith("show apps"):
        flt = t.split(None, 2)[2] if len(t.split()) > 2 else None
        _list_desktop_apps(flt); return True
    mopenapp = re.match(r"^open\s+app\s+(.+)$", low)
    if mopenapp:
        _openapp_by_index_or_name(mopenapp.group(1).strip()); return True
    mwhich = re.match(r"^(?:where is|which)\s+(.+)$", low)
    if mwhich:
        nm = mwhich.group(1).strip()
        path = shutil.which(nm) or ""
        print(path or "Not found"); return True
    if low in {"help","show help","what can you do"}:
        print_commands_help(); return True
    if low in {"hummingbird", "hummingbrid", "hb", "jarvis"}:
        _hummingbird_session(); return True
    # Natural installs and settings
    m = re.match(r"^install\s+pip\s+(.+)$", low)
    if m:
        _pip_install(m.group(1).strip().split()); return True
    m = re.match(r"^install\s+(?:system|sys)\s+(.+)$", low)
    if m:
        _sys_install(m.group(1).strip().split()); return True
    m = re.match(r"^(enable|disable)\s+([A-Za-z0-9\- ]+)$", low)
    if m:
        _cap_enable(_normalize_capability_name(m.group(2)), m.group(1)=="enable"); return True
    m = re.match(r"^install\s+(ocr|window|screen|audio|bluetooth|devtools|media|ocr-langs|wayland|containers)$", low)
    if m:
        _cap_install(_normalize_capability_name(m.group(1))); return True
    m = re.match(r"^set\s+model\s+([\w\-:.]+)$", low)
    if m:
        _handle_command(f"/set model {m.group(1)}", []); return True
    m = re.match(r"^set\s+temp(?:erature)?\s+([0-9.]+)$", low)
    if m:
        _handle_command(f"/set temperature {m.group(1)}", []); return True
    if low in {"open last","open last server","open last url"}:
        url = (LAST_SERVER.get("url") or "").strip()
        if url: _open_url(url)
        else: print("No last server URL saved.")
        return True
    # System info natural commands
    if low in {"system info","show system info","check hardware","show hardware","hardware info","my hardware"}:
        _sysinfo("basic"); return True
    msi = re.match(r"^(?:show|print|check)\s+(?:system|hardware)\s+info(?:\s+(full|basic))?$", low)
    if msi:
        _sysinfo(msi.group(1) or "basic"); return True
    # ===== Bluetooth =====
    if low in {"bluetooth on","enable bluetooth","turn on bluetooth"}:
        _bluetooth_power(True); return True
    if low in {"bluetooth off","disable bluetooth","turn off bluetooth"}:
        _bluetooth_power(False); return True
    if low in {"list bluetooth devices","show bluetooth devices","bluetooth devices"}:
        _bluetooth_print_devices(); return True
    mbtc = re.match(r"^(?:bluetooth\s+connect|connect\s+bluetooth)\s+(.+)$", low)
    if mbtc:
        _bluetooth_connect(mbtc.group(1).strip()); return True
    mbtd = re.match(r"^(?:bluetooth\s+disconnect|disconnect\s+bluetooth)\s+(.+)$", low)
    if mbtd:
        _bluetooth_disconnect(mbtd.group(1).strip()); return True
    # ===== Screenshots =====
    ms = re.match(r"^(?:take\s+)?screenshot(?:\s+(area|window|screen|full))?(?:\s+(?:to\s+clipboard|copy\s+to\s+clipboard))?(?:\s+save\s+to\s+(.+))?$", low)
    if ms:
        mode = ms.group(1) or "full"
        to_clip = bool(re.search(r"\bclipboard\b", low))
        path_raw = ms.group(2)
        outp = None
        if path_raw and not to_clip:
            # Named folders support
            if path_raw.strip() in {"pictures","screenshots"}:
                outp = _screenshot_dir()/ _timestamp_name()
            elif path_raw.strip() in {"desktop"}:
                outp = Path.home()/"Desktop"/ _timestamp_name()
            else:
                outp = Path(os.path.expanduser(path_raw.strip()))
                if outp.is_dir():
                    outp = outp / _timestamp_name()
        _screenshot(mode=mode if mode != "screen" else "full", to_clipboard=to_clip, out_path=outp)
        return True
    if low in {"screenshot","take screenshot","print screen"}:
        _screenshot(mode="full", to_clipboard=False, out_path=None); return True
    # ===== Audio device switching =====
    if low in {"list audio devices","list outputs","show audio devices","show outputs"}:
        _print_audio_sinks(); return True
    msw = re.match(r"^(?:switch|move|set|change)\s+(?:audio|sound|output)\s+(?:to\s+)?(.+)$", low)
    if msw:
        _audio_switch_output(msw.group(1).strip()); return True
    if low in {"use headphones","switch to headphones"}:
        _audio_switch_output("headphones"); return True
    if low in {"use speakers","switch to speakers"}:
        _audio_switch_output("speakers"); return True
    # ===== Displays / Monitors =====
    if low in {"list displays","list monitors","show displays","show monitors"}:
        _print_displays(); return True
    mres = re.match(r"^set\s+resolution\s+(\d{3,4}x\d{3,4})\s+(?:on|for)\s+([A-Za-z0-9-_.:]+)$", low)
    if mres:
        _set_resolution(mres.group(2), mres.group(1)); return True
    mrot = re.match(r"^rotate\s+([A-Za-z0-9-_.:]+)\s+(left|right|normal|inverted|cw|ccw|flip)$", low)
    if mrot:
        _rotate_output(mrot.group(1), mrot.group(2)); return True
    if low in {"mirror displays","mirror screens","enable mirroring"}:
        _display_mirror(); return True
    mext = re.match(r"^(?:extend|arrange)\s+(?:displays|screens)(?:\s+(left|right))?$", low)
    if mext:
        _display_extend(mext.group(1) or "right"); return True
    # Composite: "open a webpage to cats and dogs and do another searching for apricots"
    mcombo = re.match(r"^open\s+(?:a\s+)?(?:web\s*page|webpage|browser|site)\s+(?:to|for|about)\s+(.+?)(?:\s+and\s+(?:do\s+)?another\s+(?:web\s+)?(?:search|searching)\s+(?:for|about|on)\s+(.+))?$", low2)
    if mcombo:
        q1 = mcombo.group(1).strip()
        q2 = (mcombo.group(2) or "").strip()
        if q1:
            _launch_browser(q1, isolated=False)
        if q2:
            _launch_browser(q2, isolated=False)
        return True
    # Natural: "open the browser to X", "open browser at X"
    mb = re.match(r"^open\s+(?:the\s+)?(?:browser|firefox|chrome|chromium|brave|edge|web\s*page|webpage|site)\s+(?:to|at|with|for|about)\s+(.+)$", low2)
    if mb:
        _launch_browser(mb.group(1).strip(), isolated=False)
        return True
    # Natural: "do another search for X" (standalone follow-up)
    manother = re.match(r"^(?:do\s+)?another\s+(?:web\s+)?(?:search|searching)\s+(?:for|about|on)\s+(.+)$", low2)
    if manother:
        _launch_browser(manother.group(1).strip(), isolated=False)
        return True
    # ===== Shortcuts (natural language) =====
    if low in {"list shortcuts","show my shortcuts","show shortcuts"}:
        sc = get_config_manager().get_shortcuts()
        if not sc:
            print("No shortcuts defined. Use /shortcut set NAME URL")
        else:
            print("Shortcuts:")
            for k in sorted(sc.keys(), key=lambda s: s.lower()):
                print(f"  {k:15} -> {sc[k]}")
        return True
    mset2 = re.match(r"^(?:add|create|save|set)\s+shortcut\s+([A-Za-z0-9_-]+)\s*:\s*(\S+)$", low)
    if mset2:
        name = mset2.group(1)
        url = mset2.group(2)
        try:
            mgr = get_config_manager(); cur = mgr.get_shortcuts(); cur[name.lower()] = url
            mgr.update_config({"shortcuts": cur}); print(f"Set shortcut '{name}' -> {url}")
        except Exception as e:
            print(f"Failed to set shortcut: {e}")
        return True
    mrm2 = re.match(r"^(?:remove|delete|rm)\s+shortcut\s+([A-Za-z0-9_-]+)$", low)
    if mrm2:
        name = mrm2.group(1); mgr = get_config_manager(); cur = mgr.get_shortcuts()
        if cur.pop(name.lower(), None) is not None:
            mgr.update_config({"shortcuts": cur}); print(f"Removed shortcut '{name}'.")
        else:
            print("No such shortcut.")
        return True
    # URL shortcut management via natural language (original exact matcher)
    mset = re.match(r"^set\s+shortcut\s+([A-Za-z0-9_-]+)\s+to\s+(\S+)$", low)
    if mset:
        name = mset.group(1)
        # Use original text to preserve URL
        parts = t.split()
        try:
            idx = parts.index("to")
            url = " ".join(parts[idx+1:])
        except Exception:
            url = mset.group(2)
        try:
            mgr = get_config_manager()
            cur = mgr.get_shortcuts()
            cur[name.lower()] = url
            mgr.update_config({"shortcuts": cur})
            print(f"Set shortcut '{name}' -> {url}")
        except Exception as e:
            print(f"Failed to set shortcut: {e}")
        return True
    mrm = re.match(r"^(remove|delete|rm)\s+shortcut\s+([A-Za-z0-9_-]+)$", low)
    if mrm:
        name = mrm.group(2)
        mgr = get_config_manager()
        cur = mgr.get_shortcuts()
        if cur.pop(name.lower(), None) is not None:
            mgr.update_config({"shortcuts": cur})
            print(f"Removed shortcut '{name}'.")
        else:
            print("No such shortcut.")
        return True
    if low in {"list shortcuts","show shortcuts"}:
        sc = get_config_manager().get_shortcuts()
        if not sc:
            print("No shortcuts defined. Use /shortcut set NAME URL")
        else:
            print("Shortcuts:")
            for k in sorted(sc.keys(), key=lambda s: s.lower()):
                print(f"  {k:15} -> {sc[k]}")
        return True
    # Web search / browser open
    if low.startswith("search ") or low.startswith("web ") or low.startswith("browser "):
        q = t.split(None, 1)[1]
        _launch_browser(q, isolated=False)
        return True
    if low.startswith("webiso ") or low.startswith("private search ") or low.startswith("browser iso "):
        q = t.split(None, 1)[1]
        _launch_browser(q, isolated=True)
        return True
    # URLs
    if _is_url(t) or low.startswith("open http"):
        url = t.split(None,1)[1] if low.startswith("open http") and len(t.split())>1 else t
        _open_url(url)
        return True
    # ===== Files & folders =====
    # Friendly folder names
    def _resolve_named_folder(lbl: str) -> Path | None:
        maps = {
            "downloads": Path.home()/"Downloads",
            "documents": Path.home()/"Documents",
            "desktop": Path.home()/"Desktop",
            "pictures": Path.home()/"Pictures",
            "music": Path.home()/"Music",
            "videos": Path.home()/"Videos",
        }
        k = lbl.strip().lower().replace("my ", "").replace(" folder", "").replace(" directory", "")
        return maps.get(k)
    m = re.match(r"^open\s+(file|folder|directory)\s+(.+)$", low)
    if m:
        raw = t.split(None,2)[2]
        named = _resolve_named_folder(raw)
        path = str(named) if named else raw
        _open_path(Path(os.path.expanduser(path)))
        return True
    mls = re.match(r"^(?:list|show)\s+files(?:\s+in\s+(.+))?$", low)
    if mls:
        target = mls.group(1) or str(Path.home())
        named = _resolve_named_folder(target) or Path(os.path.expanduser(target))
        _fs_list(str(named))
        return True
    # Find files by name
    mfind = re.match(r"^(?:find|search)\s+files?\s+(?:named\s+)?(.+?)\s+(?:in|under)\s+(.+)$", low)
    if mfind:
        name = mfind.group(1).strip(); root = mfind.group(2).strip()
        _fs_find(root, name); return True
    # Grep file contents
    mgrep = re.match(r"^(?:grep|search)\s+for\s+(.+?)\s+(?:in|under)\s+(.+)$", low)
    if mgrep:
        patt = mgrep.group(1).strip(); root = mgrep.group(2).strip()
        _fs_grep(root, patt); return True
    # Read/print file
    mread = re.match(r"^(?:read|print|show)\s+file\s+(.+)$", low)
    if mread:
        _fs_read(t.split(None,2)[2]); return True
    # Create folder
    mmk = re.match(r"^(?:create|make)\s+(?:folder|directory)\s+(.+)$", low)
    if mmk:
        _fs_mkdir(t.split(None,2)[2]); return True
    # Delete file/folder
    mdel = re.match(r"^(?:delete|remove|rm)\s+(?:file|folder|directory)?\s*(.+)$", low)
    if mdel:
        _fs_delete(t.split(None,1)[1]); return True
    # Move/rename
    mmv = re.match(r"^(?:move|rename)\s+(.+?)\s+to\s+(.+)$", low)
    if mmv:
        _fs_move(mmv.group(1), mmv.group(2)); return True
    # Copy
    mcp = re.match(r"^copy\s+(.+?)\s+to\s+(.+)$", low)
    if mcp:
        _fs_copy(mcp.group(1), mcp.group(2)); return True
    # Write/append content
    mwr = re.match(r"^write\s+(?:to\s+)?file\s+([^:]+):\s+(.+)$", t, flags=re.I)
    if mwr:
        _fs_write(mwr.group(1), mwr.group(2), append=False); return True
    mapd = re.match(r"^append\s+(?:to\s+)?file\s+([^:]+):\s+(.+)$", t, flags=re.I)
    if mapd:
        _fs_write(mapd.group(1), mapd.group(2), append=True); return True
    # Plan/build from a file specification
    mplan = re.match(r"^(?:use|read|reference)\s+(?:the\s+)?file\s+(?:\"([^\"]+)\"|'([^']+)'|(\S+))\s+(?:to\s+)?(?:make|create|build)\s+(?:a\s+)?(?:plan|project|app)(?:\s+for\s+(.+))?$", t, flags=re.I)
    if mplan:
        path = mplan.group(1) or mplan.group(2) or mplan.group(3)
        desc = (mplan.group(4) or "").strip()
        composed = _compose_plan_prompt_from_file(path, desc)
        if not _app_gen_ready():
            return True
        policy = prompt_save_policy(default="A")
        if policy is not None:
            _app_gen_generate(composed, policy)
        else:
            print("Cancelled.")
        return True
    # Smart open with 'under' phrasing or filesystem wording
    if re.search(r"\bunder\b", low) or re.search(r"\b(my\s+)?(file|folder|directory)\b", low):
        q = t
        if q.lower().startswith("open "):
            q = q[5:]
        _smart_open(q); return True
    # Open by name / app
    m2 = re.match(r"^open\s+(.+)$", low)
    if m2:
        target = t.split(None, 1)[1]
        target = re.sub(r"^up\s+", "", target, flags=re.I)
        # path-like
        if "/" in target or target.startswith("~"):
            _open_path(Path(os.path.expanduser(target)))
            return True
        if _try_open_app_by_name(target):
            return True
        # Try smart open (fuzzy filesystem search)
        if _smart_open(target):
            return True
        print("App not found. Use /apps to list installed apps or /web QUERY for browser.")
        return True
    # ===== Audio volume =====
    if re.match(r"^volume\s+up$", low):
        _audio_volume_change(+5); return True
    if re.match(r"^volume\s+down$", low):
        _audio_volume_change(-5); return True
    m = re.match(r"^volume\s+(\d{1,3})\s*(?:%|percent)?$", low)
    if m:
        _audio_volume_set(int(m.group(1))); return True
    m = re.match(r"^(?:set\s+)?volume\s+to\s+(\d{1,3})\s*(?:%|percent)?$", low)
    if m:
        _audio_volume_set(int(m.group(1))); return True
    m = re.match(r"^(?:increase|raise)\s+volume\s+(\d{1,2})\s*(?:%|percent)?$", low)
    if m:
        _audio_volume_change(int(m.group(1))); return True
    m = re.match(r"^(?:decrease|lower|reduce)\s+volume\s+(\d{1,2})\s*(?:%|percent)?$", low)
    if m:
        _audio_volume_change(-int(m.group(1))); return True
    if low == "mute":
        _audio_mute(True); return True
    if low == "unmute":
        _audio_mute(False); return True
    # ===== Brightness =====
    m = re.match(r"^brightness\s+(\d{1,3})\s*(?:%|percent)?$", low)
    if m:
        _brightness_set(int(m.group(1))); return True
    if re.match(r"^brightness\s+up$", low):
        _brightness_change(+5); return True
    if re.match(r"^brightness\s+down$", low):
        _brightness_change(-5); return True
    m = re.match(r"^(?:set\s+)?brightness\s+to\s+(\d{1,3})\s*(?:%|percent)?$", low)
    if m:
        _brightness_set(int(m.group(1))); return True
    m = re.match(r"^turn\s+(?:the\s+|my\s+)?brightness\s+to\s+(\d{1,3})\s*(?:%|percent)?$", low)
    if m:
        _brightness_set(int(m.group(1))); return True
    m = re.match(r"^(?:increase|raise)\s+brightness\s+(\d{1,2})\s*(?:%|percent)?$", low)
    if m:
        _brightness_change(int(m.group(1))); return True
    m = re.match(r"^(?:decrease|lower|reduce)\s+brightness\s+(\d{1,2})\s*(?:%|percent)?$", low)
    if m:
        _brightness_change(-int(m.group(1))); return True
    # ===== DND =====
    if low in {"dnd on", "do not disturb on"}:
        _dnd_set(True); return True
    if low in {"dnd off", "do not disturb off"}:
        _dnd_set(False); return True
    if low in {"enable dnd","turn on dnd","turn on do not disturb","disable notifications"}:
        _dnd_set(True); return True
    if low in {"disable dnd","turn off dnd","turn off do not disturb","enable notifications"}:
        _dnd_set(False); return True
    # ===== Wi‑Fi =====
    if low == "wifi on":
        _wifi_radio(True); return True
    if low == "wifi off":
        _wifi_radio(False); return True
    if low == "wifi list":
        _wifi_list(); return True
    m = re.match(r"^wifi\s+connect\s+([^\s]+)(?:\s+(.+))?$", low)
    if m:
        ssid = m.group(1)
        pwd = m.group(2) if m.lastindex and m.group(2) else None
        _wifi_connect(ssid, pwd); return True
    if re.match(r"^(?:turn|switch|set)\s+wifi\s+on$", low):
        _wifi_radio(True); return True
    if re.match(r"^(?:turn|switch|set)\s+wifi\s+off$", low):
        _wifi_radio(False); return True
    # connect/join wifi SSID [password PASS], SSID/PASS may be quoted or unquoted
    mw = re.match(r'^(?:connect|join)\s+wifi\s+(?:"([^"]+)"|\'([^\']+)\'|([^\s]+))(?:\s+(?:password|pass)\s+(?:"([^"]+)"|\'([^\']+)\'|([^\s]+)))?$', low)
    if mw:
        ssid = mw.group(1) or mw.group(2) or mw.group(3)
        pwd = mw.group(4) or mw.group(5) or mw.group(6)
        _wifi_connect(ssid, pwd); return True
    # ===== Email & Calendar natural phrases =====
    if low in {"read my email","show inbox","check email"}:
        _handle_command("/email inbox default 10", []); return True
    if low in {"show my calendar","today's calendar","calendar today"}:
        _handle_command("/calendar today default", []); return True
    if low in {"calendar this week","show my week","calendar week"}:
        _handle_command("/calendar week default", []); return True
    # Gmail setup (IMAP) intent
    if re.search(r"\b(connect|setup|configure)\b", low) and re.search(r"\b(gmail|google\s+mail)\b", low):
        _handle_command("/email setup gmail", []); return True
    # General email/calendar setup (natural)
    memail = re.match(r"^(?:email|mail)\s+setup(?:\s+([A-Za-z0-9_-]+))?$", low)
    if memail:
        alias = memail.group(1) or "default"
        _handle_command(f"/email setup {alias}", []); return True
    mcal = re.match(r"^calendar\s+setup(?:\s+([A-Za-z0-9_-]+))?$", low)
    if mcal:
        alias = mcal.group(1) or "default"
        _handle_command(f"/calendar setup {alias}", []); return True
    # ===== Project edit/update (apply into existing) =====
    # Patterns like: "edit my music maker tool and add more instruments"
    medit = re.match(r"^(?:edit|update|modify)\s+(?:my\s+)?(.+?)(?:\s+(?:to|and|by|with)\s+(.+))?$", low)
    if medit:
        proj_name = medit.group(1).strip()
        desc = (medit.group(2) or "").strip()
        target = _find_project_by_fuzzy(proj_name)
        if target:
            brief = desc or t
            prompt = f"Update the existing project at {target} named '{target.name}'. {brief}. Keep existing functionality."
            print(f"Updating project: {target.name}")
            _app_gen_update(target, prompt)
            return True
        else:
            print("Project not found. Use /history to list recent projects.")
            return True
    # "add X to Y" → treat as edit
    madd = re.match(r"^(?:add|include|enable|integrate)\s+(.+?)\s+(?:to|into|in)\s+(.+)$", low)
    if madd:
        features = madd.group(1).strip(); proj = madd.group(2).strip()
        target = _find_project_by_fuzzy(proj)
        if target:
            prompt = f"Update the existing project at {target} named '{target.name}'. Please add: {features}. Keep existing functionality."
            print(f"Updating project: {target.name}")
            _app_gen_update(target, prompt)
            return True
        else:
            print("Project not found. Use /history to list recent projects.")
            return True
    # "check dependencies for X" → run dependency checker
    mdeps = re.match(r"^(?:check|show)\s+(?:deps|dependencies)\s+(?:for\s+)?(.+)$", low)
    if mdeps:
        proj = mdeps.group(1).strip()
        target = _find_project_by_fuzzy(proj)
        if not target:
            print("Project not found. Use /history to list recent projects."); return True
        try:
            from runtime.plan_runner import check_project_dependencies as _chk
            rep = _chk(target)
            print(f"Dependency check for {target}:")
            issues = rep.get("issues") or []
            if not issues:
                msg = rep.get("message") or "No native dependency issues detected."
                print(msg)
            else:
                for item in issues:
                    print(f"- {item.get('package')}")
                    for chk in item.get("checks", []) or []:
                        print(f"    {chk}")
                    sug = item.get("suggest") or {}
                    if sug:
                        if sug.get("fedora"): print("    Fedora:", sug.get("fedora"))
                        if sug.get("ubuntu"): print("    Ubuntu:", sug.get("ubuntu"))
        except Exception as e:
            print(f"Dependency check failed: {e}")
        return True
    # Backups (broad intent detection)
    mtime = re.match(r"^(install|schedule)\s+(nightly|daily)\s+backup(?:\s+at\s+(\d{1,2}):(\d{2}))?$", low)
    if mtime:
        hh = mtime.group(3) or "02"; mm = mtime.group(4) or "30"
        _handle_command(f"/install-nightly-backup {hh}:{mm}", [])
        return True
    if low in {"remove nightly backup","uninstall nightly backup","cancel backup schedule"}:
        _handle_command("/uninstall-nightly-backup", [])
        return True
    if low in {"backup now","create backup","make backup"}:
        _handle_command("/backup", [])
        return True
    # Catch generic phrasing containing 'backup' and a control verb
    if re.search(r"\bback\s*up\b|\bbackup\b", low) and "plugin" not in low:
        if re.search(r"\b(schedule|install|nightly|daily)\b", low):
            # Try to extract a time like HH:MM
            mhh = re.search(r"(\d{1,2}):(\d{2})", low)
            if mhh:
                _handle_command(f"/install-nightly-backup {mhh.group(1)}:{mhh.group(2)}", [])
            else:
                _handle_command("/install-nightly-backup 02:30", [])
            return True
        # Otherwise treat as immediate backup
        if re.search(r"\b(now|do|run|start|perform|create|make)\b", low) or True:
            _handle_command("/backup", [])
            return True
    # Variants like "do a backup", "run backup"
    if re.match(r"^(?:do|run|start|perform)\s+(?:a\s+)?backup$", low):
        _handle_command("/backup", [])
        return True
    # ===== VPN =====
    m = re.match(r"^vpn\s+up\s+(.+)$", low)
    if m:
        _vpn_up(m.group(1).strip()); return True
    m = re.match(r"^vpn\s+down\s+(.+)$", low)
    if m:
        _vpn_down(m.group(1).strip()); return True
    m = re.match(r"^(?:connect|enable)\s+vpn\s+(.+)$", low)
    if m:
        _vpn_up(m.group(1).strip()); return True
    m = re.match(r"^(?:disconnect|disable)\s+vpn\s+(.+)$", low)
    if m:
        _vpn_down(m.group(1).strip()); return True
    # ===== Projects history & actions =====
    if low in {"show history","list projects","recent projects","show recent projects","history"}:
        lst = _list_projects(); _print_history(lst); return True
    mopenproj = re.match(r"^(?:open|launch)\s+(?:project\s+)?(\d+)$", low)
    if mopenproj:
        try:
            idx = int(mopenproj.group(1)) - 1; lst = _list_projects()
            if 0 <= idx < len(lst): _open_path(lst[idx]); _run_launcher(lst[idx])
            else: print("Invalid index")
        except Exception: print("Usage: open project N")
        return True
    mrunproj = re.match(r"^run\s+(?:project\s+)?(\d+)$", low)
    if mrunproj:
        try:
            idx = int(mrunproj.group(1)) - 1; lst = _list_projects()
            if 0 <= idx < len(lst): _run_launcher(lst[idx])
            else: print("Invalid index")
        except Exception: print("Usage: run project N")
        return True
    mprune = re.match(r"^(?:prune|clean)\s+(?:running\s+)?projects?\s+(?:older\s+than\s+)?(\d+)\s+days?$", low)
    if mprune:
        days = int(mprune.group(1)); cutoff = time.time() - days*86400; removed = 0
        for p in RUNNING_DIR.iterdir():
            try:
                if p.is_dir() and p.stat().st_mtime < cutoff:
                    shutil.rmtree(p, ignore_errors=True); removed += 1
            except Exception:
                pass
        print(f"Pruned {removed} projects older than {days} days from RUNNING/."); return True
    # ===== Tools & utilities =====
    if low in {"setup","run setup","detect tools","check tools"}:
        _do_setup(); return True
    if low in {"agent setup","setup agent","coworker setup","assistant setup"}:
        _agent_setup(); return True
    if low in {"wizard","first run wizard","first-run wizard"}:
        _do_wizard(); return True
    if low in {"sweep","system sweep","run sweep"}:
        _do_sweep(); return True
    if low in {"backup now","create backup","make backup","backup"}:
        _handle_command("/backup", []); return True
    minsched = re.match(r"^(?:schedule|install|set\s+up)\s+(?:nightly|daily)\s+backup\s+(?:at\s+)?(\d{1,2}):(\d{2})$", low)
    if minsched:
        hh, mm = minsched.group(1), minsched.group(2)
        _handle_command(f"/install-nightly-backup {hh}:{mm}", []); return True
    if low in {"cancel nightly backup","remove nightly backup","uninstall nightly backup"}:
        _handle_command("/uninstall-nightly-backup", []); return True
    if low in {"dashboard","open dashboard","show dashboard"}:
        try: run_dashboard(BASE_DIR)
        except Exception as e: print(f"Dashboard error: {e}")
        return True
    if low in {"open gui","launch gui","start gui","gui","open starkygui","launch starkygui"}:
        try:
            # Launch StarkyGUI web shell (QtWebEngine)
            spawn_cmd([sys.executable, '-m', 'starkygui_app.web_main'])
            print("Launched StarkyGUI web shell.")
        except Exception as e:
            print(f"StarkyGUI launch error: {e}")
        return True
    mlog = re.match(r"^(?:show|tail|print)\s+(?:logs?|command\s+log)(?:\s+(\d+))?$", low)
    if mlog:
        try:
            n = int(mlog.group(1)) if mlog.group(1) else 20
        except Exception:
            n = 20
        logp = BASE_DIR / "runtime" / "command_log.jsonl"
        if not logp.exists():
            print("No command log yet."); return True
        try:
            lines = logp.read_text(encoding="utf-8", errors="ignore").splitlines()
            tail = lines[-n:] if n > 0 else lines
            for ln in tail: print(ln)
        except Exception as e:
            print(f"log read failed: {e}")
        return True
    return False

# ---------- DND / Wi‑Fi / VPN / Window mgmt ----------
def _dnd_set(on: bool) -> None:
    # GNOME via gsettings
    if _have("gsettings"):
        try:
            run_cmd(["gsettings","set","org.gnome.desktop.notifications","show-banners", "false" if on else "true"], mode="write", confirm=False) 
            print("DND:", "ON" if on else "OFF")
            return
        except Exception:
            pass
    print("DND toggle not supported on this system (missing gsettings).")

def _wifi_radio(on: bool) -> None:
    if _have("nmcli"):
        try:
            run_cmd(["nmcli","radio","wifi", "on" if on else "off"], mode="write", confirm=False) 
            print("Wi‑Fi:", "ON" if on else "OFF")
            return
        except Exception:
            pass
    print("Wi‑Fi control not available (missing nmcli).")

def _wifi_list() -> None:
    if _have("nmcli"):
        try:
            res = run_cmd(["nmcli","-t","-f","SSID,SIGNAL,SECURITY","dev","wifi"], mode="read")
            lines = [ln for ln in res.get("stdout", "").splitlines() if ln.strip()]
            print("Nearby Wi‑Fi networks:")
            for ln in lines[:30]:
                print("  ", ln)
            return
        except Exception as e:
            print(f"wifi list failed: {e}")
            return
    print("Wi‑Fi list not available (missing nmcli).")

def _wifi_connect(ssid: str, password: str | None) -> None:
    if _have("nmcli"):
        try:
            cmd = ["nmcli","dev","wifi","connect", ssid]
            if password:
                cmd += ["password", password]
            run_cmd(cmd, mode="write", confirm=False)
            return
        except Exception as e:
            print(f"wifi connect failed: {e}")
            return
    print("Wi‑Fi connect not available (missing nmcli).")

def _vpn_up(name: str) -> None:
    if _have("nmcli"):
        try:
            run_cmd(["nmcli","con","up","id", name], mode="write", confirm=False)
            return
        except Exception:
            pass
    print("VPN up not available (missing nmcli or bad name).")

def _vpn_down(name: str) -> None:
    if _have("nmcli"):
        try:
            run_cmd(["nmcli","con","down","id", name], mode="write", confirm=False)
            return
        except Exception:
            pass
    print("VPN down not available (missing nmcli or bad name).")

def _collect_windows() -> list[dict]:
    """Collect windows using wmctrl -lx and return list of dicts {id, cls, title}."""
    if not _have("wmctrl"):
        return []
    items: list[dict] = []
    try:
        res = run_cmd(["wmctrl", "-lx"], mode="read")
        out = res.get("stdout", "")
        for ln in out.splitlines():
            # Format: 0x01200007  0 hostname wmclass  title...
            parts = ln.split(None, 4)
            if len(parts) < 5:
                continue
            wid, desk, host, wmclass, title = parts
            items.append({"id": wid, "cls": wmclass, "title": title})
    except Exception:
        pass
    return items

def _wm_list_windows() -> None:
    if not _have("wmctrl"):
        print("wmctrl not installed.")
        return
    try:
        LAST_WINDOWS.clear()
        LAST_WINDOWS.extend(_collect_windows())
        if not LAST_WINDOWS:
            print("No windows found.")
            # Wayland hint: wmctrl only sees X11/XWayland windows
            sess = os.environ.get("XDG_SESSION_TYPE", "").lower()
            if sess == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
                print("Note: On Wayland, wmctrl may not see native Wayland windows.")
                print("- Try listing again after opening an app (e.g. /apps then /openapp 1).")
                print("- If possible, run under an X11 session for full wmctrl support.")
            return
        for i, w in enumerate(LAST_WINDOWS[:50], 1):
            print(f"  {i:2d}. {w['title']}    ({w['cls']})")
        if len(LAST_WINDOWS) > 50:
            print("… (truncated)")
    except Exception as e:
        print(f"wmctrl failed: {e}")

def _resolve_window_token(token: str) -> str | None:
    """Resolve a user token to a window id. Accepts index (e.g. '3' or '#3') or fuzzy title/class.
    Returns the window id (hex like '0x01200007') or None.
    """
    tok = token.strip()
    if tok.startswith('#'):
        tok = tok[1:]
    if tok.isdigit() and LAST_WINDOWS:
        idx = int(tok) - 1
        if 0 <= idx < len(LAST_WINDOWS):
            return LAST_WINDOWS[idx]['id']
    # Fallback: collect fresh list and fuzzy match
    windows = LAST_WINDOWS or _collect_windows()
    if not windows:
        return None
    low = tok.lower()
    best_id = None
    best_score = -1
    for w in windows:
        title = (w.get('title') or '').lower()
        cls = (w.get('cls') or '').lower()
        score = 0
        if title == low or cls == low:
            score = 100
        elif title.startswith(low) or cls.startswith(low):
            score = 80
        elif low in title or low in cls:
            score = 60
        if score > best_score:
            best_score = score
            best_id = w['id']
    return best_id

def _wm_focus(name: str) -> None:
    if _have("wmctrl"):
        try:
            wid = _resolve_window_token(name)
            if wid:
                rc = run_cmd(["wmctrl", "-ia", wid], mode="write", confirm=False).get("rc", 1)
                if rc == 0:
                    print(f"Focused window: {name}")
                    return
            # Fallback: name-based
            rc = run_cmd(["wmctrl", "-a", name], mode="write", confirm=False).get("rc", 1)
            if rc == 0:
                print(f"Focused window: {name}")
            else:
                print("Focus failed (window not found).")
            return
        except Exception:
            pass
    print("Focus failed (wmctrl not available or window not found).")

def _wm_maximize(name: str) -> None:
    if _have("wmctrl"):
        try:
            wid = _resolve_window_token(name)
            if wid:
                rc = run_cmd(["wmctrl", "-ir", wid, "-b", "add,maximized_vert,maximized_horz"], mode="write", confirm=False).get("rc", 1)
                if rc == 0:
                    print(f"Maximized window: {name}")
                    return
            rc = run_cmd(["wmctrl","-r", name, "-b", "add,maximized_vert,maximized_horz"], mode="write", confirm=False).get("rc", 1)
            if rc == 0:
                print(f"Maximized window: {name}")
            else:
                print("Maximize failed (window not found).")
            return
        except Exception:
            pass
    print("Maximize failed (wmctrl not available or window not found).")

def _wm_move_to_workspace(name: str, workspace: int) -> None:
    idx = max(0, workspace - 1)  # 0-indexed
    if _have("wmctrl"):
        try:
            wid = _resolve_window_token(name)
            if wid:
                rc = run_cmd(["wmctrl", "-ir", wid, "-t", str(idx)], mode="write", confirm=False).get("rc", 1)
                if rc == 0:
                    print(f"Moved '{name}' to workspace {workspace}")
                    return
            rc = run_cmd(["wmctrl","-r", name, "-t", str(idx)], mode="write", confirm=False).get("rc", 1)
            if rc == 0:
                print(f"Moved '{name}' to workspace {workspace}")
            else:
                print("Move failed (window not found).")
            return
        except Exception:
            pass
    print("Move failed (wmctrl not available or window not found).")

# ---------- session & commands ----------
def _list_projects(limit: int = 100) -> list[Path]:
    items: list[tuple[float, Path]] = []
    for root in (SAVED_DIR, RUNNING_DIR):
        try:
            for p in root.iterdir():
                if p.is_dir():
                    try:
                        mt = p.stat().st_mtime
                    except Exception:
                        mt = 0.0
                    items.append((mt, p))
        except Exception:
            pass
    items.sort(key=lambda x: x[0], reverse=True)
    return [p for _, p in items[:limit]]

def _print_history(lst: list[Path]) -> None:
    if not lst:
        print("No projects found.")
        return
    print("Recent projects:")
    for i, p in enumerate(lst, 1):
        print(f"  {i:2d}. {p}")

def _find_project_by_fuzzy(name: str) -> Path | None:
    """Fuzzy match a project by directory name under SAVED/ and RUNNING/."""
    q = (name or "").strip().lower()
    if not q:
        return None
    candidates = []
    for root in (SAVED_DIR, RUNNING_DIR):
        try:
            for p in root.iterdir():
                if p.is_dir():
                    candidates.append(p)
        except Exception:
            continue
    best: Path | None = None
    best_score = -1
    for p in candidates:
        nm = p.name.lower()
        score = 0
        if nm == q: score = 100
        elif nm.startswith(q): score = 85
        elif q in nm: score = 70
        # token overlap boost
        qparts = set(q.replace("-"," ").split())
        nparts = set(nm.replace("-"," ").split())
        over = len(qparts & nparts)
        if over:
            score = max(score, 75 + min(10, over*5))
        if score > best_score:
            best_score = score
            best = p
    return best

def print_commands_help() -> None:
    print(BANNER)
    print()
    print("Commands:")
    print("  Projects:")
    print("    /history             List recent projects")
    print("    /open N              Open AND run recent project N")
    print("    /run N               Run recent project N (./run.sh)")
    print("    /prune N             Delete RUNNING/ older than N days")
    print("  Files & Apps:")
    print("    /ls [PATH]          List files (default: $HOME)")
    print("    /openfile PATH       Open a file or folder")
    print("    /openpath NAME       Find a file in home and open it")
    print("    /cat PATH           Print a file to the terminal")
    print("    /write PATH \"TEXT\"  Write text to a file (overwrites)")
    print("    /append PATH \"TEXT\" Append text to a file")
    print("    /mkdir PATH         Create a folder (parents ok)")
    print("    /rm PATH            Delete file or folder (recursive for folders)")
    print("    /mv SRC DST         Move/rename file or folder")
    print("    /cp SRC DST         Copy file or folder")
    print("    /find ROOT NAME     Find files by substring match under ROOT")
    print("    /grep ROOT PATTERN  Search file contents under ROOT (regex)")
    print("    /smartopen QUERY    Smart open by name with 'under' chaining")
    print("    /choose N           Open Nth result from last smart search")
    print("    /apps [FILTER]      List installed GUI apps")
    print("    /openapp X|NAME     Open app by index or name")
    print("    /which NAME         Show path of an executable")
    print("    open NAME           Natural: honors your saved shortcuts")
    print("  Web & Shortcuts:")
    print("    /web QUERY|URL      Open browser with URL or search")
    print("    /webiso QUERY|URL   Open isolated browser")
    print("    /shortcuts          List URL shortcuts")
    print("    /shortcut set NAME URL   Define/update a shortcut")
    print("    /shortcut rm NAME        Remove a shortcut")
    print("    /openlast           Open the last dev server URL")
    print("  Windows & System:")
    print("    /winlist            List windows (wmctrl)")
    print("    /focus NAME|N       Focus window")
    print("    /max NAME|N         Maximize window  (aliases: /winmax, /maximize)")
    print("    /movews NAME N      Move window to workspace N")
    print("    /dnd on|off         Toggle Do Not Disturb")
    print("    /wifi on|off        Toggle Wi‑Fi radio")
    print("    /wifi list          List nearby Wi‑Fi networks")
    print("    /wifi connect SSID [PASSWORD]")
    print("    /vpn up NAME        VPN up")
    print("    /vpn down NAME      VPN down")
    print("    /ps                 Show a short process list")
    print("    /stop               Stop the last started dev server")
    print("  Tools:")
    print("    /setup              Detect tools and suggest installs")
    print("    /agent-setup        Enable coworker features + install deps")
    print("    /task [auto|manual] TASK_TEXT   Run a multi-step task via broker")
    print("    /capabilities       Dump current capability snapshot (json)")
    print("    /wizard             First-run checklist")
    print("    /sweep              System sweep and suggestions")
    print("    /backup             Create a backup snapshot now")
    print("    /install-nightly-backup [HH:MM]  Install daily backup")
    print("    /uninstall-nightly-backup        Remove daily backup entry")
    print("    /dashboard          Open the log dashboard (terminal UI)")
    print("    /starkygui [web|desktop|vs|install]  Launch StarkyGUI (web) | legacy desktop | 'vs' dev extension | 'install' deps")
    print("    /install pip PKGS   Install Python packages (approval-gated)")
    print("    /install sys PKGS   Install system packages via dnf/apt/pacman (approval-gated)")
    print("    /tools list         List capabilities and status")
    caps = ", ".join(sorted(CAPABILITIES.keys()))
    print(f"    /tools install NAME Install deps for capability ({caps})")
    print("    /tools enable NAME  Enable capability in config")
    print("    /tools disable NAME Disable capability in config")
    print("    /tools help NAME    Show details about a capability")
    print("    /set model ID       Set default model (persisted)")
    print("    /set temperature X  Set default temperature (persisted)")
    print("    /set system_model ID           Set fast controller model (persisted)")
    print("    /set system_temperature X      Set fast controller temperature (persisted)")
    print("    /set appgen_model ID           Set app generation model (persisted)")
    print("    /set appgen_temperature X      Set app generation temperature (persisted)")
    print("    /openai-key status|set KEY     Configure OpenAI API key")
    print("    /remote help|status|setup      Remote control setup (Discord/bridge)")
    print("    /openclaw help                 OpenClaw local planner integration commands")
    print("    /hummingbird [auto|manual]     Enter Hummingbird mode (Jarvis-style)")
    print("    /orch | /classic               Use classic command mode (disable Hummingbird default)")
    print("    /log [N]            Show last N command-runner logs")
    print("    /sysinfo [full]     Show system hardware info (basic or full)")
    print("    /help safety        Show safety/approval help")
    print("    /help starkygui     Show StarkyGUI usage help")
    print("    /plugins list [--about]  List plugins (built-in and third-party)")
    print("    /plugins enable NAME|disable NAME  Toggle a plugin")
    print("    /plugins install NAME   Install deps from plugin folder")
    print("    /plugins install-all    Install deps for all plugins")
    print("    /plugins disconnect NAME   Disable a plugin")
    print("    /plugins uninstall NAME    Disable and delete a plugin folder")
    print("    /about NAME         Show what a plugin does")
    # Allow plugins to append their own help lines
    try:
        PLUGINS.print_extra_help()
    except Exception:
        pass
    print("  Project editing:")
    print("    /edit N|NAME \"DESC\"  Update an existing project with described changes")
    print("    /deps [N|NAME]       Check likely native dependencies for a project")
    print("    /planfrom PATH \"DESC\"  Build a plan/app using a document as spec")
    print("    /editfrom PATH N|NAME \"DESC\"  Update a project using a document")
    print("  Connected services:")
    print("    /email setup ALIAS               Configure IMAP account")
    print("    /email inbox [ALIAS] [N]         Show last N messages (default 10)")
    print("    /calendar setup ALIAS            Configure CalDAV calendar")
    print("    /calendar today [ALIAS]          Show today's events")
    print("    /calendar week [ALIAS]           Show next 7 days")
    print("    /help               Show this help")
    print("    /quit               Exit")

def print_help_topic(topic: str) -> None:
    t = topic.strip().lower()
    if t == 'safety':
        print("Safety & approvals:")
        print("  - Risky OS actions are approval-gated and logged.")
        print("  - Approvals appear with: command, CWD, risk label.")
        print("  - Options: Allow once | Allow for session | Always allow.")
        print("  - Always-allow persists in runtime/starkygui_allowlist.json.")
        print("  - To use the StarkyGUI UI for approvals, run: /starkygui")
        return
    if t == 'starkygui':
        print("StarkyGUI (desktop + web) — mission control:")
        print("  /starkygui           Launch the web-based StarkyGUI (QtWebEngine)")
        print("  /starkygui web       Launch the web-based StarkyGUI (QtWebEngine)")
        print("  /starkygui desktop   Launch the legacy PySide6 desktop GUI")
        print("  /starkygui install   Install PySide6 + QtWebEngine + QtMultimedia via pip (approval-gated)")
        print("  /starkygui vs        Open the optional VS Code dev dashboard")
        print("  Features: Command box, live pipeline, logs, approval modal, export report")
        return
    if t in {'remote', 'discord'}:
        print("Remote control (Discord DM):")
        print("  /remote setup [--start-bot] [--ttl N]")
        print("  /remote status")
        print("  /remote bridge start|status|stop")
        print("  /remote pair [TTL]")
        print("  /remote bot status|start|stop")
        print("  /remote bot token status|set TOKEN|clear")
        print("  /remote allowlist list|rm USER_ID")
        print("  /remote kill on|off")
        return
    if t == 'openclaw':
        print("OpenClaw integration (planner-only model, local-first):")
        print("  /openclaw bridge status|start|stop")
        print("  /openclaw run PROMPT")
        print("  /openclaw watch RUN_ID [--interval SEC] [--timeout SEC]")
        print("  /openclaw events RUN_ID [SINCE]")
        print("  /openclaw approve APPROVAL_ID allow|deny")
        print("  /openclaw test")
        print("  /openclaw setup|install|status|doctor|source|scaffold|docs")
        print("  Note: execution remains inside Tool_Factory bridge + approvals.")
        return
    if t == 'tools':
        print("Tools & capabilities:")
        print("  /tools list                         Show capability status")
        caps = ", ".join(sorted(CAPABILITIES.keys()))
        print(f"  /tools install NAME                 Install deps (NAME one of: {caps})")
        print("  /tools enable NAME | /tools disable NAME")
        print("  Generic installs: /install pip PKGS | /install sys PKGS")
        return
    if t == 'hummingbird':
        print("Hummingbird (Jarvis-style controller):")
        print("  /hummingbird              Enter conversational mode")
        print("  /hummingbird auto         Auto-run tasks (default)")
        print("  /hummingbird manual       Ask before running actions")
        print("  /hb                       Shortcut to /hummingbird")
        return
    # Unknown topic fallback
    # Give plugins a chance to handle help topics
    try:
        if PLUGINS.print_help_topic(t):
            return
    except Exception:
        pass
    print("Unknown help topic. Try: /help, /help safety, /help starkygui, /help remote, /help openclaw")

def _run_launcher(p: Path) -> None:
    try:
        if os.name == "nt":
            bat = p / "run.bat"
            if bat.exists():
                print(f"▶ Running project via run.bat (cwd={p}) …")
                subprocess.Popen(["cmd", "/c", str(bat)], cwd=str(p))
                return
        elif sys.platform == "darwin":
            cmd = p / "run.command"
            if cmd.exists():
                print(f"▶ Running project via run.command (cwd={p}) …")
                subprocess.Popen(["open", str(cmd)], cwd=str(p))
                return
        # Fallback to run.sh on POSIX or if others missing
        sh = p / "run.sh"
        if sh.exists():
            print(f"▶ Running project via ./run.sh (cwd={p}) …")
            # Prefer bash if available; otherwise try sh
            shell = shutil.which("bash") or shutil.which("sh") or "bash"
            subprocess.Popen([shell, str(sh)], cwd=str(p))
            return
        print("Run launcher not found (run.bat/run.command/run.sh).")
    except Exception as e:
        print(f"Run failed: {e}")

def _search_file_in_home(name: str) -> Path | None:
    name = name.strip()
    home = Path.home()
    try:
        for root, dirs, files in os.walk(home):
            if name in files:
                return Path(root) / name
    except Exception:
        return None
    return None

# ---------- File system helpers ----------
def _fs_path(p: str) -> Path:
    return Path(os.path.expanduser(p)).resolve()

def _fs_list(path: str) -> None:
    p = _fs_path(path)
    try:
        entries = list(p.iterdir())
        print(f"Listing: {p}")
        for e in sorted(entries, key=lambda x: x.name.lower())[:500]:
            kind = "[D]" if e.is_dir() else "[F]"
            print(kind, e.name)
    except Exception as e:
        print(f"ls: {e}")

def _fs_read(path: str, max_lines: int = 200) -> None:
    p = _fs_path(path)
    try:
        if p.is_dir():
            _fs_list(path); return
        with p.open("r", encoding="utf-8", errors="ignore") as f:
            for i, line in enumerate(f, 1):
                print(line.rstrip("\n"))
                if i >= max_lines:
                    print("… (truncated)")
                    break
    except Exception as e:
        print(f"read: {e}")

def _fs_write(path: str, content: str, append: bool = False) -> None:
    p = _fs_path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append else "w"
        with p.open(mode, encoding="utf-8") as f:
            f.write(content)
        print(("Appended" if append else "Wrote"), f"{len(content)} chars to {p}")
    except Exception as e:
        print(f"write: {e}")

def _fs_mkdir(path: str) -> None:
    p = _fs_path(path)
    try:
        p.mkdir(parents=True, exist_ok=True)
        print(f"Created folder: {p}")
    except Exception as e:
        print(f"mkdir: {e}")

def _fs_delete(path: str) -> None:
    p = _fs_path(path)
    try:
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=False)
        else:
            p.unlink()
        print(f"Deleted: {p}")
    except Exception as e:
        print(f"delete: {e}")

def _fs_move(src: str, dst: str) -> None:
    ps, pd = _fs_path(src), _fs_path(dst)
    try:
        pd.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(ps), str(pd))
        print(f"Moved: {ps} -> {pd}")
    except Exception as e:
        print(f"move: {e}")

def _fs_copy(src: str, dst: str) -> None:
    ps, pd = _fs_path(src), _fs_path(dst)
    try:
        if ps.is_dir():
            if pd.exists():
                pd = pd / ps.name
            shutil.copytree(ps, pd, dirs_exist_ok=True)
        else:
            pd.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ps, pd)
        print(f"Copied: {ps} -> {pd}")
    except Exception as e:
        print(f"copy: {e}")

def _fs_edit_open(path: str) -> None:
    p = _fs_path(path)
    editor = os.environ.get("EDITOR")
    try:
        if editor:
            spawn_cmd([editor, str(p)])
        else:
            _open_path(p)
        print(f"Opened for edit: {p}")
    except Exception as e:
        print(f"edit: {e}")

def _norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())

def _score_match(name: str, pat: str) -> int:
    n = _norm_name(name)
    p = _norm_name(pat)
    if not p:
        return 0
    if n == p:
        return 100
    if n.startswith(p):
        return 90
    if p in n:
        return 75
    return 0

def _smart_path_candidates() -> list[Path]:
    roots = [Path.home(), Path("/home"), Path("/mnt"), Path("/media"), Path("/")]
    seen = []
    for r in roots:
        try:
            if r.exists():
                seen.append(r)
        except Exception:
            pass
    return seen

def _smart_find_segment_under(segment: str, base: Path, want_dir: bool | None = None, max_hits: int = 200, max_depth: int = 6) -> list[Path]:
    hits: list[tuple[int, Path]] = []
    pnorm = _norm_name(segment)
    if not pnorm:
        return []
    try:
        for root, dirs, files in os.walk(base):
            depth = Path(root).relative_to(base).parts
            if len(depth) > max_depth:
                del dirs[:]
                continue
            # skip heavy virtual trees
            if root.startswith(('/proc','/sys','/dev')):
                del dirs[:]
                continue
            entries = [(d, True) for d in dirs] + ([] if want_dir is True else [(f, False) for f in files])
            for name, is_dir in entries:
                sc = _score_match(name, pnorm)
                if sc <= 0:
                    continue
                full = Path(root)/name
                if want_dir is True and not full.is_dir():
                    continue
                hits.append((sc, full))
                if len(hits) >= max_hits:
                    return [p for _, p in sorted(hits, key=lambda x: (-x[0], str(x[1])))]
    except Exception:
        pass
    return [p for _, p in sorted(hits, key=lambda x: (-x[0], str(x[1])))]

def _fs_smart_locate(query: str) -> list[Path]:
    # Parse segments like "saved folder under ai_orchestrator under jonog"
    q = query.strip()
    # Extract path-like quickly
    if "/" in q or q.startswith("~"):
        p = _fs_path(q)
        return [p] if p.exists() else []
    parts = [p.strip() for p in re.split(r"\s+under\s+", q, flags=re.I) if p.strip()]
    want_dir = None
    # detect 'folder' or 'file' in first part
    if parts:
        if re.search(r"\bfolder|directory\b", parts[0], flags=re.I):
            want_dir = True
            parts[0] = re.sub(r"\b(folder|directory)\b", "", parts[0], flags=re.I).strip()
        elif re.search(r"\bfile\b", parts[0], flags=re.I):
            want_dir = False
            parts[0] = re.sub(r"\bfile\b", "", parts[0], flags=re.I).strip()
    # Rightmost part is the deepest container, search from broad roots
    bases = _smart_path_candidates()
    if len(parts) == 1:
        # Single name: search broadly
        hits: list[Path] = []
        for b in bases:
            hits.extend(_smart_find_segment_under(parts[0], b, want_dir))
            if len(hits) >= 200:
                break
        # Deduplicate
        seen = set(); uniq: list[Path] = []
        for p in hits:
            if str(p) in seen: continue
            seen.add(str(p)); uniq.append(p)
        return uniq
    # Multi-level: resolve from outermost base inward
    # Start by finding candidates for the last "under" segment in global roots
    last = parts[-1]
    level_hits: list[Path] = []
    for b in bases:
        level_hits.extend(_smart_find_segment_under(last, b, want_dir=None, max_hits=50))
        if len(level_hits) >= 200:
            break
    # Walk upward parts[-2], parts[-3], ... refining under these hits
    cur = level_hits
    for seg in reversed(parts[:-1]):
        nxt: list[Path] = []
        for h in cur:
            if h.is_dir():
                nxt.extend(_smart_find_segment_under(seg, h, want_dir))
            else:
                parent = h.parent
                if parent.exists():
                    nxt.extend(_smart_find_segment_under(seg, parent, want_dir))
        if not nxt:
            break
        # Deduplicate and limit
        seen = set(); tmp: list[Path] = []
        for p in nxt:
            if str(p) in seen: continue
            seen.add(str(p)); tmp.append(p)
            if len(tmp) >= 200: break
        cur = tmp
    return cur or level_hits

def _smart_open(query: str) -> bool:
    global LAST_FS_RESULTS
    hits = _fs_smart_locate(query)
    if not hits:
        print("No matching files or folders.")
        return False
    # If exactly one, open it
    if len(hits) == 1:
        p = hits[0]
        if p.is_dir():
            _open_path(p)
        else:
            _open_path(p)
        print(f"Opened: {p}")
        return True
    # Multiple: present a list and store
    LAST_FS_RESULTS = hits[:50]
    print("Matches:")
    for i, p in enumerate(LAST_FS_RESULTS, 1):
        print(f"  {i:2d}. {p}")
    print("Use /choose N to open one of the matches.")
    return True

def _fs_find(root: str, name_pattern: str, max_results: int = 200) -> None:
    base = _fs_path(root)
    pat = name_pattern.lower()
    found = 0
    try:
        for dirpath, dirnames, filenames in os.walk(base):
            # Skip virtual/proc heavy dirs
            if dirpath.startswith(("/proc", "/sys", "/dev")):
                continue
            for fn in filenames:
                if pat in fn.lower():
                    print(os.path.join(dirpath, fn))
                    found += 1
                    if found >= max_results:
                        print("… (truncated)")
                        return
    except Exception as e:
        print(f"find: {e}")
    if found == 0:
        print("No matches.")

def _fs_grep(root: str, text_pattern: str, max_results: int = 200) -> None:
    base = _fs_path(root)
    count = 0
    try:
        # Use ripgrep if present for speed
        rg = shutil.which("rg")
        if rg:
            res = run_cmd([rg, "-n", "-S", "--max-count", "1", text_pattern, str(base)], mode="read")
            out = (res.get("stdout") or "").splitlines()
            for ln in out[:max_results]:
                print(ln)
            if len(out) > max_results:
                print("… (truncated)")
            return
        # Pure-Python fallback: recursive search for text_pattern
        printed = 0
        for p in base.rglob("*"):
            try:
                if ".git" in p.parts:
                    continue
                if not p.is_file():
                    continue
                with p.open("r", encoding="utf-8", errors="ignore") as fh:
                    for i, line in enumerate(fh, 1):
                        if text_pattern in line:
                            rel = p if p.is_absolute() else p
                            # Match grep output style: path:line:content
                            print(f"{rel}:{i}:{line.rstrip()}")
                            printed += 1
                            break  # only first match per file to mirror --max-count 1
                if printed >= max_results:
                    print("… (truncated)")
                    return
            except Exception:
                continue
        if printed == 0:
            print("")
    except Exception as e:
        print(f"grep: {e}")

# ---------- Document -> prompt helpers ----------
def _read_text_for_prompt(path: str, max_bytes: int = 100*1024) -> str:
    p = _fs_path(path)
    try:
        data = p.read_bytes()
        if len(data) <= max_bytes:
            return data.decode("utf-8", errors="ignore")
        # Take head portion to limit token usage
        head = data[:max_bytes]
        return head.decode("utf-8", errors="ignore") + "\n… [truncated]"
    except Exception as e:
        return f"[Error reading {p}: {e}]"
 
def _compose_plan_prompt_from_file(path: str, desc: str | None) -> str:
    content = _read_text_for_prompt(path)
    p = _fs_path(path)
    tail = (desc or "").strip()
    return (
        f"Create a detailed, step-by-step plan and project structure tailored to this system, based on the document '{p}':\n\n"
        f"----- BEGIN DOCUMENT -----\n{content}\n----- END DOCUMENT -----\n\n"
        f"Requirements: {tail if tail else 'Follow best practices and include clear run instructions.'}"
    )

def _compose_update_prompt_from_file(project: Path, path: str, desc: str | None) -> str:
    content = _read_text_for_prompt(path)
    p = _fs_path(path)
    tail = (desc or "").strip()
    return (
        f"Update the existing project at {project} named '{project.name}'.\n"
        f"Use the following document as the authoritative specification: '{p}'.\n\n"
        f"----- BEGIN DOCUMENT -----\n{content}\n----- END DOCUMENT -----\n\n"
        f"Please implement: {tail if tail else 'Incorporate the document requirements without breaking existing functionality.'}"
        "\nKeep existing functionality intact."
    )

def _handle_command(line: str, cache: list[Path]) -> tuple[bool, list[Path]]:
    # Shorthand patterns (accept with or without slash and without spaces)
    s = line.strip()
    m = re.match(r"^/?openapp\s*(\d+)$", s, flags=re.I)
    if m:
        _openapp_by_index_or_name(m.group(1)); return True, cache
    m = re.match(r"^/?open\s*(\d+)$", s, flags=re.I)
    if m:
        try:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(cache):
                _open_path(cache[idx]); _run_launcher(cache[idx])
            else:
                print("Invalid index")
        except Exception:
            print("Usage: /open N")
        return True, cache
    m = re.match(r"^/?run\s*(\d+)$", s, flags=re.I)
    if m:
        try:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(cache):
                _run_launcher(cache[idx])
            else:
                print("Invalid index")
        except Exception:
            print("Usage: /run N")
        return True, cache
    m = re.match(r"^/?max\s*(\d+)$", s, flags=re.I)
    if m:
        _wm_maximize(m.group(1)); return True, cache
    m = re.match(r"^/?focus\s*(\d+)$", s, flags=re.I)
    if m:
        _wm_focus(m.group(1)); return True, cache
    if line.startswith("/help"):
        parts = line.split(None, 1)
        if len(parts) > 1:
            print_help_topic(parts[1]); return True, cache
        print_commands_help(); return True, cache
    if line.startswith("/about"):
        parts = line.split(None, 1)
        if len(parts) < 2:
            print("Usage: /about PLUGIN_NAME"); return True, cache
        name = parts[1].strip()
        if name in {"all", "*"}:
            _handle_command("/plugins list --about", cache)
            return True, cache
        about = PLUGINS.get_about(name)
        if not about:
            print("Unknown plugin. Use /plugins list."); return True, cache
        status = "enabled" if PLUGINS.is_enabled(name) else "disabled"
        print(f"{name} ({status}): {about}")
        return True, cache
    if is_remote_origin() and line.startswith("/installai") and not _remote_policy_flag("remote_allow_install", False):
        _remote_block("Blocked: /installai is local-only for remote-origin runs (security.remote_allow_install=off).")
        return True, cache
    # Plugin command dispatch (before core commands)
    try:
        handled, cache = PLUGINS.handle_command(line, cache)
        if handled:
            return True, cache
    except Exception:
        pass
    if line == "/history":
        cache = _list_projects(); _print_history(cache); return True, cache
    if line.startswith("/edit"):
        try:
            parts = line.split(None, 2)
            if len(parts) < 2:
                print("Usage: /edit N|NAME \"what to change\""); return True, cache
            target_tok = parts[1]
            desc = parts[2] if len(parts) >= 3 else ""
            # If index, resolve from cache or refresh
            target_path: Path | None = None
            if target_tok.isdigit():
                idx = int(target_tok) - 1
                if not cache:
                    cache = _list_projects()
                if 0 <= idx < len(cache):
                    target_path = cache[idx]
                else:
                    print("Invalid index (use /history)."); return True, cache
            else:
                target_path = _find_project_by_fuzzy(target_tok)
                if not target_path:
                    print("Project not found (use /history)."); return True, cache
            if not desc:
                try:
                    desc = input("Describe the changes to apply: ").strip()
                except EOFError:
                    desc = ""
            if not desc:
                print("No changes provided; cancelled."); return True, cache
            print(f"Updating project: {target_path.name}")
            prompt = f"Update the existing project at {target_path} named '{target_path.name}'. {desc}. Keep existing functionality."
            _app_gen_update(target_path, prompt)
        except Exception as e:
            print(f"/edit failed: {e}")
        return True, cache
    if line == "/setup":
        _do_setup(); return True, cache
    if line == "/agent-setup":
        _agent_setup(); return True, cache
    if line.startswith("/agent"):
        parts = line.split(None, 1)
        if len(parts) > 1 and parts[1].strip() == "setup":
            _agent_setup(); return True, cache
    if line == "/wizard":
        _do_wizard(); return True, cache
    if line == "/sweep":
        _do_sweep(); return True, cache
    if line.startswith("/hummingbird") or line.startswith("/hb"):
        parts = line.split(None, 1)
        if len(parts) > 1 and parts[1].strip() in {"auto", "manual"}:
            mode = parts[1].strip()
            cfg = get_config_manager().config.to_dict() or {}
            beh = cfg.get("behavior") or {}
            beh["hummingbird_auto_run"] = (mode == "auto")
            cfg["behavior"] = beh
            get_config_manager().update_config(cfg)
            print(f"Hummingbird auto-run: {mode}")
            return True, cache
        _hummingbird_session()
        return True, cache
    if line.startswith("/orch") or line.startswith("/classic"):
        cfg = get_config_manager().config.to_dict() or {}
        beh = cfg.get("behavior") or {}
        beh["hummingbird_default"] = False
        cfg["behavior"] = beh
        get_config_manager().update_config(cfg)
        print("Classic mode enabled. Use /hummingbird to switch back.")
        return True, cache
    if line.startswith("/sysinfo") or line.startswith("/hardware"):
        parts = line.split()
        lvl = parts[1] if len(parts) > 1 else "basic"
        _sysinfo(lvl)
        return True, cache
    if line.startswith("/deps"):
        try:
            parts = line.split(None, 1)
            target_path: Path | None = None
            if len(parts) == 1:
                lst = _list_projects()
                if lst:
                    target_path = lst[0]
            else:
                token = parts[1].strip()
                if token.isdigit():
                    idx = int(token) - 1
                    if not cache:
                        cache = _list_projects()
                    if 0 <= idx < len(cache):
                        target_path = cache[idx]
                else:
                    target_path = _find_project_by_fuzzy(token)
            if not target_path:
                print("Usage: /deps [N|NAME]  (use /history for indices)")
                return True, cache
            # Lazy import to avoid top-level dependency
            try:
                from runtime.plan_runner import check_project_dependencies as _chk
            except Exception:
                _chk = None
            if _chk is None:
                print("Dependency checker not available."); return True, cache
            rep = _chk(target_path)
            print(f"Dependency check for {target_path}:")
            issues = rep.get("issues") or []
            if not issues:
                msg = rep.get("message") or "No native dependency issues detected."
                print(msg)
            else:
                for item in issues:
                    print(f"- {item.get('package')}")
                    for chk in item.get("checks", []) or []:
                        print(f"    {chk}")
                    sug = item.get("suggest") or {}
                    if sug:
                        if sug.get("fedora"): print("    Fedora:", sug.get("fedora"))
                        if sug.get("ubuntu"): print("    Ubuntu:", sug.get("ubuntu"))
        except Exception as e:
            print(f"/deps failed: {e}")
        return True, cache
    if line == "/backup":
        try:
            snap = create_backup(retain=14, only_if_changed=True)
            if snap is None:
                print("No changes since last backup; skipped.")
            else:
                print(f"Backup created: {snap}")
        except Exception as e:
            print(f"Backup failed: {e}")
        return True, cache
    if line.startswith("/install-nightly-backup"):
        try:
            parts = line.split()
            when = parts[1] if len(parts) > 1 else "02:30"
            hh, mm = when.split(":", 1)
            hh_i = max(0, min(23, int(hh)))
            mm_i = max(0, min(59, int(mm)))
            cron_line = f"{mm_i} {hh_i} * * * {sys.executable} {BASE_DIR / 'scripts' / 'backup_now.py'} >/dev/null 2>&1"
            try:
                existing = subprocess.check_output(["crontab", "-l"], text=True)
            except Exception:
                existing = ""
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
        return True, cache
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
        return True, cache
    if line.startswith("/open "):
        try:
            idx = int(line.split()[1]) - 1
            if 0 <= idx < len(cache):
                _open_path(cache[idx]); _run_launcher(cache[idx])
            else:
                print("Invalid index")
        except Exception:
            print("Usage: /open N")
        return True, cache
    if line.startswith("/run "):
        try:
            idx = int(line.split()[1]) - 1
            if 0 <= idx < len(cache):
                _run_launcher(cache[idx])
            else:
                print("Invalid index")
        except Exception:
            print("Usage: /run N")
        return True, cache
    if line.startswith("/ls"):
        parts = line.split(None, 1)
        target = parts[1] if len(parts) > 1 else str(Path.home())
        _fs_list(target)
        return True, cache
    if line.startswith("/openfile "):
        target = line.split(None,1)[1]
        _open_path(Path(os.path.expanduser(target))); return True, cache
    if line.startswith("/planfrom ") or line.startswith("/buildfrom "):
        try:
            parts = line.split(None, 2)
            if len(parts) < 2:
                print("Usage: /planfrom PATH \"DESC\""); return True, cache
            path = parts[1]
            desc = parts[2] if len(parts) >=3 else ""
            # Compose prompt from file
            prompt = _compose_plan_prompt_from_file(path, desc)
            if not _app_gen_ready():
                return True, cache
            policy = prompt_save_policy(default="A")
            if policy is None:
                print("Cancelled."); return True, cache
            _app_gen_generate(prompt, policy)
        except Exception as e:
            print(f"/planfrom failed: {e}")
        return True, cache
    if line.startswith("/editfrom "):
        # /editfrom PATH N|NAME "DESC"
        try:
            parts = line.split(None, 3)
            if len(parts) < 3:
                print("Usage: /editfrom PATH N|NAME \"DESC\""); return True, cache
            path = parts[1]; target_tok = parts[2]
            desc = parts[3] if len(parts) >= 4 else ""
            target_path: Path | None = None
            if target_tok.isdigit():
                idx = int(target_tok) - 1
                if not cache:
                    cache = _list_projects()
                if 0 <= idx < len(cache):
                    target_path = cache[idx]
            else:
                target_path = _find_project_by_fuzzy(target_tok)
            if not target_path:
                print("Project not found (use /history)."); return True, cache
            prompt = _compose_update_prompt_from_file(target_path, path, desc)
            _app_gen_update(target_path, prompt)
        except Exception as e:
            print(f"/editfrom failed: {e}")
        return True, cache
    if line.startswith("/cat "):
        target = line.split(None,1)[1]
        _fs_read(target); return True, cache
    if line.startswith("/write "):
        try:
            _, rest = line.split(None,1)
            path, text = rest.split(" ",1)
            text = text.strip()
            if text.startswith("\"") and text.endswith("\"") and len(text)>=2:
                text = text[1:-1]
            _fs_write(path, text, append=False)
        except Exception:
            print("Usage: /write PATH \"TEXT\"")
        return True, cache
    if line.startswith("/append "):
        try:
            _, rest = line.split(None,1)
            path, text = rest.split(" ",1)
            text = text.strip()
            if text.startswith("\"") and text.endswith("\"") and len(text)>=2:
                text = text[1:-1]
            _fs_write(path, text, append=True)
        except Exception:
            print("Usage: /append PATH \"TEXT\"")
        return True, cache
    if line.startswith("/mkdir "):
        target = line.split(None,1)[1]
        _fs_mkdir(target); return True, cache
    if line.startswith("/rm "):
        target = line.split(None,1)[1]
        _fs_delete(target); return True, cache
    if line.startswith("/mv "):
        try:
            _, a, b = line.split(None,2)
            _fs_move(a, b)
        except Exception:
            print("Usage: /mv SRC DST")
        return True, cache
    if line.startswith("/cp "):
        try:
            _, a, b = line.split(None,2)
            _fs_copy(a, b)
        except Exception:
            print("Usage: /cp SRC DST")
        return True, cache
    if line.startswith("/find "):
        try:
            _, root, name = line.split(None, 2)
            _fs_find(root, name)
        except Exception:
            print("Usage: /find ROOT NAME")
        return True, cache
    if line.startswith("/grep "):
        try:
            _, root, pattern = line.split(None, 2)
            _fs_grep(root, pattern)
        except Exception:
            print("Usage: /grep ROOT PATTERN")
        return True, cache
    if line.startswith("/smartopen "):
        q = line.split(None,1)[1]
        _smart_open(q); return True, cache
    if line.startswith("/choose "):
        try:
            n = int(line.split()[1])
            idx = n - 1
            if 0 <= idx < len(LAST_FS_RESULTS):
                _open_path(LAST_FS_RESULTS[idx])
            else:
                print("Invalid index")
        except Exception:
            print("Usage: /choose N")
        return True, cache
    if line.startswith("/openpath "):
        nm = line.split(None,1)[1]
        p = _search_file_in_home(nm)
        if p: _open_path(p)
        else: print(f"File '{nm}' not found in home.")
        return True, cache
    if line == "/dnd on":
        _dnd_set(True); return True, cache
    if line == "/dnd off":
        _dnd_set(False); return True, cache
    if line == "/wifi on":
        _wifi_radio(True); return True, cache
    if line == "/wifi off":
        _wifi_radio(False); return True, cache
    if line == "/wifi list":
        _wifi_list(); return True, cache
    if line.startswith("/wifi connect "):
        parts = line.split()
        ssid = parts[2] if len(parts) >= 3 else ""
        pwd = parts[3] if len(parts) >= 4 else None
        if ssid:
            _wifi_connect(ssid, pwd)
        else:
            print("Usage: /wifi connect SSID [PASSWORD]")
        return True, cache
    if line.startswith("/vpn up "):
        _vpn_up(line.split(None,2)[2]); return True, cache
    if line.startswith("/vpn down "):
        _vpn_down(line.split(None,2)[2]); return True, cache
    if line == "/winlist":
        _wm_list_windows(); return True, cache
    if line.startswith("/focus "):
        _wm_focus(line.split(None,1)[1]); return True, cache
    if line.startswith("/max "):
        _wm_maximize(line.split(None,1)[1]); return True, cache
    if line.lower().startswith("/winmax ") or line.lower().startswith("/maximize "):
        _wm_maximize(line.split(None,1)[1]); return True, cache
    if line.startswith("/movews "):
        try:
            _, name, n = line.split(None,2)
            _wm_move_to_workspace(name, int(n))
        except Exception:
            print("Usage: /movews NAME N")
        return True, cache
    if line.startswith("/apps"):
        flt = None
        parts = line.split(None, 1)
        if len(parts) > 1:
            flt = parts[1]
        _list_desktop_apps(flt); return True, cache
    if line.startswith("/openapp "):
        tok = line.split(None,1)[1].strip()
        _openapp_by_index_or_name(tok); return True, cache
    if line.startswith("/which "):
        nm = line.split(None,1)[1].strip()
        path = shutil.which(nm) or ""
        print(path or "Not found"); return True, cache
    if line == "/ps":
        try:
            res = run_cmd(["ps","-e","-o","pid,comm,etime","--sort=-etime"], mode="read")
            print("\n".join(res.get("stdout", "").splitlines()[:25]))
        except Exception as e:
            print(f"ps failed: {e}")
        return True, cache
    if line == "/stop":
        pid = int(LAST_SERVER.get("pid") or 0)
        if not pid:
            print("No running server recorded."); return True, cache
        try:
            if os.name == "nt":
                subprocess.call(["taskkill","/PID", str(pid), "/F"])  
            else:
                os.kill(pid, 15)
            print(f"Stopped server pid {pid}.")
        except Exception as e:
            print(f"Failed to stop server pid {pid}: {e}")
        finally:
            LAST_SERVER["pid"] = 0
        return True, cache
    if line == "/openlast":
        url = (LAST_SERVER.get("url") or "").strip()
        if url:
            _open_url(url)
        else:
            print("No last server URL saved.")
        return True, cache
    if line.startswith("/webiso"):
        parts = line.split(None, 1)
        if len(parts) > 1:
            _launch_browser(parts[1], isolated=True)
        else:
            print("Usage: /webiso QUERY|URL")
        return True, cache
    if line.startswith("/web"):
        parts = line.split(None, 1)
        if len(parts) > 1:
            _launch_browser(parts[1], isolated=False)
        else:
            print("Usage: /web QUERY|URL")
        return True, cache
    if line.startswith("/install "):
        if is_remote_origin() and not _remote_policy_flag("remote_allow_install", False):
            _remote_block("Blocked: installs are local-only for remote-origin runs (security.remote_allow_install=off).")
            return True, cache
        try:
            _, kind, *rest = line.split()
            if not rest:
                print("Usage: /install pip|sys PKGS..."); return True, cache
            if kind == "pip":
                _pip_install(rest)
            elif kind == "sys":
                _sys_install(rest)
            else:
                print("Usage: /install pip|sys PKGS...")
        except Exception as e:
            print(f"/install error: {e}")
        return True, cache
    if line.startswith("/tools"):
        parts = line.split()
        sub = parts[1] if len(parts) > 1 else "list"
        if is_remote_origin():
            if sub == "install" and not _remote_policy_flag("remote_allow_install", False):
                _remote_block("Blocked: /tools install is local-only for remote-origin runs (security.remote_allow_install=off).")
                return True, cache
            if sub in {"enable", "disable"} and not _remote_policy_flag("remote_allow_plugin_admin", False):
                _remote_block("Blocked: /tools enable/disable is local-only for remote-origin runs (security.remote_allow_plugin_admin=off).")
                return True, cache
        if sub == "list":
            rows = _cap_list()
            print("Capabilities:")
            for n, st in rows:
                print(f"  {n:10} {st}")
            return True, cache
        if sub == "help" and len(parts) > 2:
            name = _normalize_capability_name(parts[2])
            spec = CAPABILITIES.get(name)
            if not spec:
                print("Unknown capability. Use /tools list"); return True, cache
            ready, missing = _cap_status(name)
            mgr = _pkg_manager() or "<dnf|apt|pacman>"
            print(f"Capability: {name}")
            print(f"  Ready: {'yes' if ready else 'no'}")
            print(f"  Pip:   {', '.join(spec.get('pip') or []) or '—'}")
            sys_pkgs = (spec.get('sys') or {}).get(mgr, []) if isinstance(spec.get('sys'), dict) else []
            print(f"  Sys({mgr}): {', '.join(sys_pkgs) or '—'}")
            bins = ', '.join(spec.get('binaries') or []) or '—'
            print(f"  Bins:  {bins}")
            if missing:
                print("  Missing:", ", ".join(missing))
                print(f"  Install: /tools install {name}")
            return True, cache
        if sub == "enable" and len(parts) > 2:
            _cap_enable(_normalize_capability_name(parts[2]), True); return True, cache
        if sub == "disable" and len(parts) > 2:
            _cap_enable(_normalize_capability_name(parts[2]), False); return True, cache
        if sub == "install" and len(parts) > 2:
            _cap_install(_normalize_capability_name(parts[2])); return True, cache
        print("Usage: /tools list | /tools help NAME | /tools install NAME | /tools enable NAME | /tools disable NAME")
        return True, cache
    if line.startswith("/memory"):
        parts = line.split(None, 2)
        sub = parts[1].strip().lower() if len(parts) > 1 else "help"
        arg = parts[2].strip() if len(parts) > 2 else ""
        try:
            from runtime.memory_store import append_memory, query_memory, tail_memory
        except Exception as e:
            print(f"Memory store unavailable: {e}")
            return True, cache
        if sub in {"help", "h", "?"}:
            print("Memory (dev):")
            print("  /memory add TEXT")
            print("  /memory search QUERY")
            print("  /memory last [N]")
            return True, cache
        if sub == "add":
            if not arg:
                print("Usage: /memory add TEXT")
                return True, cache
            append_memory("note", arg)
            print("Saved.")
            return True, cache
        if sub == "search":
            if not arg:
                print("Usage: /memory search QUERY")
                return True, cache
            hits = query_memory(arg, limit=20)
            if not hits:
                print("No matches.")
                return True, cache
            print(f"Matches ({len(hits)}):")
            for it in hits:
                ts = it.get("ts") or ""
                kind = it.get("kind") or "note"
                text = (it.get("text") or "").strip()
                print(f"- {ts} [{kind}] {text}")
            return True, cache
        if sub == "last":
            n = 10
            if arg and arg.isdigit():
                n = max(1, min(50, int(arg)))
            items = tail_memory(n)
            if not items:
                print("No memory yet.")
                return True, cache
            for it in items:
                ts = it.get("ts") or ""
                kind = it.get("kind") or "note"
                text = (it.get("text") or "").strip()
                print(f"- {ts} [{kind}] {text}")
            return True, cache
        print("Usage: /memory add|search|last")
        return True, cache
    if line.startswith("/projects") or line.startswith("/project "):
        parts = line.split(None, 2)
        sub = parts[1].strip().lower() if len(parts) > 1 else "help"
        arg = parts[2].strip() if len(parts) > 2 else ""
        try:
            from runtime.projects_store import (
                create_project,
                get_active_project_id,
                list_projects,
                load_project,
                resolve_project_id,
                set_active_project_id,
            )
        except Exception as e:
            print(f"Projects store unavailable: {e}")
            return True, cache

        # Projects are durable state; treat creation/modification as local-only unless explicitly allowed.
        remote_admin_ok = _remote_policy_flag("remote_allow_plugin_admin", False)
        if is_remote_origin() and sub not in {"help", "h", "?", "list", "status", "show"} and not remote_admin_ok:
            _remote_block("Blocked: /projects modifications are local-only for remote-origin runs (security.remote_allow_plugin_admin=off).")
            return True, cache

        if sub in {"help", "h", "?"}:
            print("Projects:")
            print("  /projects list")
            print("  /projects status")
            print("  /projects create NAME")
            print("  /projects open ID|NAME")
            return True, cache

        if sub == "list":
            items = list_projects(limit=200)
            if not items:
                print("No projects yet. Create one with: /projects create NAME")
                return True, cache
            active = get_active_project_id()
            print("Projects:")
            for it in items:
                mark = "*" if it.project_id == active else " "
                desc = f" — {it.description}" if it.description else ""
                print(f" {mark} {it.project_id} — {it.name}{desc}")
            return True, cache

        if sub in {"status", "show"}:
            active = get_active_project_id()
            if not active:
                print("Active project: (none)")
                return True, cache
            obj = load_project(active)
            name = str(obj.get("name") or active)
            desc = str(obj.get("description") or "")
            print(f"Active project: {active} — {name}")
            if desc:
                print(f"  {desc}")
            return True, cache

        if sub == "create":
            name = arg.strip() if arg else ""
            if not name:
                try:
                    name = input("Project name: ").strip()
                except EOFError:
                    name = ""
            if not name:
                print("Usage: /projects create NAME")
                return True, cache
            desc = ""
            if sys.stdin.isatty():
                try:
                    desc = input("Description (optional): ").strip()
                except EOFError:
                    desc = ""
            obj = create_project(name, desc, set_active=True)
            pid = str(obj.get("project_id") or "")
            print(f"Created project: {pid} — {obj.get('name')}")
            return True, cache

        if sub == "open":
            token = arg.strip()
            if not token:
                print("Usage: /projects open ID|NAME")
                return True, cache
            pid = resolve_project_id(token)
            if not pid:
                print("Project not found.")
                return True, cache
            set_active_project_id(pid)
            obj = load_project(pid)
            print(f"Active project set: {pid} — {obj.get('name') or pid}")
            return True, cache

        print("Usage: /projects list|status|create|open")
        return True, cache
    if line.startswith("/capabilities"):
        try:
            from runtime.task_broker import CapabilityRegistry
            reg = CapabilityRegistry(PLUGINS)
            snap = reg.snapshot(_core_commands_schema())
            print(json.dumps(snap, ensure_ascii=True, indent=2))
        except Exception as e:
            print(f"Capabilities error: {e}")
        return True, cache
    if line.startswith("/task"):
        try:
            parts = line.split(None, 2)
            mode = None
            text = ""
            if len(parts) == 1:
                text = ""
            elif len(parts) == 2:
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
                cfg = get_config_manager().config.to_dict() or {}
                beh = cfg.get("behavior") or {}
                beh["task_auto_run"] = (mode == "auto")
                cfg["behavior"] = beh
                get_config_manager().update_config(cfg)
                print(f"Task mode set to: {mode}")
                return True, cache
            if not text:
                print("Usage: /task [auto|manual] TASK_TEXT")
                return True, cache
            from runtime.task_broker import TaskBroker
            def _exec(cmd: str) -> bool:
                handled, _ = _handle_command(cmd, cache or [])
                return handled
            auto_run = None
            if mode == "auto":
                auto_run = True
            elif mode == "manual":
                auto_run = False
            broker = TaskBroker(PLUGINS, _exec, _core_commands_schema())
            broker.run_task(text, auto_run=auto_run)
        except Exception as e:
            print(f"/task failed: {e}")
        return True, cache
    if line.startswith("/plugins"):
        parts = line.split()
        sub = parts[1] if len(parts) > 1 else "list"
        if is_remote_origin() and not _remote_policy_flag("remote_allow_plugin_admin", False):
            if sub not in {"list", "docs", "scan"}:
                _remote_block("Blocked: plugin admin commands are local-only for remote-origin runs (security.remote_allow_plugin_admin=off).")
                return True, cache
        if sub == "list":
            items = PLUGINS.list_plugins()
            print("Plugins:")
            for it in items:
                flag = "on" if it.get("enabled") else "off"
                src = it.get("source", "built-in")
                name = it.get("name")
                if "--about" in parts:
                    about = PLUGINS.get_about(name)
                    msg = f" - {about}" if about else ""
                    print(f"  {name:15} {flag:3}  ({src}){msg}")
                else:
                    print(f"  {name:15} {flag:3}  ({src})")
            print("Third-party plugins can be installed via pip and expose entry points under 'ai_orchestrator.plugins'.")
            return True, cache
        if sub == "scan":
            try:
                found = PLUGINS.scan_filesystem()
                print("Discovered plugin packages/modules:")
                for it in found:
                    print(f"  - {it.get('module')}  ({it.get('type')})")
                print("Use '/plugins enable NAME' to enable by plugin name (if applicable).")
            except Exception as e:
                print(f"Scan failed: {e}")
            return True, cache
        if sub == "docs":
            try:
                name = parts[2] if len(parts) > 2 else None
                if not name:
                    print("Usage: /plugins docs NAME"); return True, cache
                p = BASE_DIR / "docs" / "plugins" / f"{name}.md"
                if p.exists():
                    print(f"Plugin docs: {p}")
                else:
                    print("No docs found for that plugin.")
            except Exception as e:
                print(f"Docs error: {e}")
            return True, cache
        if sub in {"enable","disable"} and len(parts) > 2:
            name = parts[2]
            PLUGINS.set_enabled(name, sub == "enable")
            print(f"Plugin '{name}' {'enabled' if sub=='enable' else 'disabled'}. Restart recommended.")
            return True, cache
        if sub == "disconnect" and len(parts) > 2:
            name = parts[2]
            PLUGINS.set_enabled(name, False)
            print(f"Plugin '{name}' disabled. Restart recommended.")
            return True, cache
        if sub == "reload":
            PLUGINS.reload()
            print("Plugins reloaded.")
            return True, cache
        if sub == "install" and len(parts) > 2:
            name = parts[2]
            pdir = PLUGINS.get_plugin_path(name)
            if not pdir or not pdir.exists():
                print("Plugin not found in plugins/. Use /plugins list."); return True, cache
            pip_list, sys_map, req = _read_plugin_deps(pdir)
            mgr = _pkg_manager()
            sys_pkgs = sys_map.get(mgr or "", [])
            if req and req.exists():
                print(f"Installing plugin deps from {req} …")
                run_cmd([sys.executable, "-m", "pip", "install", "-r", str(req)], mode="write")
            if pip_list:
                print("Installing plugin pip deps:", ", ".join(pip_list))
                _pip_install(pip_list)
            if sys_pkgs:
                print(f"Installing plugin system deps ({mgr}):", ", ".join(sys_pkgs))
                _sys_install(list(sys_pkgs))
            if not (req and req.exists()) and not pip_list and not sys_pkgs:
                print("No plugin dependencies found (requirements.txt or plugin.json).")
            return True, cache
        if sub in {"install-all", "install_all"}:
            names = [it.get("name") for it in PLUGINS.list_plugins()]
            for name in names:
                if not name:
                    continue
                _handle_command(f"/plugins install {name}", cache)
            return True, cache
        if sub in {"uninstall", "remove"} and len(parts) > 2:
            name = parts[2]
            pdir = PLUGINS.get_plugin_path(name)
            if not pdir or not pdir.exists():
                print("Plugin not found in plugins/. Use /plugins list."); return True, cache
            ans = input(f"Uninstall plugin '{name}' and delete {pdir}? [y/N]: ").strip().lower()
            if ans not in {"y", "yes"}:
                print("Cancelled.")
                return True, cache
            PLUGINS.set_enabled(name, False)
            try:
                shutil.rmtree(pdir)
                print(f"Deleted plugin folder: {pdir}")
            except Exception as e:
                print(f"Delete failed: {e}")
            return True, cache
        if sub == "install-git" and len(parts) > 2:
            url = parts[2]
            try:
                print(f"Installing plugin from {url} …")
                run_cmd([sys.executable, "-m", "pip", "install", f"git+{url}"], mode="write")
                PLUGINS.reload()
                print("Installed and reloaded plugins.")
            except Exception as e:
                print(f"Install failed: {e}")
            return True, cache
        if sub == "scaffold" and len(parts) > 2:
            name = parts[2]
            try:
                target_dir = BASE_DIR / "plugins" / name
                if target_dir.exists():
                    print("Plugin folder already exists."); return True, cache
                target_dir.mkdir(parents=True, exist_ok=True)
                init_py = target_dir / "__init__.py"
                plugin_py = target_dir / "plugin.py"
                plugin_json = target_dir / "plugin.json"
                skeleton = f"""from __future__ import annotations\n\nfrom pathlib import Path\nfrom typing import Any, Dict, List, Tuple\n\nPLUGIN_NAME = \"{name}\"\nABOUT = \"Short description shown via /about {name}\"\n\n\nclass {name.capitalize()}Plugin:\n    name = \"{name}\"\n    about = \"Short description for /help {name}\"\n\n    def __init__(self, env: Dict[str, Any]) -> None:\n        self.env = env\n        self.BASE_DIR: Path = env.get(\"BASE_DIR\")  # type: ignore[assignment]\n        self.run_cmd = env.get(\"run_cmd\")\n        self.spawn_cmd = env.get(\"spawn_cmd\")\n\n    def handle_command(self, line: str, cache: List[Path]) -> Tuple[bool, List[Path]]:\n        if line.startswith('/{name}'):\n            print('Hello from {name} plugin!')\n            return True, cache\n        return False, cache\n\n    def handle_natural(self, text: str) -> bool:\n        return False\n\n    def print_help_topic(self, topic: str) -> bool:\n        if topic.strip().lower() == \"{name}\":\n            print(\"{name} plugin:\")\n            print(\"  /{name}      Example command\")\n            return True\n        return False\n\n    def print_extra_help(self) -> None:\n        print(\"    /{name}                      Example command from {name} plugin\")\n\n    def llm_context(self) -> str:\n        return \"{name} plugin available. Prefer using its slash commands.\"\n\n    def commands_schema(self) -> list[str]:\n        return [\"/{name}\"]\n\n\ndef get_plugin(env: Dict[str, Any]) -> {name.capitalize()}Plugin:\n    return {name.capitalize()}Plugin(env)\n"""
                init_py.write_text("from .plugin import get_plugin\n", encoding="utf-8")
                plugin_py.write_text(skeleton, encoding="utf-8")
                plugin_json.write_text("{\\n  \\\"pip\\\": [],\\n  \\\"sys\\\": {}\\n}\\n", encoding="utf-8")
                print(f"Created plugin skeleton: {plugin_py}")
                return True, cache
            except Exception as e:
                print(f"Scaffold failed: {e}")
                return True, cache
        print("Usage: /plugins list | /plugins enable NAME | /plugins disable NAME | /plugins disconnect NAME | /plugins uninstall NAME | /plugins install NAME | /plugins install-all")
        return True, cache
    if line.startswith("/security"):
        # Local safety switches (especially for remote control). Treat as config edits.
        if is_remote_origin() and not _remote_policy_flag("remote_allow_plugin_admin", False):
            _remote_block("Blocked: /security is local-only for remote-origin runs.")
            return True, cache
        parts = line.split()
        sub = (parts[1].strip().lower() if len(parts) > 1 else "status")

        def _parse_on_off(tok: str) -> bool | None:
            t = (tok or "").strip().lower()
            if t in {"on", "true", "1", "yes", "y"}:
                return True
            if t in {"off", "false", "0", "no", "n"}:
                return False
            return None

        def _set_sec(key: str, val: bool) -> None:
            mgr = get_config_manager()
            cfg = mgr.config.to_dict() or {}
            sec = cfg.get("security") or {}
            sec[key] = bool(val)
            cfg["security"] = sec
            mgr.update_config(cfg)

        def _print_remote_status() -> None:
            try:
                sec = get_config_manager().config.security
                print("Remote control policy:")
                print(f"  remote_enabled:           {bool(getattr(sec, 'remote_enabled', False))}")
                print(f"  remote_allow_install:     {bool(getattr(sec, 'remote_allow_install', False))}")
                print(f"  remote_allow_training:    {bool(getattr(sec, 'remote_allow_training', False))}")
                print(f"  remote_allow_plugin_admin:{bool(getattr(sec, 'remote_allow_plugin_admin', False))}")
                print(f"  remote_auto_approve:      {bool(getattr(sec, 'remote_auto_approve', False))}")
            except Exception as e:
                print(f"Failed to load security config: {e}")

        if sub in {"help", "h", "?"}:
            print("Security switches:")
            print("  /security status")
            print("  /security remote on|off")
            print("  /security remote-allow-install on|off")
            print("  /security remote-allow-training on|off")
            print("  /security remote-allow-plugin-admin on|off")
            print("  /security remote-auto-approve on|off")
            return True, cache

        if sub in {"status", "show"}:
            _print_remote_status()
            return True, cache

        if len(parts) < 3:
            print("Usage: /security SUBCOMMAND on|off  (use /security help)")
            return True, cache

        val = _parse_on_off(parts[2])
        if val is None:
            print("Expected on|off")
            return True, cache

        if sub == "remote":
            _set_sec("remote_enabled", val)
            print(f"remote_enabled => {val}")
            return True, cache
        if sub == "remote-allow-install":
            _set_sec("remote_allow_install", val)
            print(f"remote_allow_install => {val}")
            return True, cache
        if sub == "remote-allow-training":
            _set_sec("remote_allow_training", val)
            print(f"remote_allow_training => {val}")
            return True, cache
        if sub == "remote-allow-plugin-admin":
            _set_sec("remote_allow_plugin_admin", val)
            print(f"remote_allow_plugin_admin => {val}")
            return True, cache
        if sub == "remote-auto-approve":
            _set_sec("remote_auto_approve", val)
            print(f"remote_auto_approve => {val}")
            return True, cache

        print("Unknown subcommand. Use /security help")
        return True, cache
    if line.startswith("/remote"):
        # Remote control management is local-only by default.
        parts = line.split()
        sub = (parts[1].strip().lower() if len(parts) > 1 else "help")
        if is_remote_origin() and sub not in {"help", "h", "?", "status", "quickstart"}:
            _remote_block("Blocked: /remote management is local-only for remote-origin runs.")
            return True, cache

        def _parse_on_off(tok: str) -> bool | None:
            t = (tok or "").strip().lower()
            if t in {"on", "true", "1", "yes", "y"}:
                return True
            if t in {"off", "false", "0", "no", "n"}:
                return False
            return None

        def _print_remote_status() -> None:
            sec = _remote_security_snapshot()
            print("Remote status:")
            print(f"  remote_enabled:           {sec['remote_enabled']}")
            print(f"  remote_allow_install:     {sec['remote_allow_install']}")
            print(f"  remote_allow_training:    {sec['remote_allow_training']}")
            print(f"  remote_allow_plugin_admin:{sec['remote_allow_plugin_admin']}")
            print(f"  remote_auto_approve:      {sec['remote_auto_approve']}")
            kill_on = _remote_kill_switch_path().exists()
            print(f"  kill_switch:              {kill_on} ({_remote_kill_switch_path()})")

            url, token = _load_bridge_state()
            if url and token:
                alive = _bridge_alive(url, token)
                print(f"  bridge:                   {'running' if alive else 'unreachable'} ({url})")
            else:
                print("  bridge:                   missing runtime/bridge.json")

            try:
                from integrations.discord_bot.state import list_allowlisted_users
                users = list_allowlisted_users()
                print(f"  discord_allowlist_users:  {len(users)}")
                for u in users[:5]:
                    who = u.username or "(unknown)"
                    print(f"    - {u.user_id}  {who}")
                if len(users) > 5:
                    print(f"    ... and {len(users) - 5} more")
            except Exception as e:
                print(f"  discord_allowlist_users:  error ({e})")

            rc, out, err = _run_helper_script("scripts/discord_bot_service.py", ["status"])
            if out:
                for ln in out.splitlines():
                    print(f"  {ln}")
            elif err:
                print(f"  discord_bot_service:      error ({err})")
            elif rc != 0:
                print("  discord_bot_service:      failed")

        if sub in {"help", "h", "?"}:
            print("Remote commands:")
            print("  /remote status")
            print("  /remote setup [--start-bot] [--ttl N]")
            print("  /remote quickstart")
            print("  /remote on|off")
            print("  /remote pair [TTL_SECONDS]")
            print("  /remote allowlist list")
            print("  /remote allowlist rm USER_ID")
            print("  /remote bridge status|start|stop")
            print("  /remote bot status|start|stop")
            print("  /remote bot token status|set TOKEN|clear")
            print("  /remote kill on|off")
            return True, cache

        if sub == "status":
            _print_remote_status()
            return True, cache

        if sub == "quickstart":
            doc = _remote_quickstart_doc()
            if doc.exists():
                print(f"Quickstart: {doc}")
            else:
                print(f"Quickstart doc missing: {doc}")
            return True, cache

        if sub in {"on", "off"}:
            val = (sub == "on")
            _set_security_flag("remote_enabled", val)
            print(f"remote_enabled => {val}")
            return True, cache

        if sub == "setup":
            ttl = 600
            start_bot = False
            rest = parts[2:] if len(parts) > 2 else []
            i = 0
            while i < len(rest):
                tok = rest[i].strip().lower()
                if tok == "--start-bot":
                    start_bot = True
                    i += 1
                    continue
                if tok == "--ttl" and (i + 1) < len(rest):
                    try:
                        ttl = max(30, min(3600, int(rest[i + 1])))
                    except Exception:
                        pass
                    i += 2
                    continue
                i += 1

            _set_security_flag("remote_enabled", True)
            print("remote_enabled => True")

            rc, out, err = _run_helper_script("scripts/bridge_service.py", ["start"])
            if out:
                print(out)
            elif err:
                print(f"Bridge start error: {err}")
            elif rc != 0:
                print("Bridge start failed.")

            try:
                from integrations.discord_bot.state import create_pairing_code
                code = create_pairing_code(ttl_seconds=ttl)
                print(f"Pairing code ({ttl}s): {code}")
            except Exception as e:
                print(f"Pairing code generation failed: {e}")

            if start_bot:
                rc, out, err = _run_helper_script("scripts/discord_bot_service.py", ["start"])
                if out:
                    print(out)
                elif err:
                    print(f"Discord bot start error: {err}")
                elif rc != 0:
                    print("Discord bot start failed.")
            else:
                print("Next: /remote bot start")
            print("DM your bot: pair <code>")
            return True, cache

        if sub == "pair":
            ttl = 600
            if len(parts) > 2:
                try:
                    ttl = max(30, min(3600, int(parts[2])))
                except Exception:
                    print("Usage: /remote pair [TTL_SECONDS]")
                    return True, cache
            try:
                from integrations.discord_bot.state import create_pairing_code
                code = create_pairing_code(ttl_seconds=ttl)
                print(f"Pairing code ({ttl}s): {code}")
            except Exception as e:
                print(f"Pairing code generation failed: {e}")
            return True, cache

        if sub == "allowlist":
            if len(parts) < 3:
                print("Usage: /remote allowlist list | /remote allowlist rm USER_ID")
                return True, cache
            act = parts[2].strip().lower()
            try:
                from integrations.discord_bot.state import list_allowlisted_users, remove_allowlisted_user
            except Exception as e:
                print(f"Allowlist unavailable: {e}")
                return True, cache
            if act == "list":
                users = list_allowlisted_users()
                if not users:
                    print("Allowlist: empty")
                    return True, cache
                print("Allowlisted users:")
                for u in users:
                    who = u.username or "(unknown)"
                    ts = u.paired_at or ""
                    print(f"- {u.user_id}  {who}  {ts}")
                return True, cache
            if act in {"rm", "remove", "del", "delete"}:
                if len(parts) < 4:
                    print("Usage: /remote allowlist rm USER_ID")
                    return True, cache
                ok = remove_allowlisted_user(parts[3])
                print("Removed." if ok else "User not found.")
                return True, cache
            print("Usage: /remote allowlist list | /remote allowlist rm USER_ID")
            return True, cache

        if sub == "bridge":
            args = parts[2:] if len(parts) > 2 else ["status"]
            rc, out, err = _run_helper_script("scripts/bridge_service.py", args)
            if out:
                print(out)
            elif err:
                print(err)
            elif rc != 0:
                print("Bridge command failed.")
            return True, cache

        if sub == "bot":
            if len(parts) < 3:
                print("Usage: /remote bot status|start|stop|token")
                return True, cache
            act = parts[2].strip().lower()
            if act == "token":
                if len(parts) < 4:
                    print("Usage: /remote bot token status|set TOKEN|clear")
                    return True, cache
                tsub = parts[3].strip().lower()
                if tsub == "status":
                    rc, out, err = _run_helper_script("scripts/discord_bot_service.py", ["token-status"])
                    if out:
                        print(out)
                    elif err:
                        print(err)
                    elif rc != 0:
                        print("Token status failed.")
                    return True, cache
                if tsub == "clear":
                    rc, out, err = _run_helper_script("scripts/discord_bot_service.py", ["token-clear"])
                    if out:
                        print(out)
                    elif err:
                        print(err)
                    elif rc != 0:
                        print("Token clear failed.")
                    return True, cache
                if tsub == "set":
                    token = parts[4].strip() if len(parts) > 4 else ""
                    if not token:
                        try:
                            token = input("Discord bot token: ").strip()
                        except EOFError:
                            token = ""
                    if not token:
                        print("Usage: /remote bot token set TOKEN")
                        return True, cache
                    rc, out, err = _run_helper_script("scripts/discord_bot_service.py", ["token-set", token])
                    if out:
                        print(out)
                    elif err:
                        print(err)
                    elif rc != 0:
                        print("Token set failed.")
                    return True, cache
                print("Usage: /remote bot token status|set TOKEN|clear")
                return True, cache

            if act not in {"status", "start", "stop"}:
                print("Usage: /remote bot status|start|stop|token")
                return True, cache
            rc, out, err = _run_helper_script("scripts/discord_bot_service.py", [act])
            if out:
                print(out)
            elif err:
                print(err)
            elif rc != 0:
                print("Bot command failed.")
            return True, cache

        if sub == "kill":
            if len(parts) < 3:
                print("Usage: /remote kill on|off")
                return True, cache
            val = _parse_on_off(parts[2])
            if val is None:
                print("Expected on|off")
                return True, cache
            p = _remote_kill_switch_path()
            if val:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("1\n", encoding="utf-8")
                try:
                    os.chmod(p, 0o600)
                except Exception:
                    pass
                print(f"Kill switch enabled: {p}")
            else:
                try:
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass
                print(f"Kill switch disabled: {p}")
            return True, cache

        print("Usage: /remote help")
        return True, cache
    if line.startswith("/openclaw"):
        parts = line.split()
        sub = (parts[1].strip().lower() if len(parts) > 1 else "help")
        read_only = sub in {"help", "h", "?", "status", "doctor", "install-guide", "guide", "docs", "options"}
        if sub == "source":
            src_action = (parts[2].strip().lower() if len(parts) > 2 else "status")
            read_only = src_action in {"status", "show"}
        if sub == "bridge":
            bridge_action = (parts[2].strip().lower() if len(parts) > 2 else "status")
            read_only = bridge_action in {"status", "show"}
        if sub in {"events", "watch"}:
            read_only = True
        if is_remote_origin() and not read_only:
            _remote_block("Blocked: /openclaw management is local-only for remote-origin runs.")
            return True, cache

        if sub in {"help", "h", "?"}:
            print("OpenClaw commands:")
            print("  /openclaw bridge status|start|stop")
            print("  /openclaw run PROMPT")
            print("  /openclaw events RUN_ID [SINCE]")
            print("  /openclaw watch RUN_ID [--interval SEC] [--timeout SEC]")
            print("  /openclaw approve APPROVAL_ID allow|deny")
            print("  /openclaw test")
            print("  /openclaw setup")
            print("  /openclaw options")
            print("  /openclaw source status|set SPEC|clear")
            print("  /openclaw install PROFILE [SOURCE] [--module MOD] [--discord] [--configure-discord] [--start] [--token TOKEN] [--pair N]")
            print("  /openclaw status")
            print("  /openclaw doctor")
            print("  /openclaw install-guide")
            print("  /openclaw scaffold")
            print("  /openclaw docs")
            print("Planner-only model: OpenClaw plans, Tool_Factory executes.")
            return True, cache

        if sub == "bridge":
            act = (parts[2].strip().lower() if len(parts) > 2 else "status")
            extra = parts[3:] if len(parts) > 3 else []
            if act not in {"status", "start", "stop"}:
                print("Usage: /openclaw bridge status|start|stop")
                return True, cache
            rc, out, err = _run_helper_script("scripts/bridge_service.py", [act, *extra])
            if out:
                print(out)
            elif err:
                print(err)
            elif rc != 0:
                print("Bridge command failed.")
            if act in {"status", "start"}:
                url, token = _load_bridge_state()
                if url and token:
                    alive = _bridge_alive(url, token)
                    print(f"Bridge endpoint: {url} ({'reachable' if alive else 'unreachable'})")
                else:
                    print("Bridge state file missing (runtime/bridge.json).")
            return True, cache

        if sub == "run":
            prompt = ""
            if len(parts) > 2:
                try:
                    prompt = line.split(None, 2)[2].strip()
                except Exception:
                    prompt = ""
            if not prompt:
                print("Usage: /openclaw run PROMPT")
                return True, cache
            gw, err = _openclaw_gateway()
            if gw is None:
                print("OpenClaw gateway unavailable.")
                print(f"Reason: {err}")
                print("Try: /openclaw bridge start")
                return True, cache
            try:
                run_id = gw.run(  # type: ignore[union-attr]
                    prompt,
                    origin="openclaw",
                    actor=_openclaw_local_actor(),
                    ui_target="starky",
                    ui_panel="auto",
                    controller="hummingbird",
                )
                print(f"OpenClaw run started: {run_id}")
                print(f"Next: /openclaw watch {run_id}")
            except Exception as e:
                print(f"OpenClaw run failed: {e}")
            return True, cache

        if sub == "events":
            if len(parts) < 3:
                print("Usage: /openclaw events RUN_ID [SINCE]")
                return True, cache
            run_id = parts[2].strip()
            since = 0
            if len(parts) > 3:
                try:
                    since = max(0, int(parts[3]))
                except Exception:
                    print("Invalid SINCE value; expected integer.")
                    return True, cache
            gw, err = _openclaw_gateway()
            if gw is None:
                print("OpenClaw gateway unavailable.")
                print(f"Reason: {err}")
                print("Try: /openclaw bridge start")
                return True, cache
            try:
                data = gw.events(run_id, since=since)  # type: ignore[union-attr]
                events = data.get("events") or []
                next_idx = int(data.get("next") or since)
                print(f"Run events: run_id={run_id} since={since} next={next_idx}")
                shown = _print_openclaw_events(events if isinstance(events, list) else [])
                if shown == 0:
                    print("  (no new events)")
            except Exception as e:
                print(f"OpenClaw events failed: {e}")
            return True, cache

        if sub == "watch":
            if len(parts) < 3:
                print("Usage: /openclaw watch RUN_ID [--interval SEC] [--timeout SEC]")
                return True, cache
            run_id = parts[2].strip()
            interval = 1.0
            timeout = 300.0
            since = 0
            rest = parts[3:] if len(parts) > 3 else []
            i = 0
            while i < len(rest):
                tok = rest[i].strip().lower()
                if tok == "--interval" and (i + 1) < len(rest):
                    try:
                        interval = max(0.2, float(rest[i + 1]))
                    except Exception:
                        print("Invalid --interval value.")
                        return True, cache
                    i += 2
                    continue
                if tok == "--timeout" and (i + 1) < len(rest):
                    try:
                        timeout = max(1.0, float(rest[i + 1]))
                    except Exception:
                        print("Invalid --timeout value.")
                        return True, cache
                    i += 2
                    continue
                if tok == "--since" and (i + 1) < len(rest):
                    try:
                        since = max(0, int(rest[i + 1]))
                    except Exception:
                        print("Invalid --since value.")
                        return True, cache
                    i += 2
                    continue
                print(f"Unknown watch flag: {rest[i]}")
                print("Usage: /openclaw watch RUN_ID [--interval SEC] [--timeout SEC] [--since N]")
                return True, cache
            gw, err = _openclaw_gateway()
            if gw is None:
                print("OpenClaw gateway unavailable.")
                print(f"Reason: {err}")
                print("Try: /openclaw bridge start")
                return True, cache
            print(f"Watching run {run_id} (interval={interval:.2f}s timeout={timeout:.0f}s since={since}) ...")
            shown = 0
            try:
                for ev in gw.watch(  # type: ignore[union-attr]
                    run_id,
                    since=since,
                    interval=interval,
                    timeout=timeout,
                ):
                    if not isinstance(ev, dict):
                        continue
                    shown += 1
                    print(f"  {shown:02d}. {_format_openclaw_event(ev)}")
                    if str(ev.get("type") or "").strip() == "approval_request":
                        aid = str(ev.get("id") or "").strip()
                        if aid:
                            print(f"      approve with: /openclaw approve {aid} allow|deny")
                print(f"Watch complete. events={shown}")
            except Exception as e:
                print(f"OpenClaw watch failed: {e}")
            return True, cache

        if sub == "approve":
            if len(parts) < 4:
                print("Usage: /openclaw approve APPROVAL_ID allow|deny")
                return True, cache
            approval_id = parts[2].strip()
            decision = parts[3].strip().lower()
            if decision not in {"allow", "deny"}:
                print("Decision must be allow or deny.")
                return True, cache
            gw, err = _openclaw_gateway()
            if gw is None:
                print("OpenClaw gateway unavailable.")
                print(f"Reason: {err}")
                print("Try: /openclaw bridge start")
                return True, cache
            try:
                ok = bool(gw.approve(approval_id, decision == "allow"))  # type: ignore[union-attr]
                if ok:
                    print(f"Approval decision sent: {approval_id} => {decision}")
                else:
                    print(f"Approval decision failed: {approval_id}")
            except Exception as e:
                print(f"OpenClaw approve failed: {e}")
            return True, cache

        if sub == "test":
            gw, err = _openclaw_gateway()
            if gw is None:
                print("OpenClaw gateway unavailable.")
                print(f"Reason: {err}")
                print("Try: /openclaw bridge start")
                return True, cache
            try:
                st = gw.status()  # type: ignore[union-attr]
                ok = bool(st.get("ok"))
                print(f"Bridge status: {'OK' if ok else 'FAIL'} code={st.get('code')} url={st.get('bridge_url')}")
                if not ok:
                    print("Run /openclaw bridge start and retry.")
                    return True, cache
                run_id = gw.run(  # type: ignore[union-attr]
                    "/help openclaw",
                    origin="openclaw",
                    actor=_openclaw_local_actor(),
                    ui_target="starky",
                    ui_panel="help",
                    controller="hummingbird",
                )
                print(f"Smoke run started: {run_id}")
                shown = 0
                for ev in gw.watch(run_id, since=0, interval=0.8, timeout=45):  # type: ignore[union-attr]
                    if not isinstance(ev, dict):
                        continue
                    shown += 1
                    print(f"  {shown:02d}. {_format_openclaw_event(ev)}")
                print("OpenClaw test result: PASS" if shown > 0 else "OpenClaw test result: no events observed")
            except Exception as e:
                print(f"OpenClaw test failed: {e}")
            return True, cache

        if sub == "options":
            print("OpenClaw install profiles:")
            print("  adapter  -> local adapter scaffold only (no engine install)")
            print("  core     -> adapter + OpenClaw engine install")
            print("  discord  -> adapter + Discord integration dependency (optional later)")
            print("  all      -> adapter + engine + Discord dependency (optional later)")
            print("")
            print("Local runtime commands (no Discord required):")
            print("  /openclaw bridge start")
            print("  /openclaw run PROMPT")
            print("  /openclaw watch RUN_ID")
            print("  /openclaw approve APPROVAL_ID allow|deny")
            print("  /openclaw test")
            print("")
            print("Source spec formats (for engine install):")
            print("  pip:PACKAGE_NAME")
            print("  git:https://github.com/ORG/REPO.git")
            print("  https://github.com/ORG/REPO.git   (auto treated as git source)")
            print("")
            print("Examples:")
            print("  /openclaw source set git:https://github.com/ORG/REPO.git")
            print("  /openclaw install core")
            print("  /openclaw bridge start")
            print("  /openclaw run open clock panel and report status")
            return True, cache

        if sub == "source":
            act = (parts[2].strip().lower() if len(parts) > 2 else "status")
            state = _load_openclaw_state()
            if act in {"status", "show"}:
                src = str(state.get("engine_source") or "").strip()
                mod = str(state.get("engine_module") or "").strip()
                print("OpenClaw source:")
                print(f"  engine_source: {src or '(not set)'}")
                print(f"  engine_module: {mod or '(not set)'}")
                return True, cache
            if act == "clear":
                state["engine_source"] = ""
                state["engine_module"] = ""
                _save_openclaw_state(state)
                print("OpenClaw source cleared.")
                return True, cache
            if act == "set":
                spec = ""
                if len(parts) > 3:
                    spec = line.split(None, 3)[3].strip()
                if not spec:
                    print("Usage: /openclaw source set SPEC")
                    return True, cache
                state["engine_source"] = spec
                _save_openclaw_state(state)
                print(f"OpenClaw source set: {spec}")
                return True, cache
            print("Usage: /openclaw source status|set SPEC|clear")
            return True, cache

        if sub in {"install-guide", "guide", "docs"}:
            doc = _openclaw_runbook_doc()
            if doc.exists():
                print(f"OpenClaw runbook: {doc}")
            else:
                print(f"OpenClaw runbook missing: {doc}")
            return True, cache

        if sub == "scaffold":
            root = _ensure_openclaw_scaffold()
            print(f"OpenClaw adapter scaffold ready: {root}")
            return True, cache

        if sub == "setup":
            if not sys.stdin.isatty():
                print("Non-interactive shell. Use /openclaw install PROFILE ...")
                return True, cache
            state = _load_openclaw_state()
            try:
                profile = input("Profile [adapter/core/discord/all] (default core): ").strip().lower() or "core"
            except EOFError:
                profile = "core"
            profile = _normalize_openclaw_profile(profile)
            if not profile:
                print("Invalid profile. Use adapter/core/discord/all.")
                return True, cache

            source_spec = ""
            module_hint = ""
            need_engine = profile in {"core", "all"}
            need_discord = profile in {"discord", "all"}
            if need_engine:
                cur = str(state.get("engine_source") or "").strip()
                prompt = f"Engine source [{cur}] (pip:PKG or git:URL): " if cur else "Engine source (pip:PKG or git:URL): "
                try:
                    source_spec = input(prompt).strip()
                except EOFError:
                    source_spec = ""
                if not source_spec:
                    source_spec = cur
                try:
                    module_hint = input("Engine module import name (optional, e.g. openclaw): ").strip()
                except EOFError:
                    module_hint = ""

            include_discord = False
            configure_discord = False
            start_discord = False
            discord_token = ""
            pair_ttl = 0
            if not need_discord:
                try:
                    extra = input("Also install Discord integration? [y/N]: ").strip().lower()
                except EOFError:
                    extra = ""
                include_discord = extra in {"y", "yes"}
                need_discord = include_discord
            if need_discord:
                try:
                    cfg = input("Configure Discord runtime now (remote on + bridge + optional bot)? [y/N]: ").strip().lower()
                except EOFError:
                    cfg = ""
                configure_discord = cfg in {"y", "yes"}
                if configure_discord:
                    try:
                        start_ans = input("Start Discord bot now? [y/N]: ").strip().lower()
                    except EOFError:
                        start_ans = ""
                    start_discord = start_ans in {"y", "yes"}
                    try:
                        discord_token = input("Discord bot token (optional; leave blank to keep existing): ").strip()
                    except EOFError:
                        discord_token = ""
                    try:
                        ttl_raw = input("Generate pairing code TTL seconds (0 to skip, default 600): ").strip()
                    except EOFError:
                        ttl_raw = ""
                    if ttl_raw:
                        try:
                            pair_ttl = max(0, min(3600, int(ttl_raw)))
                        except Exception:
                            pair_ttl = 600
                    else:
                        pair_ttl = 600

            ok, logs = _openclaw_install_profile(
                profile,
                source_spec=source_spec,
                module_hint=module_hint,
                include_discord=include_discord,
                configure_discord=configure_discord,
                start_discord=start_discord,
                discord_token=discord_token,
                pair_ttl=pair_ttl,
            )
            print("OpenClaw setup result:")
            for ln in logs:
                print(f"  - {ln}")
            print("Status: OK" if ok else "Status: FAILED (see messages above)")
            return True, cache

        if sub == "install":
            if len(parts) < 3:
                print("Usage: /openclaw install PROFILE [SOURCE] [--module MOD] [--discord] [--configure-discord] [--start] [--token TOKEN] [--pair N]")
                return True, cache
            profile = parts[2].strip().lower()
            source_spec = ""
            module_hint = ""
            include_discord = False
            configure_discord = False
            start_discord = False
            discord_token = ""
            pair_ttl = 0

            rest = parts[3:] if len(parts) > 3 else []
            i = 0
            while i < len(rest):
                tok = rest[i]
                low = tok.strip().lower()
                if low == "--discord":
                    include_discord = True
                    i += 1
                    continue
                if low in {"--configure-discord", "--configure"}:
                    configure_discord = True
                    i += 1
                    continue
                if low in {"--start", "--start-discord"}:
                    configure_discord = True
                    start_discord = True
                    i += 1
                    continue
                if low == "--module" and (i + 1) < len(rest):
                    module_hint = rest[i + 1].strip()
                    i += 2
                    continue
                if low == "--token" and (i + 1) < len(rest):
                    discord_token = rest[i + 1].strip()
                    configure_discord = True
                    i += 2
                    continue
                if low == "--pair" and (i + 1) < len(rest):
                    configure_discord = True
                    try:
                        pair_ttl = max(0, min(3600, int(rest[i + 1])))
                    except Exception:
                        print("Invalid --pair value. Expected integer seconds.")
                        return True, cache
                    i += 2
                    continue
                if low.startswith("--"):
                    print(f"Unknown flag: {tok}")
                    print("Usage: /openclaw install PROFILE [SOURCE] [--module MOD] [--discord] [--configure-discord] [--start] [--token TOKEN] [--pair N]")
                    return True, cache
                if not source_spec:
                    source_spec = tok.strip()
                else:
                    source_spec = f"{source_spec} {tok.strip()}".strip()
                i += 1

            ok, logs = _openclaw_install_profile(
                profile,
                source_spec=source_spec,
                module_hint=module_hint,
                include_discord=include_discord,
                configure_discord=configure_discord,
                start_discord=start_discord,
                discord_token=discord_token,
                pair_ttl=pair_ttl,
            )
            print("OpenClaw install result:")
            for ln in logs:
                print(f"  - {ln}")
            print("Status: OK" if ok else "Status: FAILED (see messages above)")
            return True, cache

        if sub in {"status", "doctor"}:
            sec = _remote_security_snapshot()
            url, token = _load_bridge_state()
            bridge_ok = bool(url and token and _bridge_alive(url, token))
            runbook_ok = _openclaw_runbook_doc().exists()
            adapter_dir = BASE_DIR / "integrations" / "openclaw_adapter"
            scaffold_ok = (adapter_dir / "adapter_stub.py").exists()
            state = _load_openclaw_state()
            engine_source = str(state.get("engine_source") or "").strip()
            engine_module = str(state.get("engine_module") or "").strip()
            engine_detected = _openclaw_engine_detected(state)
            discord_detected = _module_available("discord")
            profiles = [str(x).strip() for x in (state.get("profiles_installed") or []) if str(x).strip()]

            print("OpenClaw readiness:")
            print(f"  remote_enabled:      {sec['remote_enabled']}")
            print(f"  bridge_ready:        {bridge_ok}")
            print(f"  runbook_present:     {runbook_ok} ({_openclaw_runbook_doc()})")
            print(f"  scaffold_present:    {scaffold_ok} ({adapter_dir})")
            print(f"  engine_source:       {engine_source or '(not set)'}")
            print(f"  engine_module:       {engine_module or '(not set)'}")
            print(f"  engine_detected:     {engine_detected}")
            print(f"  discord_detected:    {discord_detected} (optional, deferred)")
            print(f"  profiles_installed:  {', '.join(profiles) if profiles else '(none)'}")
            print(f"  last_install_at:     {str(state.get('last_install_at') or '(never)')}")
            print("  execution_boundary:  planner-only (Tool_Factory bridge is executor)")

            if sub == "doctor":
                print("")
                print("Doctor checklist:")
                print(f"  1. Start bridge: {'OK' if bridge_ok else 'RUN /openclaw bridge start'}")
                print(f"  2. Verify bridge state: {'OK' if (url and token) else 'missing runtime/bridge.json'}")
                print(f"  3. Ensure scaffold: {'OK' if scaffold_ok else 'RUN /openclaw scaffold'}")
                print(f"  4. Set engine source: {'OK' if engine_source else 'RUN /openclaw source set SPEC'}")
                print(f"  5. Install engine: {'OK' if engine_detected else 'RUN /openclaw install core'}")
                print("  6. Run smoke test: RUN /openclaw test")
                print(f"  7. Read runbook: {'OK' if runbook_ok else 'missing doc'}")
                print(f"  8. Discord integration (optional later): {'ready' if discord_detected else 'not installed'}")
            return True, cache

        print("Usage: /openclaw help")
        return True, cache
    if line.startswith("/set "):
        if is_remote_origin() and not _remote_policy_flag("remote_allow_plugin_admin", False):
            _remote_block("Blocked: config edits are local-only for remote-origin runs.")
            return True, cache
        try:
            _, key, val = line.split(None, 2)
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
                print("Unknown key. Use: model, temperature, system_model, system_temperature, appgen_model, appgen_temperature"); return True, cache
            mgr.update_config(cfg)
            print("Updated.")
        except Exception as e:
            print(f"/set error: {e}")
        return True, cache
    if line.startswith("/openai-key") or line.startswith("/apikey"):
        parts = line.split(None, 2)
        if len(parts) == 1 or (len(parts) > 1 and parts[1] == "status"):
            print("OpenAI API key:", "configured" if _openai_key_status() else "missing")
            if not _openai_key_status():
                print(f"Set with: /openai-key set YOUR_KEY  (writes to {_openai_key_file()})")
            return True, cache
        if len(parts) >= 3 and parts[1] == "set":
            _openai_key_set(parts[2])
            return True, cache
        print("Usage: /openai-key status | /openai-key set YOUR_KEY")
        return True, cache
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
    if line == "/shortcuts":
        sc = get_config_manager().get_shortcuts()
        if not sc:
            print("No shortcuts defined. Use /shortcut set NAME URL")
        else:
            print("Shortcuts:")
            for k in sorted(sc.keys(), key=lambda s: s.lower()):
                print(f"  {k:15} -> {sc[k]}")
        return True, cache
    if line.startswith("/shortcut "):
        parts = line.split()
        if len(parts) >= 3 and parts[1] == "set":
            try:
                name = parts[2]
                url = " ".join(parts[3:]) if len(parts) > 3 else ""
                if not url:
                    print("Usage: /shortcut set NAME URL"); return True, cache
                mgr = get_config_manager()
                cur = mgr.get_shortcuts()
                cur[name.lower()] = url
                mgr.update_config({"shortcuts": cur})
                print(f"Set shortcut '{name}' -> {url}")
            except Exception as e:
                print(f"Failed to set shortcut: {e}")
            return True, cache
        if len(parts) == 3 and parts[1] in {"rm","del","remove"}:
            name = parts[2]
            mgr = get_config_manager()
            cur = mgr.get_shortcuts()
            if cur.pop(name.lower(), None) is not None:
                mgr.update_config({"shortcuts": cur})
                print(f"Removed shortcut '{name}'.")
            else:
                print("No such shortcut.")
            return True, cache
        print("Usage: /shortcut set NAME URL | /shortcut rm NAME")
        return True, cache
    if line == "/dashboard":
        try:
            run_dashboard(BASE_DIR)
        except Exception as e:
            print(f"Dashboard error: {e}")
        return True, cache
    if line.startswith("/starkygui"):
        try:
            parts = line.split()
            if len(parts) > 1 and parts[1].lower() == 'install':
                try:
                    res = run_cmd([sys.executable, '-m', 'pip', 'install', 'PySide6', 'PySide6-QtWebEngine', 'PySide6-QtMultimedia'], mode='write')
                    if res.get('rc') == 0:
                        print('PySide6 + QtWebEngine + QtMultimedia installed.')
                    else:
                        print('Install failed. See logs.')
                except Exception as e:
                    print(f'Install error: {e}')
                return True, cache
            if len(parts) > 1 and parts[1].lower() == 'vs':
                script = BASE_DIR / 'scripts' / 'launch_starkygui.py'
                if script.exists():
                    print("Building and opening StarkyGUI VS Code extension (dev host)…")
                    subprocess.Popen([sys.executable, str(script), '--open'], cwd=str(BASE_DIR))
                    print("If VS Code opens, look for the StarkyGUI activity and Dashboard.")
                else:
                    print("VS Code launcher not found.")
                return True, cache
            want_desktop = len(parts) > 1 and parts[1].lower() == 'desktop'
            if want_desktop:
                try:
                    import PySide6  # type: ignore
                except Exception:
                    print("PySide6 not installed. Run '/starkygui install' first.")
                    return True, cache
                print("Launching StarkyGUI desktop (PySide6)…")
                subprocess.Popen([sys.executable, '-m', 'starkygui_app.main'], cwd=str(BASE_DIR))
                print("StarkyGUI desktop started.")
                return True, cache
            # Default: web UI
            try:
                import PySide6  # type: ignore
                from PySide6.QtWebEngineWidgets import QWebEngineView  # type: ignore
            except Exception:
                print("QtWebEngine not installed. Run '/starkygui install' first.")
                return True, cache
            print("Launching StarkyGUI web shell (QtWebEngine)…")
            subprocess.Popen([sys.executable, '-m', 'starkygui_app.web_main'], cwd=str(BASE_DIR))
            print("StarkyGUI web shell started.")
        except Exception as e:
            print(f"StarkyGUI launch error: {e}")
        return True, cache
    if line.startswith("/log"):
        try:
            parts = line.split()
            n = int(parts[1]) if len(parts) > 1 else 20
        except Exception:
            n = 20
        logp = BASE_DIR / "runtime" / "command_log.jsonl"
        if not logp.exists():
            print("No command log yet.")
            return True, cache
        try:
            lines = logp.read_text(encoding="utf-8", errors="ignore").splitlines()
            tail = lines[-n:] if n > 0 else lines
            for ln in tail:
                print(ln)
        except Exception as e:
            print(f"log read failed: {e}")
        return True, cache
    if line.startswith("/prune "):
        try:
            days = int(line.split()[1])
            cutoff = time.time() - days*86400
            removed = 0
            for p in RUNNING_DIR.iterdir():
                try:
                    if p.is_dir() and p.stat().st_mtime < cutoff:
                        shutil.rmtree(p, ignore_errors=True)
                        removed += 1
                except Exception:
                    pass
            print(f"Pruned {removed} projects older than {days} days from RUNNING/.")
        except Exception:
            print("Usage: /prune N")
        return True, cache
    # If it looks like a slash command but wasn't recognized, don't treat it as a prompt
    if line.startswith("/"):
        print("Unknown command. Type /help."); return True, cache
    return False, cache

def _split_actions(line: str) -> list[str]:
    """Split a line into sequential actions on safe delimiters without breaking common queries.
    Delimiters: ';', '&&', ' and then ', ' then '.
    """
    s = line.strip()
    if not s:
        return []
    # Normalize common typos before splitting
    try:
        s = re.sub(r"\bthne\b|\bhtne\b|\bhten\b|\btehn\b", "then", s, flags=re.I)
        s = re.sub(r"afte\s*rthat|\bafterthat\b", "after that", s, flags=re.I)
        s = re.sub(r"\s+", " ", s).strip()
    except Exception:
        pass
    # Normalize spacing around delimiters
    parts: list[str] = []
    tmp = re.split(r"\s*(?:;|&&|\band then\b|\bthen\b|\bafter that\b)\s*", s, flags=re.IGNORECASE)
    for p in tmp:
        p = p.strip()
        if p:
            parts.append(p)
    return parts

def _core_commands_schema() -> list[str]:
    return [
        "/remote status",
        "/remote setup",
        "/openclaw bridge status",
        "/openclaw run PROMPT",
        "/openclaw watch RUN_ID",
        "/openclaw events RUN_ID",
        "/openclaw approve APPROVAL_ID allow",
        "/openclaw test",
        "/openclaw setup",
        "/openclaw install core",
        "/openclaw status",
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

def _send_sparrow_bridge(prompt: str) -> bool:
    prompt = (prompt or "").strip()
    if not prompt:
        return False
    bridge_path = BASE_DIR / "runtime" / "bridge.json"
    if not bridge_path.exists():
        print("Sparrow bridge not available. Launch StarkyGUI to enable it.")
        return True
    try:
        data = json.loads(bridge_path.read_text() or "{}")
    except Exception:
        print("Sparrow bridge config is invalid.")
        return True
    url = str(data.get("url") or "").strip()
    token = str(data.get("token") or "").strip()
    if not url or not token:
        print("Sparrow bridge config missing url/token.")
        return True
    payload = {
        "prompt": prompt,
        "context": "",
        "options": {
            "controller": "sparrow",
            "ui_target": "starky",
            "ui_panel": "auto",
        },
    }
    req = Request(
        f"{url}/v1/run",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=5) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
        obj = json.loads(body or "{}")
        run_id = str(obj.get("run_id") or "").strip()
        if run_id:
            print(f"Sparrow run started: {run_id}")
        else:
            print("Sparrow run started.")
        return True
    except (URLError, TimeoutError, json.JSONDecodeError):
        print("Sparrow bridge request failed.")
        return True


def _openclaw_gateway() -> tuple[Any | None, str]:
    try:
        from integrations.openclaw_adapter.adapter_stub import StarkyGateway

        gw = StarkyGateway.from_bridge_file(timeout=20.0)
        return gw, ""
    except Exception as e:
        return None, str(e)


def _openclaw_local_actor() -> dict[str, str]:
    user = str(os.environ.get("USERNAME") or os.environ.get("USER") or "local").strip() or "local"
    host = str(os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or "localhost").strip() or "localhost"
    return {
        "platform": "openclaw",
        "user_id": f"local:{user}@{host}",
        "username": user,
        "display": f"{user}@{host}",
    }


def _format_openclaw_event(ev: dict[str, Any]) -> str:
    ts = str(ev.get("timestamp") or ev.get("ts") or "").strip()
    etype = str(ev.get("type") or "").strip()
    stage = str(ev.get("stage") or etype or "event").strip()
    level = str(ev.get("level") or "").strip()
    run_id = str(ev.get("run_id") or "").strip()
    msg = str(
        ev.get("message")
        or ev.get("cmd_str")
        or ev.get("summary")
        or ev.get("reason")
        or ""
    ).strip()
    approval_id = str(ev.get("id") or "").strip() if etype.startswith("approval_") else ""

    parts: list[str] = []
    if ts:
        parts.append(ts)
    parts.append(stage)
    if level:
        parts.append(level)
    if run_id:
        parts.append(f"run={run_id}")
    if approval_id:
        parts.append(f"id={approval_id}")
    head = " ".join(parts).strip()
    if msg:
        return f"{head} | {msg}" if head else msg
    return head or str(ev)


def _print_openclaw_events(events: list[Any]) -> int:
    shown = 0
    for raw in events:
        if not isinstance(raw, dict):
            continue
        shown += 1
        print(f"  {shown:02d}. {_format_openclaw_event(raw)}")
    return shown

def _maybe_bridge_to_sparrow(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    m = re.match(r"^(?:sparrow:|/sparrow)\s*(.+)$", t, flags=re.I)
    if m:
        prompt = (m.group(1) or "").strip()
        return _send_sparrow_bridge(prompt)
    m = re.search(r"\b(?:use|via|with|through|call(?:\s+upon)?)\s+(?:the\s+)?sparrow\b(?:\s+to)?\s*(.*)$", t, flags=re.I)
    if m:
        prompt = (m.group(1) or "").strip() or t
        return _send_sparrow_bridge(prompt)
    return False

def _hummingbird_session() -> None:
    print("Hummingbird active. Type 'exit' or /quit to leave.")
    cache: list[Path] = _list_projects()
    def _exec(cmd: str) -> bool:
        handled, new_cache = _handle_command(cmd, cache)
        cache[:] = new_cache
        return handled
    hb = HummingbirdController(PLUGINS, _exec, _core_commands_schema(), approval_mode="defer")
    while True:
        try:
            line = input("hummingbird> ").strip()
        except EOFError:
            print()
            break
        if not line:
            continue
        if line in {"exit", "quit", "/quit", "/exit"}:
            break
        mode = hb.handle(line)
        if mode == "classic":
            _classic_session()
            break

def _classic_session() -> None:
    print("Entering interactive session. Type /help for commands. Use /quit to exit.\n")
    cache: list[Path] = _list_projects()
    hb = HummingbirdController(PLUGINS, lambda c: _handle_command(c, cache)[0], _core_commands_schema(), approval_mode="inline")
    while True:
        print("(Type /help for commands)")
        print(">> What would you like me to do?")
        try:
            line = input("> ").strip()
        except EOFError:
            print()
            break
        if not line:
            continue
        if line in {"/quit", "/exit"}:
            break
        if not line.startswith("/") and bool(get_config_manager().config.behavior.hummingbird_default):
            hb.handle(line)
            continue
        # Try multi-action natural translation and slash commands
        if _process_actions(line, cache):
            continue

def core_commands_schema() -> list[str]:
    return _core_commands_schema()

def _process_actions(line: str, cache: list[Path] | None = None) -> bool:
    """Process a possibly multi-action line by splitting and running each as a command or natural action.
    Returns True if at least one action was handled.
    """
    if _maybe_bridge_to_sparrow(line):
        return True
    actions = _split_actions(line)
    if not actions:
        return False
    handled_any = False
    for act in actions:
        # Try slash/explicit commands first
        if act.startswith("/") and cache is not None:
            handled, cache = _handle_command(act, cache)
            handled_any = handled_any or handled
            continue
        # Natural translator
        if _handle_natural_command(act):
            handled_any = True
            continue
        # If it looks like a slash without cache context
        if act.startswith("/"):
            # Try with a throwaway cache
            _handle_command(act, []);
            handled_any = True
    # If nothing handled, try LLM-based translation for any intent (controller maps to commands)
    if not handled_any:
        try:
            allowed = _core_commands_schema() + PLUGINS.get_commands_schema()
            if allowed:
                print("🤖 Interpreting request via fast controller…")
                plan = translate_to_actions(line, allowed, PLUGINS.get_llm_context())
                did_any = False
                for cmd in plan[:5]:
                    if not cmd.strip():
                        continue
                    s = cmd if cmd.startswith("/") else "/" + cmd
                    if s.strip() == "/appgen":
                        s = f"/appgen {line.strip()}"
                    handled, _ = _handle_command(s, cache or [])
                    did_any = did_any or handled
                if did_any:
                    try:
                        print("✅ Executed actions via controller.")
                    except Exception:
                        pass
                    return True
                if _is_build_intent(line):
                    print("⚠️ Controller returned no actions. If you expect routing, configure the system_model and API key.")
        except Exception:
            pass
        # Controller returned nothing; provide guidance for app-gen intents
        if _is_build_intent(line):
            if _get_app_gen_plugin() is None:
                _app_gen_unavailable()
            else:
                print("Use /appgen PROMPT to generate an app/project.")
            return True
    return handled_any

def _is_control_intent(line: str) -> bool:
    """Heuristic: detect if the text expresses a system/control intent.
    Used as a last guard to avoid project generation for control requests.
    """
    t = (line or "").strip().lower()
    if not t:
        return False
    # Common control keywords (verbs and domains)
    verbs = {
        "open","show","list","focus","maximize","move","snap","pin","set","increase","decrease",
        "raise","lower","connect","disconnect","enable","disable","toggle","start","stop","kill",
        "mute","unmute","schedule","install","uninstall","remove","copy","screenshot","check","tail",
        "run","do","perform","create","make"
    }
    domains = {
        "window","windows","app","apps","browser","web","wifi","vpn","bluetooth","brightness","volume",
        "audio","speaker","headphones","sink","monitor","display","resolution","rotate","extend","mirror",
        "dnd","do not disturb","shortcut","shortcuts","email","mail","calendar","backup","logs","log",
        "ps","process","gui","dashboard","sysinfo","hardware","devices","usb","gpu","cpu","network",
        "wifi","vpn","calendar","screenshot","clipboard"
    }
    # If any domain appears, assume it's a control intent
    if any(k in t for k in domains):
        return True
    # If any control verb appears with a short phrase, likely a control intent
    if any(v in t for v in verbs) and len(t.split()) <= 6:
        return True
    return False

def _is_build_intent(line: str) -> bool:
    """Heuristic: detect if the text expresses an app/code generation intent."""
    t = (line or "").strip().lower()
    if not t:
        return False
    build_kw = {
        "build","make","create","generate","scaffold","starter","template","write code","code",
        "app","application","program","project","script","tool","game","website","webapp","cli",
    }
    return any(k in t for k in build_kw)

def _do_setup() -> None:
    print("Detecting tools…")
    nice: list[tuple[str,str]] = []
    for c in ("nmcli","wmctrl","gsettings","brightnessctl","pactl","amixer","gtk-launch","flatpak"):
        if not _have(c):
            nice.append((c, c))
    if nice:
        print("Missing optional tools:")
        for cmd, pkg in nice:
            print(f"  - {cmd} (install package: {pkg})")
    else:
        print("Looks good — common tools present.")
    print("\nHint Fedora: sudo dnf install -y wmctrl brightnessctl pavucontrol NetworkManager-wifi")
    print("Hint Ubuntu: sudo apt-get install -y wmctrl brightnessctl pulseaudio-utils network-manager")
    print("\nInside the orchestrator you can run:")
    print("  /tools scan    # detect missing capability deps")
    print("  /tools setup   # install baseline deps (controls, window, audio, bluetooth)")

def _openai_key_file() -> Path:
    return Path(os.path.expanduser("~/.config/ai_orchestrator/openai_api_key"))

def _openai_key_status() -> bool:
    try:
        from cloud_agent.cloud_client import _load_api_key
        _load_api_key()
        return True
    except Exception:
        return False

def _openai_key_set(key: str) -> None:
    p = _openai_key_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(key.strip(), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except Exception:
        pass
    print(f"Saved OpenAI API key to {p}")


def _remote_kill_switch_path() -> Path:
    return BASE_DIR / "runtime" / "remote_kill.switch"


def _remote_bridge_state_path() -> Path:
    return BASE_DIR / "runtime" / "bridge.json"


def _remote_quickstart_doc() -> Path:
    return BASE_DIR / "docs" / "remote_discord_openclaw" / "09_quickstart.md"


def _openclaw_runbook_doc() -> Path:
    return BASE_DIR / "docs" / "remote_discord_openclaw" / "11_openclaw_install_enable_runbook.md"


def _openclaw_state_path() -> Path:
    return BASE_DIR / "runtime" / "openclaw_setup.json"


def _now_utc_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _load_openclaw_state() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "engine_source": "",
        "engine_module": "",
        "engine_installed": False,
        "discord_installed": False,
        "profiles_installed": [],
        "last_install_at": "",
        "last_error": "",
    }
    path = _openclaw_state_path()
    try:
        if not path.exists():
            return dict(defaults)
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
        if not isinstance(data, dict):
            return dict(defaults)
        out = dict(defaults)
        out.update(data)
        if not isinstance(out.get("profiles_installed"), list):
            out["profiles_installed"] = []
        return out
    except Exception:
        return dict(defaults)


def _save_openclaw_state(state: dict[str, Any]) -> None:
    path = _openclaw_state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass
    except Exception:
        pass


def _normalize_openclaw_profile(raw: str) -> str:
    p = (raw or "").strip().lower()
    aliases = {
        "adapter": "adapter",
        "discord": "discord",
        "core": "core",
        "engine": "core",
        "all": "all",
        "full": "all",
    }
    return aliases.get(p, "")


def _openclaw_source_to_pip_target(spec: str) -> tuple[str, str]:
    raw = (spec or "").strip()
    if not raw:
        return "", ""
    low = raw.lower()
    if low.startswith("pip:"):
        target = raw[4:].strip()
        return target, f"pip:{target}"
    if low.startswith("git+"):
        return raw, raw
    if low.startswith("git:"):
        url = raw[4:].strip()
        if url.lower().startswith("git+"):
            return url, url
        return f"git+{url}", f"git:{url}"
    if low.startswith("https://") or low.startswith("http://"):
        return f"git+{raw}", f"git:{raw}"
    return raw, f"pip:{raw}"


def _module_available(mod_name: str) -> bool:
    name = (mod_name or "").strip()
    if not name:
        return False
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _openclaw_engine_detected(state: dict[str, Any]) -> bool:
    module_hint = str(state.get("engine_module") or "").strip()
    if module_hint and _module_available(module_hint):
        return True
    for guess in ("openclaw", "open_claw"):
        if _module_available(guess):
            return True
    if shutil.which("openclaw"):
        return True
    return False


def _openclaw_install_engine(source_spec: str, module_hint: str = "") -> tuple[bool, str]:
    pip_target, label = _openclaw_source_to_pip_target(source_spec)
    if not pip_target:
        return False, "OpenClaw engine source missing. Use /openclaw source set SPEC."
    print(f"Installing OpenClaw engine from {label} ...")
    res = run_cmd([sys.executable, "-m", "pip", "install", pip_target], mode="write")
    if int(res.get("rc", 1) or 1) != 0:
        stderr = (res.get("stderr") or "").strip()
        if stderr:
            return False, f"Engine install failed: {stderr}"
        return False, "Engine install failed."
    if module_hint and not _module_available(module_hint):
        return True, f"Engine installed (module '{module_hint}' not importable yet; verify package docs)."
    return True, "Engine install complete."


def _openclaw_install_discord() -> tuple[bool, str]:
    print("Installing Discord integration dependency (discord.py) ...")
    res = run_cmd([sys.executable, "-m", "pip", "install", "discord.py"], mode="write")
    if int(res.get("rc", 1) or 1) != 0:
        stderr = (res.get("stderr") or "").strip()
        if stderr:
            return False, f"Discord dependency install failed: {stderr}"
        return False, "Discord dependency install failed."
    return True, "Discord dependency install complete."


def _openclaw_configure_discord_runtime(start_now: bool, token: str, pair_ttl: int) -> tuple[bool, list[str]]:
    logs: list[str] = []
    ok = True
    try:
        _set_security_flag("remote_enabled", True)
        logs.append("remote_enabled => True")
    except Exception as e:
        ok = False
        logs.append(f"Failed to set remote_enabled: {e}")

    rc, out, err = _run_helper_script("scripts/bridge_service.py", ["start"])
    if out:
        logs.append(out)
    elif err:
        ok = False
        logs.append(f"Bridge start failed: {err}")
    elif rc != 0:
        ok = False
        logs.append("Bridge start failed.")

    tok = (token or "").strip()
    if tok:
        rc, out, err = _run_helper_script("scripts/discord_bot_service.py", ["token-set", tok])
        if out:
            logs.append(out)
        elif err:
            ok = False
            logs.append(f"Token set failed: {err}")
        elif rc != 0:
            ok = False
            logs.append("Token set failed.")

    if start_now:
        rc, out, err = _run_helper_script("scripts/discord_bot_service.py", ["start"])
        if out:
            logs.append(out)
        elif err:
            ok = False
            logs.append(f"Discord bot start failed: {err}")
        elif rc != 0:
            ok = False
            logs.append("Discord bot start failed.")

    if pair_ttl > 0:
        try:
            from integrations.discord_bot.state import create_pairing_code
            code = create_pairing_code(ttl_seconds=max(30, min(pair_ttl, 3600)))
            logs.append(f"Pairing code ({pair_ttl}s): {code}")
        except Exception as e:
            ok = False
            logs.append(f"Pairing code generation failed: {e}")
    return ok, logs


def _openclaw_install_profile(
    profile: str,
    *,
    source_spec: str = "",
    module_hint: str = "",
    include_discord: bool = False,
    configure_discord: bool = False,
    start_discord: bool = False,
    discord_token: str = "",
    pair_ttl: int = 0,
) -> tuple[bool, list[str]]:
    msgs: list[str] = []
    ok = True
    prof = _normalize_openclaw_profile(profile)
    if not prof:
        return False, ["Unknown profile. Use: adapter|core|discord|all"]

    state = _load_openclaw_state()
    _ensure_openclaw_scaffold()
    msgs.append("Adapter scaffold: ready")

    need_engine = prof in {"core", "all"}
    need_discord = prof in {"discord", "all"} or include_discord
    discord_ready = bool(_module_available("discord"))

    if need_engine:
        spec = (source_spec or str(state.get("engine_source") or "")).strip()
        if not spec:
            ok = False
            msgs.append("Engine source missing. Set it with /openclaw source set SPEC or pass source in /openclaw install.")
        else:
            engine_ok, engine_msg = _openclaw_install_engine(spec, module_hint=module_hint)
            msgs.append(engine_msg)
            if engine_ok:
                state["engine_source"] = spec
                if module_hint:
                    state["engine_module"] = module_hint
                state["engine_installed"] = bool(_openclaw_engine_detected(state))
            else:
                ok = False
                state["last_error"] = engine_msg

    if need_discord:
        disc_ok, disc_msg = _openclaw_install_discord()
        msgs.append(disc_msg)
        if disc_ok:
            state["discord_installed"] = _module_available("discord")
            discord_ready = bool(state["discord_installed"])
        else:
            ok = False
            state["last_error"] = disc_msg

    if configure_discord and need_discord and discord_ready:
        cfg_ok, cfg_msgs = _openclaw_configure_discord_runtime(
            start_now=start_discord,
            token=discord_token,
            pair_ttl=pair_ttl,
        )
        msgs.extend(cfg_msgs)
        if not cfg_ok:
            ok = False
    elif configure_discord and need_discord and not discord_ready:
        ok = False
        msgs.append("Skipped Discord runtime configuration because discord.py is not installed.")

    profs = {str(x).strip().lower() for x in (state.get("profiles_installed") or []) if str(x).strip()}
    profs.add(prof)
    state["profiles_installed"] = sorted(profs)
    state["last_install_at"] = _now_utc_iso()
    if ok:
        state["last_error"] = ""
    _save_openclaw_state(state)
    return ok, msgs


def _bridge_alive(url: str, token: str, timeout: float = 1.5) -> bool:
    base = (url or "").strip().rstrip("/")
    key = (token or "").strip()
    if not base or not key:
        return False
    try:
        req = Request(
            f"{base}/v1/status",
            method="GET",
            headers={"Authorization": f"Bearer {key}"},
        )
        with urlopen(req, timeout=timeout) as resp:
            return int(getattr(resp, "status", 0)) == 200
    except Exception:
        return False


def _load_bridge_state() -> tuple[str, str]:
    path = _remote_bridge_state_path()
    try:
        if not path.exists():
            return "", ""
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
        return str(data.get("url") or "").strip(), str(data.get("token") or "").strip()
    except Exception:
        return "", ""


def _remote_security_snapshot() -> dict[str, bool]:
    try:
        sec = get_config_manager().config.security
    except Exception:
        return {
            "remote_enabled": False,
            "remote_allow_install": False,
            "remote_allow_training": False,
            "remote_allow_plugin_admin": False,
            "remote_auto_approve": False,
        }
    return {
        "remote_enabled": bool(getattr(sec, "remote_enabled", False)),
        "remote_allow_install": bool(getattr(sec, "remote_allow_install", False)),
        "remote_allow_training": bool(getattr(sec, "remote_allow_training", False)),
        "remote_allow_plugin_admin": bool(getattr(sec, "remote_allow_plugin_admin", False)),
        "remote_auto_approve": bool(getattr(sec, "remote_auto_approve", False)),
    }


def _set_security_flag(name: str, val: bool) -> None:
    mgr = get_config_manager()
    cfg = mgr.config.to_dict() or {}
    sec = cfg.get("security") or {}
    sec[name] = bool(val)
    cfg["security"] = sec
    mgr.update_config(cfg)


def _run_helper_script(script_rel: str, args: list[str]) -> tuple[int, str, str]:
    script = BASE_DIR / script_rel
    cmd = [sys.executable, str(script), *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            check=False,
        )
        return int(proc.returncode or 0), (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)


def _ensure_openclaw_scaffold() -> Path:
    root = BASE_DIR / "integrations" / "openclaw_adapter"
    root.mkdir(parents=True, exist_ok=True)

    readme = root / "README.md"
    if not readme.exists():
        readme.write_text(
            "# OpenClaw Adapter (Planner-Only)\n\n"
            "This module is a local scaffold for a future OpenClaw adapter.\n\n"
            "Execution model:\n"
            "- OpenClaw plans.\n"
            "- Tool_Factory executes through the local bridge.\n"
            "- Approvals and audit stay in Tool_Factory.\n\n"
            "See docs: docs/remote_discord_openclaw/11_openclaw_install_enable_runbook.md\n",
            encoding="utf-8",
        )

    contract = root / "gateway_contract.json"
    if not contract.exists():
        contract.write_text(
            json.dumps(
                {
                    "name": "starky_gateway",
                    "version": "0.1.0",
                    "tools": [
                        {
                            "name": "starky.run",
                            "description": "Start a Tool_Factory run via local bridge",
                            "input": {"prompt": "string", "origin": "string", "actor": "object"},
                        },
                        {
                            "name": "starky.events",
                            "description": "Poll run events by run_id",
                            "input": {"run_id": "string", "since": "integer"},
                        },
                        {
                            "name": "starky.approve",
                            "description": "Resolve an approval request",
                            "input": {"id": "string", "allow": "boolean"},
                        },
                    ],
                },
                ensure_ascii=True,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    stub = root / "adapter_stub.py"
    if not stub.exists():
        stub.write_text(
            "from __future__ import annotations\n\n"
            "import json\n"
            "from pathlib import Path\n"
            "from typing import Any, Dict\n"
            "from urllib.parse import quote, urljoin\n"
            "from urllib.request import Request, urlopen\n\n"
            "BASE_DIR = Path(__file__).resolve().parents[2]\n"
            "BRIDGE_PATH = BASE_DIR / 'runtime' / 'bridge.json'\n\n"
            "class StarkyGateway:\n"
            "    def __init__(self, bridge_url: str, bridge_token: str, timeout: float = 20.0) -> None:\n"
            "        self.bridge_url = bridge_url.strip()\n"
            "        self.bridge_token = bridge_token.strip()\n\n"
            "        self.timeout = float(timeout or 20.0)\n"
            "        if not self.bridge_url or not self.bridge_token:\n"
            "            raise ValueError('Bridge URL/token missing.')\n\n"
            "    @classmethod\n"
            "    def from_bridge_file(cls, path: Path | None = None, timeout: float = 20.0) -> 'StarkyGateway':\n"
            "        p = path or BRIDGE_PATH\n"
            "        raw = json.loads(p.read_text(encoding='utf-8') or '{}') if p.exists() else {}\n"
            "        return cls(str(raw.get('url') or ''), str(raw.get('token') or ''), timeout=timeout)\n\n"
            "    def _request_json(self, method: str, path: str, payload: Dict[str, Any] | None = None) -> tuple[int, Dict[str, Any]]:\n"
            "        url = urljoin(self.bridge_url.rstrip('/') + '/', path.lstrip('/'))\n"
            "        headers = {'Authorization': f'Bearer {self.bridge_token}'}\n"
            "        data = None\n"
            "        if payload is not None:\n"
            "            headers['Content-Type'] = 'application/json'\n"
            "            data = json.dumps(payload).encode('utf-8')\n"
            "        req = Request(url=url, method=method.upper(), headers=headers, data=data)\n"
            "        with urlopen(req, timeout=self.timeout) as resp:\n"
            "            code = int(getattr(resp, 'status', 0))\n"
            "            body = resp.read().decode('utf-8', errors='replace')\n"
            "        obj = json.loads(body or '{}') if body else {}\n"
            "        if not isinstance(obj, dict):\n"
            "            obj = {'raw': body}\n"
            "        return code, obj\n\n"
            "    def status(self) -> Dict[str, Any]:\n"
            "        code, obj = self._request_json('GET', '/v1/status')\n"
            "        out = {'ok': code == 200, 'code': code, 'bridge_url': self.bridge_url}\n"
            "        out.update(obj)\n"
            "        return out\n\n"
            "    def run(self, prompt: str, origin: str = 'openclaw', actor: Dict[str, Any] | None = None) -> str:\n"
            "        payload = {\n"
            "            'prompt': str(prompt or '').strip(),\n"
            "            'context': '',\n"
            "            'options': {\n"
            "                'controller': 'hummingbird',\n"
            "                'ui_target': 'starky',\n"
            "                'ui_panel': 'auto',\n"
            "                'origin': str(origin or 'openclaw'),\n"
            "                'actor': actor or {'platform': 'openclaw'},\n"
            "            },\n"
            "        }\n"
            "        code, obj = self._request_json('POST', '/v1/run', payload)\n"
            "        rid = str(obj.get('run_id') or '').strip()\n"
            "        if code != 200 or not rid:\n"
            "            raise RuntimeError(f'run failed ({code}): {obj}')\n"
            "        return rid\n\n"
            "    def events(self, run_id: str, since: int = 0) -> Dict[str, Any]:\n"
            "        rid = quote(str(run_id or '').strip())\n"
            "        code, obj = self._request_json('GET', f'/v1/runs/{rid}/events?since={max(0, int(since or 0))}')\n"
            "        if code != 200:\n"
            "            raise RuntimeError(f'events failed ({code}): {obj}')\n"
            "        return obj\n\n"
            "    def approve(self, approval_id: str, allow: bool) -> bool:\n"
            "        code, obj = self._request_json('POST', '/v1/approve_decision', {'id': str(approval_id), 'allow': bool(allow)})\n"
            "        return code == 200 and bool(obj.get('ok'))\n",
            encoding="utf-8",
        )

    return root

def _agent_setup() -> None:
    print("Agent setup: enabling coworker features")
    sess = os.environ.get("XDG_SESSION_TYPE") or ("wayland" if os.environ.get("WAYLAND_DISPLAY") else "unknown")
    print(f"- OS: {sys.platform}")
    print(f"- Session: {sess}")
    # UI control permission (one-time prompt)
    try:
        mgr = get_config_manager()
        cfg = mgr.config.to_dict() or {}
    except Exception:
        cfg = {}
    sec = cfg.get("security") or {}
    if not sec.get("ui_control_prompted"):
        try:
            ans = input("Allow UI control (mouse/keyboard automation) on this machine? [y/N]: ").strip().lower()
        except EOFError:
            ans = ""
        allowed = ans in {"y", "yes"}
        sec["allow_ui_control"] = allowed
        sec["auto_arm_ui_control"] = allowed
        sec["ui_control_prompted"] = True
        cfg["security"] = sec
        try:
            mgr.update_config(cfg)
        except Exception:
            pass
        print("UI control enabled." if allowed else "UI control disabled.")
    else:
        print(f"- UI control allowed: {'yes' if sec.get('allow_ui_control') else 'no'}")
    # Enable key plugins
    try:
        PLUGINS.set_enabled("uicontrol", True)
        PLUGINS.set_enabled("installai", True)
        PLUGINS.set_enabled("tools", True)
    except Exception:
        pass
    # Install recommended deps
    try:
        ans = input("Install recommended dependencies now? (screen/window/ocr/audio) [y/N]: ").strip().lower()
    except EOFError:
        ans = ""
    if ans in {"y", "yes"}:
        for cap in ["screen", "window", "ocr", "ocr-langs", "audio", "bluetooth"]:
            _cap_install(cap)
            _cap_enable(cap, True)
        if str(sess).lower() == "wayland":
            _cap_install("wayland")
            _cap_enable("wayland", True)
            print("Wayland input notes: ydotool may require uinput access and a running ydotoold service.")
            print("See: sudo systemctl enable --now ydotoold  (or run ydotoold manually).")
        _handle_command("/plugins install uicontrol", [])
    # OpenAI key check
    if _openai_key_status():
        print("- OpenAI API key: configured")
    else:
        print("- OpenAI API key: missing")
        print("  Set it with: /openai-key set YOUR_KEY")
    # Email/keyring hint
    try:
        import keyring  # type: ignore
        _ = keyring.get_keyring()
        print("- keyring: available for email/calendar credentials")
    except Exception:
        print("- keyring: missing (install python keyring for email/calendar)")
    print("Agent setup complete.")

def agent_setup() -> None:
    _agent_setup()

def openai_key_status() -> bool:
    return _openai_key_status()

def openai_key_set(key: str) -> None:
    _openai_key_set(key)

def execute_command(line: str, cache: list[Path]) -> tuple[bool, list[Path]]:
    return _handle_command(line, cache)

def _do_wizard() -> None:
    print("Wizard: quick checks")
    print("- Wi‑Fi control:", "OK" if _have("nmcli") else "missing nmcli")
    print("- Window control:", "OK" if _have("wmctrl") else "missing wmctrl")
    print("- Brightness:", "OK" if _have("brightnessctl") else "missing brightnessctl")
    print("- Audio:", "OK" if (_have("pactl") or _have("amixer")) else "missing pactl/amixer")

def _do_sweep() -> None:
    print("System sweep:")
    print(f"- Platform: {sys.platform}")
    print(f"- Desktop: {os.environ.get('XDG_CURRENT_DESKTOP','')} {os.environ.get('DESKTOP_SESSION','')}")
    print(f"- Shell: {os.environ.get('SHELL','')}")
    print("- Tools:")
    for c in ("nmcli","wmctrl","gsettings","brightnessctl","pactl","amixer","gtk-launch","flatpak"):
        print(f"    {c:12}: {'yes' if _have(c) else 'no'}")

def _pop_flag(flag: str) -> bool:
    if flag in sys.argv:
        sys.argv.remove(flag)
        return True
    return False

def main() -> None:
    force_classic = _pop_flag("--classic")
    force_hb = _pop_flag("--hummingbird")
    force_sparrow = _pop_flag("--sparrow")
    if os.environ.get("AI_ORCH_CLASSIC") == "1":
        force_classic = True
    # If arguments provided or stdin piped, do one-shot
    if len(sys.argv) > 1 or not sys.stdin.isatty():
        user_prompt = read_user_prompt()
        if not user_prompt:
            print("No prompt provided. Exiting.")
            return
        # If a slash-command was provided in one-shot mode, dispatch it directly
        if user_prompt.lstrip().startswith("/"):
            try:
                ui_target = os.environ.get("ORCH_UI_TARGET", "").strip().lower()
                if ui_target == "starky" and user_prompt.lstrip().startswith("/appgen"):
                    print(f"[dispatch] starky-appgen: {user_prompt}")
                else:
                    print(f"[dispatch] one-shot command: {user_prompt}")
                handled, _ = _handle_command(user_prompt, [])
                if handled:
                    return
            except Exception:
                pass
        try:
            hb_default = bool(get_config_manager().config.behavior.hummingbird_default)
        except Exception:
            hb_default = False
        if force_classic:
            hb_default = False
        if force_hb:
            hb_default = True
        if force_sparrow:
            def _exec(cmd: str) -> bool:
                handled, _ = _handle_command(cmd, [])
                return handled
            sp = SparrowController(PLUGINS, _exec, _core_commands_schema())
            sp.handle(user_prompt)
            return
        if hb_default and not user_prompt.strip().startswith("/"):
            def _exec(cmd: str) -> bool:
                handled, _ = _handle_command(cmd, [])
                return handled
            hb = HummingbirdController(PLUGINS, _exec, _core_commands_schema())
            hb.handle(user_prompt)
            ui_target = os.environ.get("ORCH_UI_TARGET", "").strip().lower()
            wait_env = os.environ.get("ORCH_HB_WAIT", "").strip()
            if wait_env:
                try:
                    hb.wait_for_idle(timeout=float(wait_env))
                except Exception:
                    pass
            elif ui_target == "starky":
                hb.wait_for_idle(timeout=300.0)
            return
        # First: try to translate and execute as natural commands (including chains)
        if _process_actions(user_prompt):
            return
        # If it looks like a control request but wasn't recognized, do not generate an app
        if _is_control_intent(user_prompt) and not _is_build_intent(user_prompt):
            print("Unknown command. Type /help.")
            return
        # No auto-generation fallback; app-gen is a plugin command (/appgen)
        print("Unknown command. Type /help.")
        return

    # Interactive session
    try:
        hb_default = bool(get_config_manager().config.behavior.hummingbird_default)
    except Exception:
        hb_default = True
    if force_classic:
        hb_default = False
    if force_hb:
        hb_default = True
    if hb_default:
        _hummingbird_session()
        return
    print("Entering interactive session. Type /help for commands. Use /quit to exit.\n")
    cache: list[Path] = _list_projects()
    hb = HummingbirdController(PLUGINS, lambda c: _handle_command(c, cache)[0], _core_commands_schema())
    while True:
        print("(Type /help for commands)")
        print(">> What would you like me to do?")
        try:
            line = input("> ").strip()
        except EOFError:
            print()
            break
        if not line:
            continue
        if line in {"/quit", "/exit"}:
            break
        if not line.startswith("/") and bool(get_config_manager().config.behavior.hummingbird_default):
            hb.handle(line)
            continue
        # Try multi-action natural translation and slash commands
        if _process_actions(line, cache):
            continue
        # If it looks like a control request but wasn't recognized, do not generate an app
        if _is_control_intent(line) and not _is_build_intent(line):
            print("Unknown command. Type /help.")
            continue
        # No auto-generation fallback; app-gen is a plugin command (/appgen)
        print("Unknown command. Type /help.")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nAborted.")
        raise SystemExit(1)
