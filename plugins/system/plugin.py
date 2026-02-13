from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Tuple

PLUGIN_NAME = "system"
ABOUT = "System control commands (windows, audio, wifi, bluetooth, etc.)."


class SystemPlugin:
    name = "system"
    about = "System control commands (windows, audio, wifi, bluetooth, etc.)."

    def __init__(self, env: Dict[str, Any]) -> None:
        self.env = env
        self.run_cmd = env.get("run_cmd")
        self.spawn_cmd = env.get("spawn_cmd")
        self.LAST_WINDOWS: List[Dict[str, str]] = []

    # ----- helpers -----
    def _have(self, cmd: str) -> bool:
        return shutil.which(cmd) is not None

    # ----- Window management (wmctrl) -----
    def _collect_windows(self) -> List[Dict[str, str]]:
        if not self._have("wmctrl"):
            return []
        items: List[Dict[str, str]] = []
        try:
            res = self.run_cmd(["wmctrl", "-lx"], mode="read")
            out = res.get("stdout", "")
            for ln in out.splitlines():
                parts = ln.split(None, 4)
                if len(parts) < 5:
                    continue
                wid, desk, host, wmclass, title = parts
                items.append({"id": wid, "cls": wmclass, "title": title})
        except Exception:
            pass
        return items

    def _wm_list_windows(self) -> None:
        if not self._have("wmctrl"):
            print("wmctrl not installed.")
            return
        try:
            self.LAST_WINDOWS = self._collect_windows()
            if not self.LAST_WINDOWS:
                print("No windows found.")
                sess = os.environ.get("XDG_SESSION_TYPE", "").lower()
                if sess == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
                    print("Note: On Wayland, wmctrl may not see native Wayland windows.")
                return
            for i, w in enumerate(self.LAST_WINDOWS[:50], 1):
                print(f"  {i:2d}. {w['title']}    ({w['cls']})")
        except Exception as e:
            print(f"wmctrl failed: {e}")

    def _resolve_window_token(self, token: str) -> str | None:
        tok = token.strip()
        if tok.startswith('#'):
            tok = tok[1:]
        if tok.isdigit() and self.LAST_WINDOWS:
            idx = int(tok) - 1
            if 0 <= idx < len(self.LAST_WINDOWS):
                return self.LAST_WINDOWS[idx]['id']
        windows = self.LAST_WINDOWS or self._collect_windows()
        if not windows:
            return None
        low = tok.lower()
        best_id = None; best_score = -1
        for w in windows:
            title = (w.get('title') or '').lower()
            cls = (w.get('cls') or '').lower()
            score = 0
            if title == low or cls == low: score = 100
            elif title.startswith(low) or cls.startswith(low): score = 80
            elif low in title or low in cls: score = 60
            if score > best_score:
                best_score = score; best_id = w['id']
        return best_id

    def _wm_focus(self, name: str) -> None:
        if self._have("wmctrl"):
            try:
                wid = self._resolve_window_token(name)
                if wid:
                    rc = self.run_cmd(["wmctrl", "-ia", wid], mode="write", confirm=False).get("rc", 1)
                    if rc == 0:
                        print(f"Focused window: {name}"); return
                rc = self.run_cmd(["wmctrl", "-a", name], mode="write", confirm=False).get("rc", 1)
                print("Focused window: {name}" if rc == 0 else "Focus failed (window not found).")
                return
            except Exception:
                pass
        print("Focus failed (wmctrl not available or window not found).")

    def _wm_maximize(self, name: str) -> None:
        if self._have("wmctrl"):
            try:
                wid = self._resolve_window_token(name)
                if wid:
                    rc = self.run_cmd(["wmctrl", "-ir", wid, "-b", "add,maximized_vert,maximized_horz"], mode="write", confirm=False).get("rc", 1)
                    if rc == 0:
                        print(f"Maximized window: {name}"); return
                rc = self.run_cmd(["wmctrl","-r", name, "-b", "add,maximized_vert,maximized_horz"], mode="write", confirm=False).get("rc", 1)
                print("Maximized window: {name}" if rc == 0 else "Maximize failed (window not found).")
                return
            except Exception:
                pass
        print("Maximize failed (wmctrl not available or window not found).")

    def _wm_move_to_workspace(self, name: str, workspace: int) -> None:
        idx = max(0, workspace - 1)
        if self._have("wmctrl"):
            try:
                wid = self._resolve_window_token(name)
                if wid:
                    rc = self.run_cmd(["wmctrl", "-ir", wid, "-t", str(idx)], mode="write", confirm=False).get("rc", 1)
                    if rc == 0:
                        print(f"Moved '{name}' to workspace {workspace}"); return
                rc = self.run_cmd(["wmctrl","-r", name, "-t", str(idx)], mode="write", confirm=False).get("rc", 1)
                print(f"Moved '{name}' to workspace {workspace}" if rc == 0 else "Move failed (window not found).")
                return
            except Exception:
                pass
        print("Move failed (wmctrl not available or window not found).")

    # ----- DND -----
    def _dnd_set(self, on: bool) -> None:
        if self._have("gsettings"):
            try:
                self.run_cmd(["gsettings","set","org.gnome.desktop.notifications","show-banners", "false" if on else "true"], mode="write", confirm=False)
                print("DND:", "ON" if on else "OFF"); return
            except Exception:
                pass
        print("DND toggle not supported on this system (missing gsettings).")

    # ----- Wi-Fi -----
    def _wifi_radio(self, on: bool) -> None:
        if self._have("nmcli"):
            try:
                self.run_cmd(["nmcli","radio","wifi", "on" if on else "off"], mode="write", confirm=False)
                print("Wi‑Fi:", "ON" if on else "OFF"); return
            except Exception:
                pass
        print("Wi‑Fi control not available (missing nmcli).")

    def _wifi_list(self) -> None:
        if self._have("nmcli"):
            try:
                res = self.run_cmd(["nmcli","-t","-f","SSID,SIGNAL,SECURITY","dev","wifi"], mode="read")
                lines = [ln for ln in res.get("stdout", "").splitlines() if ln.strip()]
                print("Nearby Wi‑Fi networks:")
                for ln in lines[:30]:
                    print("  ", ln)
                return
            except Exception as e:
                print(f"wifi list failed: {e}")
                return
        print("Wi‑Fi list not available (missing nmcli).")

    def _wifi_connect(self, ssid: str, password: str | None) -> None:
        if self._have("nmcli"):
            try:
                cmd = ["nmcli","dev","wifi","connect", ssid]
                if password:
                    cmd += ["password", password]
                self.run_cmd(cmd, mode="write", confirm=False); return
            except Exception as e:
                print(f"wifi connect failed: {e}")
                return
        print("Wi‑Fi connect not available (missing nmcli).")

    # ----- Bluetooth -----
    def _btctl_lines(self, args: List[str]) -> List[str]:
        if not self._have("bluetoothctl"):
            print("Bluetooth not available (missing bluetoothctl).")
            return []
        try:
            res = self.run_cmd(["bluetoothctl", *args], mode="read")
            return [ln.strip() for ln in res.get("stdout", "").splitlines() if ln.strip()]
        except Exception:
            return []

    def _bluetooth_devices(self) -> List[Tuple[str,str]]:
        out: List[Tuple[str,str]] = []
        for ln in self._btctl_lines(["devices"]):
            parts = ln.split(None, 2)
            if len(parts) >= 3 and parts[0].lower() == "device":
                out.append((parts[1], parts[2]))
        return out

    def _bluetooth_print_devices(self) -> None:
        devs = self._bluetooth_devices()
        if not devs:
            print("No Bluetooth devices discovered (try pairing first).")
            return
        print("Bluetooth devices:")
        for mac, name in devs[:50]:
            print(f"  {mac}  {name}")

    def _resolve_bt_target(self, token: str) -> str | None:
        tok = token.strip().lower()
        if re.match(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$", tok):
            return token.strip()
        best = None; score = -1
        for mac, name in self._bluetooth_devices():
            nm = (name or "").lower(); sc = 0
            if nm == tok: sc = 100
            elif nm.startswith(tok): sc = 80
            elif tok in nm: sc = 60
            if sc > score: score = sc; best = mac
        return best

    def _bluetooth_power(self, on: bool) -> None:
        if not self._have("bluetoothctl"):
            print("Bluetooth not available (missing bluetoothctl).")
            return
        self.run_cmd(["bluetoothctl","power","on" if on else "off"], mode="write", confirm=False)
        print("Bluetooth:", "ON" if on else "OFF")

    def _bluetooth_connect(self, token: str) -> None:
        mac = self._resolve_bt_target(token)
        if not mac:
            print("Device not found."); return
        self.run_cmd(["bluetoothctl","connect", mac], mode="write", confirm=False)

    def _bluetooth_disconnect(self, token: str) -> None:
        mac = self._resolve_bt_target(token)
        if not mac:
            print("Device not found."); return
        self.run_cmd(["bluetoothctl","disconnect", mac], mode="write", confirm=False)

    # ----- Audio volume -----
    def _audio_volume_set(self, percent: int) -> None:
        p = max(0, min(100, int(percent)))
        if self._have("pactl"):
            self.run_cmd(["pactl","set-sink-volume","@DEFAULT_SINK@", f"{p}%"], mode="write", confirm=False)
        elif self._have("amixer"):
            self.run_cmd(["amixer","-D","pulse","sset","Master", f"{p}%"], mode="write", confirm=False)

    def _audio_volume_change(self, delta: int) -> None:
        d = int(delta); sign = "+" if d >= 0 else "-"; val = abs(d)
        if self._have("pactl"):
            self.run_cmd(["pactl","set-sink-volume","@DEFAULT_SINK@", f"{sign}{val}%"], mode="write", confirm=False)
        elif self._have("amixer"):
            self.run_cmd(["amixer","-D","pulse","sset","Master", f"{val}%{sign}"], mode="write", confirm=False)

    def _audio_mute(self, mute: bool) -> None:
        if self._have("pactl"):
            self.run_cmd(["pactl","set-sink-mute","@DEFAULT_SINK@", "1" if mute else "0"], mode="write", confirm=False)
        elif self._have("amixer"):
            self.run_cmd(["amixer","-D","pulse","sset","Master", "mute" if mute else "unmute"], mode="write", confirm=False)

    # ----- Displays -----
    def _xrandr_lines(self) -> List[str]:
        if not self._have("xrandr"):
            print("Display control not available (missing xrandr).")
            return []
        try:
            res = self.run_cmd(["xrandr"], mode="read")
            return res.get("stdout", "").splitlines()
        except Exception:
            return []

    def _list_displays(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        cur = None
        for ln in self._xrandr_lines():
            if not ln: continue
            if not ln.startswith(" "):
                parts = ln.split();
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

    def _print_displays(self) -> None:
        lst = self._list_displays()
        if not lst:
            print("No displays found or xrandr not available."); return
        print("Displays:")
        for d in lst:
            flag = "connected" if d["connected"] else "disconnected"
            print(f"  {d['name']}: {flag}  modes: {', '.join(d['modes'][:8])}")

    def _set_resolution(self, output: str, resolution: str) -> None:
        self.run_cmd(["xrandr","--output", output, "--mode", resolution], mode="write", confirm=False)
        print(f"Resolution set: {output} -> {resolution}")

    def _rotate_output(self, output: str, direction: str) -> None:
        direc = direction.lower()
        if direc in {"left","ccw"}: direc = "left"
        elif direc in {"right","cw"}: direc = "right"
        elif direc in {"inverted","flip"}: direc = "inverted"
        else: direc = "normal"
        self.run_cmd(["xrandr","--output", output, "--rotate", direc], mode="write", confirm=False)
        print(f"Rotated {output} -> {direc}")

    def _display_mirror(self) -> None:
        ds = [d for d in self._list_displays() if d.get("connected")]
        if len(ds) < 2:
            print("Need at least two connected displays."); return
        primary = ds[0]["name"]; other = ds[1]["name"]
        self.run_cmd(["xrandr","--output", other, "--same-as", primary, "--auto"], mode="write", confirm=False)
        print(f"Mirroring {other} to {primary}")

    def _display_extend(self, direction: str = "right") -> None:
        ds = [d for d in self._list_displays() if d.get("connected")]
        if len(ds) < 2:
            print("Need at least two connected displays."); return
        primary = ds[0]["name"]; other = ds[1]["name"]
        posflag = "--right-of" if direction.lower() != "left" else "--left-of"
        self.run_cmd(["xrandr","--output", other, posflag, primary, "--auto"], mode="write", confirm=False)
        print(f"Extended {other} {('to the right of' if posflag=='--right-of' else 'to the left of')} {primary}")

    # ----- plugin hooks -----
    def handle_command(self, line: str, cache: List[Path]) -> Tuple[bool, List[Path]]:
        if line == "/winlist":
            self._wm_list_windows(); return True, cache
        if line.startswith("/focus "):
            self._wm_focus(line.split(None,1)[1]); return True, cache
        if line.startswith("/max ") or line.lower().startswith("/winmax ") or line.lower().startswith("/maximize "):
            self._wm_maximize(line.split(None,1)[1]); return True, cache
        if line.startswith("/movews "):
            try:
                _, name, n = line.split(None,2)
                self._wm_move_to_workspace(name, int(n))
            except Exception:
                print("Usage: /movews NAME N")
            return True, cache
        if line == "/wifi on":
            self._wifi_radio(True); return True, cache
        if line == "/wifi off":
            self._wifi_radio(False); return True, cache
        if line == "/wifi list":
            self._wifi_list(); return True, cache
        if line.startswith("/wifi connect "):
            parts = line.split(); ssid = parts[2] if len(parts) >= 3 else ""; pwd = parts[3] if len(parts) >= 4 else None
            if ssid: self._wifi_connect(ssid, pwd)
            else: print("Usage: /wifi connect SSID [PASSWORD]")
            return True, cache
        if line == "/dnd on":
            self._dnd_set(True); return True, cache
        if line == "/dnd off":
            self._dnd_set(False); return True, cache
        if line.startswith("/brightness "):
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                self._set_brightness(int(parts[1])); return True, cache
            if len(parts) == 2 and parts[1].lower() == "up":
                self._change_brightness(+5); return True, cache
            if len(parts) == 2 and parts[1].lower() == "down":
                self._change_brightness(-5); return True, cache
            try:
                # support +N / -N deltas
                val = parts[1]
                if val.startswith('+') or val.startswith('-'):
                    self._change_brightness(int(val)); return True, cache
            except Exception:
                pass
            print("Usage: /brightness N | /brightness up | /brightness down | /brightness [+N|-N]")
            return True, cache
        if line in {"/bluetooth on", "/bt on"}:
            self._bluetooth_power(True); return True, cache
        if line in {"/bluetooth off", "/bt off"}:
            self._bluetooth_power(False); return True, cache
        return False, cache

    def handle_natural(self, text: str) -> bool:
        low = (text or "").strip().lower()
        # Normalize chatter and courtesies to improve matching
        try:
            def _strip_chatter(txt: str) -> str:
                t = txt.strip()
                leaders = [
                    r"^(hey|hi|hello|yo|hiya)[,!\s]+",
                    r"^(please|pls|plz)\s+",
                    r"^(can you|could you|would you|will you|may you|can u|could u|would u|i want you to|i'd like you to|i want to|i need you to)\s+",
                    r"^(you\s+should|you\s+can|you\s+must)\s+",
                    r"^(also|and\s+then|then|after\s+that)\s+",
                    r"^(ok(?:ay)?|alright|so)\s+",
                ]
                for pat in leaders:
                    t = re.sub(pat, "", t, flags=re.I).strip()
                t = re.sub(r"\bplease\b|\bpl[sz]\b", "", t, flags=re.I)
                t = re.sub(r"\bthanks?\b", "", t, flags=re.I)
                t = re.sub(r"\bthank you\b", "", t, flags=re.I)
                t = re.sub(r"\s+", " ", t).strip()
                return t
            low = _strip_chatter(low)
            # Minor typo normalization
            low = re.sub(r"\bt\b", "to", low)
        except Exception:
            pass
        # Windows
        if low in {"show windows","list windows","window list"}:
            self._wm_list_windows(); return True
        m = re.match(r"^focus\s+(.+)$", low)
        if m: self._wm_focus(m.group(1).strip()); return True
        m = re.match(r"^(?:maximize|maximise)\s+(.+)$", low)
        if m: self._wm_maximize(m.group(1).strip()); return True
        m = re.match(r"^move\s+(.+)\s+to\s+workspace\s+(\d+)$", low)
        if m: self._wm_move_to_workspace(m.group(1).strip(), int(m.group(2))); return True
        # DND
        if low in {"dnd on", "do not disturb on", "enable dnd","turn on dnd","turn on do not disturb","disable notifications"}: self._dnd_set(True); return True
        if low in {"dnd off", "do not disturb off", "disable dnd","turn off dnd","turn off do not disturb","enable notifications"}: self._dnd_set(False); return True
        # Wi‑Fi
        if low == "wifi on" or re.match(r"^(?:turn|switch|set)\s+wifi\s+on$", low): self._wifi_radio(True); return True
        if low == "wifi off" or re.match(r"^(?:turn|switch|set)\s+wifi\s+off$", low): self._wifi_radio(False); return True
        if low == "wifi list": self._wifi_list(); return True
        m = re.match(r"^wifi\s+connect\s+([^\s]+)(?:\s+(.+))?$", low)
        if m: self._wifi_connect(m.group(1), m.group(2)); return True
        m = re.match(r'^(?:connect|join)\s+wifi\s+(?:"([^"]+)"|\'([^\']+)\'|([^\s]+))(?:\s+(?:password|pass)\s+(?:"([^"]+)"|\'([^\']+)\'|([^\s]+)))?$', low)
        if m:
            ssid = m.group(1) or m.group(2) or m.group(3)
            pwd = m.group(4) or m.group(5) or m.group(6)
            self._wifi_connect(ssid, pwd); return True
        # Bluetooth
        if low in {"bluetooth on","enable bluetooth","turn on bluetooth"}: self._bluetooth_power(True); return True
        if low in {"bluetooth off","disable bluetooth","turn off bluetooth"}: self._bluetooth_power(False); return True
        if low in {"list bluetooth devices","show bluetooth devices","bluetooth devices"}: self._bluetooth_print_devices(); return True
        m = re.match(r"^(?:bluetooth\s+connect|connect\s+bluetooth)\s+(.+)$", low)
        if m: self._bluetooth_connect(m.group(1).strip()); return True
        m = re.match(r"^(?:bluetooth\s+disconnect|disconnect\s+bluetooth)\s+(.+)$", low)
        if m: self._bluetooth_disconnect(m.group(1).strip()); return True
        # Audio volume
        if re.match(r"^volume\s+up$", low): self._audio_volume_change(+5); return True
        if re.match(r"^volume\s+down$", low): self._audio_volume_change(-5); return True
        m = re.match(r"^volume\s+(\d{1,3})\s*(?:%|percent)?$", low)
        if m: self._audio_volume_set(int(m.group(1))); return True
        m = re.match(r"^(?:set\s+)?volume\s+to\s+(\d{1,3})\s*(?:%|percent)?$", low)
        if m: self._audio_volume_set(int(m.group(1))); return True
        m = re.match(r"^(?:increase|raise)\s+volume\s+(\d{1,2})\s*(?:%|percent)?$", low)
        if m: self._audio_volume_change(int(m.group(1))); return True
        m = re.match(r"^(?:decrease|lower|reduce)\s+volume\s+(\d{1,2})\s*(?:%|percent)?$", low)
        if m: self._audio_volume_change(-int(m.group(1))); return True
        if low == "mute": self._audio_mute(True); return True
        if low == "unmute": self._audio_mute(False); return True
        # Brightness
        m = re.match(r"^brightness\s+(\d{1,3})\s*(?:%|percent)?$", low)
        if m: self._set_brightness(int(m.group(1))); return True
        if re.match(r"^brightness\s+up$", low): self._change_brightness(+5); return True
        if re.match(r"^brightness\s+down$", low): self._change_brightness(-5); return True
        if re.match(r"^turn\s+(?:the\s+)?brightness\s+down$", low): self._change_brightness(-5); return True
        if re.match(r"^turn\s+(?:the\s+)?brightness\s+up$", low): self._change_brightness(+5); return True
        if re.match(r"^(?:lower|reduce)\s+brightness$", low): self._change_brightness(-5); return True
        if re.match(r"^(?:increase|raise)\s+brightness$", low): self._change_brightness(+5); return True
        if re.match(r"^(?:dim|darken)\s+(?:the\s+)?(?:screen|display)$", low): self._change_brightness(-5); return True
        if re.match(r"^(?:brighten)\s+(?:the\s+)?(?:screen|display)$", low): self._change_brightness(+5); return True
        # extra phrasings
        m = re.match(r"^turn\s+down\s+(?:the\s+|my\s+)?brightness\s+to\s+(\d{1,3})\s*(?:%|percent)?$", low)
        if m: self._set_brightness(int(m.group(1))); return True
        m = re.match(r"^turn\s+up\s+(?:the\s+|my\s+)?brightness\s+to\s+(\d{1,3})\s*(?:%|percent)?$", low)
        if m: self._set_brightness(int(m.group(1))); return True
        m = re.match(r"^turn\s+(?:the\s+|my\s+)?brightness\s+to\s+(\d{1,3})\s*(?:%|percent)?$", low)
        if m: self._set_brightness(int(m.group(1))); return True
        m = re.match(r"^turn\s+(up|down)\s+(?:my\s+)?brightness\s+by\s+(\d{1,2})\s*(?:%|percent)?$", low)
        if m:
            delta = int(m.group(2))
            self._change_brightness(delta if m.group(1)=="up" else -delta); return True
        m = re.match(r"^(?:set|adjust)\s+(?:the\s+|my\s+)?brightness\s+to\s+(\d{1,3})\s*(?:%|percent)?$", low)
        if m: self._set_brightness(int(m.group(1))); return True
        m = re.match(r"^(?:please\s+)?(?:can|could|would|will|may)\s+you\s+(?:set|turn)\s+(?:the\s+|my\s+)?brightness\s+to\s+(\d{1,3})\s*(?:%|percent)?$", low)
        if m: self._set_brightness(int(m.group(1))); return True
        m = re.match(r"^(?:set\s+)?brightness\s+to\s+(\d{1,3})\s*(?:%|percent)?$", low)
        if m: self._set_brightness(int(m.group(1))); return True
        m = re.match(r"^(?:increase|raise)\s+brightness\s+(\d{1,2})\s*(?:%|percent)?$", low)
        if m: self._change_brightness(int(m.group(1))); return True
        m = re.match(r"^(?:decrease|lower|reduce)\s+brightness\s+(\d{1,2})\s*(?:%|percent)?$", low)
        if m: self._change_brightness(-int(m.group(1))); return True
        # Displays
        if low in {"list displays","list monitors","show displays","show monitors"}: self._print_displays(); return True
        m = re.match(r"^set\s+resolution\s+(\d{3,4}x\d{3,4})\s+(?:on|for)\s+([A-Za-z0-9-_.:]+)$", low)
        if m: self._set_resolution(m.group(2), m.group(1)); return True
        m = re.match(r"^rotate\s+([A-Za-z0-9-_.:]+)\s+(left|right|normal|inverted|cw|ccw|flip)$", low)
        if m: self._rotate_output(m.group(1), m.group(2)); return True
        if low in {"mirror displays","mirror screens","enable mirroring"}: self._display_mirror(); return True
        m = re.match(r"^(?:extend|arrange)\s+(?:displays|screens)(?:\s+(left|right))?$", low)
        if m: self._display_extend(m.group(1) or "right"); return True
        return False

    def _set_brightness(self, percent: int) -> None:
        p = max(1, min(100, int(percent)))
        if self._have("brightnessctl"):
            self.run_cmd(["brightnessctl","set", f"{p}%"], mode="write", confirm=False)
        else:
            try:
                base = Path("/sys/class/backlight")
                for dev in base.iterdir():
                    maxv = int((dev/"max_brightness").read_text().strip())
                    val = int(maxv * (p/100.0))
                    (dev/"brightness").write_text(str(val))
                    break
            except Exception:
                pass

    def _change_brightness(self, delta: int) -> None:
        if self._have("brightnessctl"):
            sign = "+" if int(delta) >= 0 else "-"
            self.run_cmd(["brightnessctl","set", f"{abs(int(delta))}%{sign}"], mode="write", confirm=False)

    def print_help_topic(self, topic: str) -> bool:
        return False

    def print_extra_help(self) -> None:
        print("    /winlist                         List windows (wmctrl)")
        print("    /focus NAME|N                    Focus window")
        print("    /max NAME|N                      Maximize window  (aliases: /winmax, /maximize)")
        print("    /movews NAME N                   Move window to workspace N")
        print("    /dnd on|off                      Toggle Do Not Disturb")
        print("    /wifi on|off                     Toggle Wi‑Fi radio")
        print("    /wifi list                       List nearby Wi‑Fi networks")
        print("    /wifi connect SSID [PASSWORD]    Connect to Wi‑Fi")
        print("    /brightness N|up|down|+N|-N     Set or change screen brightness")
        print("    /bluetooth on|off                Toggle Bluetooth radio")

    def llm_context(self) -> str:
        return (
            "SystemPlugin: The host controls system operations (windows, Wi‑Fi, Bluetooth, audio, brightness, displays).\n"
            "Do not generate code to toggle OS state; the runtime will execute these securely via approvals.\n"
            "Focus your output on applications and project files; avoid shelling out for system control."
        )

    def commands_schema(self) -> list[str]:
        return [
            "/winlist",
            "/focus NAME|N",
            "/max NAME|N",
            "/movews NAME N",
            "/dnd on",
            "/dnd off",
            "/wifi on",
            "/wifi off",
            "/wifi list",
            "/wifi connect SSID [PASSWORD]",
            "/brightness N",
            "/brightness up",
            "/brightness down",
            "/brightness [+N|-N]",
            "/bluetooth on",
            "/bluetooth off",
        ]


def get_plugin(env: Dict[str, Any]) -> SystemPlugin:
    return SystemPlugin(env)
