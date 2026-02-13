from __future__ import annotations

import shutil
import sys
from typing import Any, Dict, List, Tuple

from config import get_config_manager

PLUGIN_NAME = "tools"
ABOUT = "Capability scanning and dependency installation helpers."


class ToolsPlugin:
    name = "tools"
    about = "Capability scanning and dependency installation helpers."

    # Capability registry duplicated from core to avoid circular imports
    CAPABILITIES: dict[str, dict[str, object]] = {
        "filesystem": {"pip": [], "sys": {}, "binaries": []},
        "terminal":   {"pip": [], "sys": {}, "binaries": []},
        "screen":     {"pip": ["mss", "pyautogui"], "sys": {}, "binaries": []},
        "window":     {"pip": [], "sys": {"dnf": ["xdotool", "wmctrl"], "apt": ["xdotool", "wmctrl"], "pacman": ["xdotool", "wmctrl"]}, "binaries": ["xdotool", "wmctrl"]},
        "ocr":        {"pip": ["pytesseract", "opencv-python"], "sys": {"dnf": ["tesseract"], "apt": ["tesseract-ocr"], "pacman": ["tesseract"]}, "binaries": ["tesseract"]},
        "audio":      {"pip": [], "sys": {"dnf": ["pavucontrol", "pulseaudio-utils"], "apt": ["pulseaudio-utils", "pavucontrol"], "pacman": ["pulseaudio", "pavucontrol"]}, "binaries": ["pactl"]},
        "bluetooth":  {"pip": [], "sys": {"dnf": ["bluez"], "apt": ["bluez"], "pacman": ["bluez"]}, "binaries": ["bluetoothctl"]},
        "devtools":   {"pip": [], "sys": {"dnf": ["gcc", "gcc-c++", "make", "cmake", "pkgconf-pkg-config", "python3-devel"], "apt": ["build-essential", "cmake", "pkg-config", "python3-dev"], "pacman": ["base-devel", "cmake", "pkgconf", "python"]}, "binaries": ["gcc", "make"]},
        "media":      {"pip": [], "sys": {"dnf": ["ffmpeg", "gstreamer1-plugins-base", "gstreamer1-plugins-good", "gstreamer1-plugins-bad-free"], "apt": ["ffmpeg", "gstreamer1.0-plugins-base", "gstreamer1.0-plugins-good", "gstreamer1.0-plugins-bad"], "pacman": ["ffmpeg", "gst-plugins-base", "gst-plugins-good", "gst-plugins-bad"]}, "binaries": ["ffmpeg"]},
        "ocr-langs":  {"pip": [], "sys": {"dnf": ["tesseract-langpack-eng"], "apt": ["tesseract-ocr-eng"], "pacman": ["tesseract-data", "tesseract-data-eng"]}, "binaries": []},
        "wayland":    {"pip": [], "sys": {"dnf": ["wl-clipboard", "grim", "slurp"], "apt": ["wl-clipboard", "grim", "slurp"], "pacman": ["wl-clipboard", "grim", "slurp"]}, "binaries": ["wl-copy", "grim", "slurp"]},
        "containers": {"pip": [], "sys": {"dnf": ["podman", "docker", "docker-compose"], "apt": ["podman", "docker.io", "docker-compose"], "pacman": ["podman", "docker", "docker-compose"]}, "binaries": ["podman", "docker"]},
        "controls":   {"pip": [], "sys": {"dnf": ["brightnessctl", "NetworkManager-wifi"], "apt": ["brightnessctl", "network-manager"], "pacman": ["brightnessctl", "networkmanager"]}, "binaries": ["brightnessctl", "nmcli"]},
    }

    def __init__(self, env: Dict[str, Any]) -> None:
        self.run_cmd = env.get("run_cmd")

    # ----- helpers -----
    def _pkg_manager(self) -> str | None:
        for name in ("dnf", "apt", "pacman"):
            if shutil.which(name):
                return name
        return None

    def _pip_installed(self, mod: str) -> bool:
        import importlib.util
        try:
            return importlib.util.find_spec(mod.split("==")[0].replace("-","_")) is not None
        except Exception:
            return False

    def _bin_present(self, name: str) -> bool:
        return shutil.which(name) is not None

    def _pip_install(self, pkgs: List[str]) -> None:
        if not pkgs:
            return
        self.run_cmd([sys.executable, "-m", "pip", "install", *pkgs], mode="write")

    def _sys_install(self, pkgs: List[str]) -> None:
        if not pkgs:
            return
        mgr = self._pkg_manager()
        if mgr == "dnf":
            self.run_cmd(["sudo", "dnf", "install", "-y", *pkgs], mode="write")
        elif mgr == "apt":
            self.run_cmd(["sudo", "apt", "update"], mode="write")
            self.run_cmd(["sudo", "apt", "install", "-y", *pkgs], mode="write")
        elif mgr == "pacman":
            self.run_cmd(["sudo", "pacman", "-S", "--noconfirm", *pkgs], mode="write")
        else:
            print("No supported system package manager detected (dnf/apt/pacman).")

    def _normalize_capability_name(self, name: str) -> str:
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

    def _cap_status(self, name: str) -> tuple[bool, List[str]]:
        spec = self.CAPABILITIES.get(name) or {}
        missing: List[str] = []
        for p in (spec.get("pip") or []):
            if not self._pip_installed(p):
                missing.append(f"pip:{p}")
        for b in (spec.get("binaries") or []):
            if not self._bin_present(b):
                missing.append(f"bin:{b}")
        return (len(missing) == 0, missing)

    def _cap_list(self) -> List[tuple[str, str]]:
        rows: List[tuple[str,str]] = []
        try:
            enabled = (get_config_manager().config.to_dict() or {}).get("capabilities", {}) or {}
        except Exception:
            enabled = {}
        for name, spec in self.CAPABILITIES.items():
            status = "enabled" if enabled.get(name) else "disabled"
            pip_ok = all(self._pip_installed(p) for p in (spec.get("pip") or []))
            bins = spec.get("binaries") or []
            bin_ok = all(self._bin_present(b) for b in bins)
            ready = "ready" if (pip_ok and bin_ok) or (not spec.get("pip") and not bins) else "missing deps"
            rows.append((name, f"{status}, {ready}"))
        return rows

    def _cap_missing(self, name: str) -> List[str]:
        spec = self.CAPABILITIES.get(name) or {}
        missing: List[str] = []
        for p in (spec.get("pip") or []):
            if not self._pip_installed(p):
                missing.append(p)
        for b in (spec.get("binaries") or []):
            if not self._bin_present(b):
                missing.append(b)
        return missing

    def _cap_enable(self, name: str, on: bool) -> None:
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

    def _cap_install(self, name: str) -> None:
        spec = self.CAPABILITIES.get(name)
        if not spec:
            print("Unknown capability. Use /tools list"); return
        sys_map = spec.get("sys") or {}
        mgr = self._pkg_manager()
        sys_pkgs = sys_map.get(mgr, []) if isinstance(sys_map, dict) else []
        if sys_pkgs:
            print(f"Installing system packages for {name}: {', '.join(sys_pkgs)}")
            self._sys_install(list(sys_pkgs))
        pip_pkgs = list(spec.get("pip") or [])
        if pip_pkgs:
            print(f"Installing Python packages for {name}: {', '.join(pip_pkgs)}")
            self._pip_install(pip_pkgs)
        print("Done. You can now /tools enable", name)

    # ----- plugin hooks -----
    def handle_command(self, line: str, cache: List[Any]) -> Tuple[bool, List[Any]]:
        if not line.startswith("/tools"):
            return False, cache
        parts = line.split()
        sub = parts[1] if len(parts) > 1 else "list"
        if sub == "list":
            rows = self._cap_list()
            print("Capabilities:")
            for n, st in rows:
                print(f"  {n:10} {st}")
            return True, cache
        if sub == "help" and len(parts) > 2:
            name = self._normalize_capability_name(parts[2])
            spec = self.CAPABILITIES.get(name)
            if not spec:
                print("Unknown capability. Use /tools list"); return True, cache
            ready, missing = self._cap_status(name)
            mgr = self._pkg_manager() or "<dnf|apt|pacman>"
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
            self._cap_enable(self._normalize_capability_name(parts[2]), True); return True, cache
        if sub == "disable" and len(parts) > 2:
            self._cap_enable(self._normalize_capability_name(parts[2]), False); return True, cache
        if sub == "install" and len(parts) > 2:
            self._cap_install(self._normalize_capability_name(parts[2])); return True, cache
        if sub == "scan":
            print("Scanning capabilities for missing deps…")
            any_missing = False
            for name in sorted(self.CAPABILITIES.keys()):
                miss = self._cap_missing(name)
                if miss:
                    any_missing = True
                    print(f"  {name:10} missing: {', '.join(miss)}")
                    print(f"    → Install: /tools install {name}")
            if not any_missing:
                print("All capabilities look ready.")
            return True, cache
        if sub == "setup":
            # Install recommended baseline for system control
            baseline = ["controls", "window", "audio", "bluetooth"]
            print("Installing baseline capabilities:", ", ".join(baseline))
            for n in baseline:
                self._cap_install(n)
            print("Done. You can re-run '/tools scan' to verify.")
            return True, cache
        if sub in {"install-missing", "install_missing"}:
            print("Installing missing deps for all capabilities…")
            any_missing = False
            for name in sorted(self.CAPABILITIES.keys()):
                miss = self._cap_missing(name)
                if miss:
                    any_missing = True
                    print(f"  {name:10} missing: {', '.join(miss)}")
                    self._cap_install(name)
            if not any_missing:
                print("All capabilities look ready.")
            return True, cache
        print("Usage: /tools list | /tools help NAME | /tools install NAME | /tools enable NAME | /tools disable NAME")
        return True, cache

    def handle_natural(self, text: str) -> bool:
        t = (text or "").strip().lower()
        import re
        m = re.match(r"^(enable|disable)\s+([A-Za-z0-9\- ]+)$", t)
        if m:
            self._cap_enable(self._normalize_capability_name(m.group(2)), m.group(1) == "enable"); return True
        m = re.match(r"^install\s+(ocr|window|screen|audio|bluetooth|devtools|media|ocr-langs|wayland|containers)$", t)
        if m:
            self._cap_install(self._normalize_capability_name(m.group(1))); return True
        return False

    def print_help_topic(self, topic: str) -> bool:
        return False

    def print_extra_help(self) -> None:
        caps = ", ".join(sorted(self.CAPABILITIES.keys()))
        print("    /tools list                        List capabilities and status")
        print(f"    /tools install NAME                Install deps (NAME one of: {caps})")
        print("    /tools enable NAME | /tools disable NAME")
        print("    /tools scan                        Detect and suggest missing deps")
        print("    /tools setup                       Install baseline system-control deps")
        print("    /tools install-missing             Install all missing deps")

    def llm_context(self) -> str:
        return (
            "ToolsPlugin: The host can install system and Python dependencies via secure approvals (/tools install NAME).\n"
            "Prefer declaring dependencies in requirements.txt/package.json; the runtime can resolve native deps."
        )

    def commands_schema(self) -> list[str]:
        caps = sorted(self.CAPABILITIES.keys())
        return [
            "/tools list",
            "/tools help NAME",
            "/tools install NAME  (NAME in: " + ", ".join(caps) + ")",
            "/tools enable NAME",
            "/tools disable NAME",
            "/tools scan",
            "/tools setup",
            "/tools install-missing",
        ]


def get_plugin(env: Dict[str, Any]) -> ToolsPlugin:
    return ToolsPlugin(env)
