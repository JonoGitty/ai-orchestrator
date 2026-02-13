from __future__ import annotations

import json
import os
import sys
import random
import re
import shlex
import shutil
import time
import subprocess
import select
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import get_config_manager
PLUGIN_NAME = "uicontrol"
ABOUT = "UI control: screenshots + mouse/keyboard actions (approval-gated)"


class UIControlPlugin:
    name = "uicontrol"
    about = "UI control: screenshots + mouse/keyboard actions (approval-gated)"

    def __init__(self, env: Dict[str, Any]) -> None:
        self.env = env
        self.BASE_DIR: Path = env.get("BASE_DIR") or Path(".")
        self.run_cmd = env.get("run_cmd")
        self._armed = False
        self._arm_code: Optional[str] = None
        self._arm_expires_at = 0.0
        self._next_shot_path: Optional[Path] = None
        self._current_command_line: Optional[str] = None
        self._ydotoold_started = False
        self._capture_blocked = False

    def _log_event(self, message: str) -> None:
        try:
            log_path = self.BASE_DIR / "artifacts" / "uicontrol" / "uicontrol.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().isoformat(timespec="seconds")
            with log_path.open("a", encoding="utf-8") as f:
                f.write(f"{ts} | {message}\n")
        except Exception:
            pass

    # ---- safety/arming ----
    def _is_arm_pending(self) -> bool:
        if not self._arm_code:
            return False
        if time.time() <= self._arm_expires_at:
            return True
        self._clear_arm_code()
        return False

    def _clear_arm_code(self) -> None:
        self._arm_code = None
        self._arm_expires_at = 0.0

    def _new_arm_code(self) -> str:
        code = f"{random.randint(0, 9999):04d}"
        self._arm_code = code
        self._arm_expires_at = time.time() + 60.0
        return code

    def _require_armed(self) -> bool:
        if not self._ui_control_allowed():
            print("uicontrol is disabled. Run /uicontrol allow to enable it.")
            if self._current_command_line:
                self._log_event(f"{self._current_command_line} | REFUSED: ui control disabled")
            return False
        try:
            cfg = get_config_manager().config.to_dict() or {}
            sec = cfg.get("security") or {}
            auto_arm = bool(sec.get("auto_arm_ui_control"))
        except Exception:
            auto_arm = False
        if auto_arm and not self._armed:
            self._armed = True
            print("uicontrol auto-armed.")
        if not self._armed:
            print("uicontrol is disarmed. Run /uicontrol arm to unlock actions.")
            if self._current_command_line:
                self._log_event(f"{self._current_command_line} | REFUSED: not armed")
            return False
        return True

    def _ui_control_allowed(self) -> bool:
        try:
            cfg = get_config_manager().config.to_dict() or {}
            sec = cfg.get("security") or {}
            return bool(sec.get("allow_ui_control"))
        except Exception:
            return False

    def _set_ui_control_allowed(self, allowed: bool, prompted: bool = True) -> None:
        try:
            mgr = get_config_manager()
            cfg = mgr.config.to_dict() or {}
            sec = cfg.get("security") or {}
            sec["allow_ui_control"] = bool(allowed)
            if allowed:
                sec["auto_arm_ui_control"] = True
            sec["ui_control_prompted"] = bool(prompted)
            cfg["security"] = sec
            mgr.update_config(cfg)
        except Exception:
            pass

    def _ensure_ui_consent(self) -> bool:
        try:
            cfg = get_config_manager().config.to_dict() or {}
        except Exception:
            cfg = {}
        sec = cfg.get("security") or {}
        allowed = bool(sec.get("allow_ui_control"))
        prompted = bool(sec.get("ui_control_prompted"))
        if allowed:
            return True
        if prompted:
            print("uicontrol is disabled. Run /uicontrol allow to enable it.")
            return False
        if not sys.stdin.isatty():
            print("uicontrol requires interactive consent before first use.")
            return False
        try:
            ans = input("Allow UI control (mouse/keyboard automation) on this machine? [y/N]: ").strip().lower()
        except EOFError:
            ans = ""
        allowed = ans in {"y", "yes"}
        self._set_ui_control_allowed(allowed, prompted=True)
        print("UI control enabled." if allowed else "UI control disabled.")
        return allowed

    # ---- dependency helpers ----
    def _session_info(self) -> Dict[str, Optional[str]]:
        session_type = os.environ.get("XDG_SESSION_TYPE")
        display = os.environ.get("DISPLAY")
        wayland_display = os.environ.get("WAYLAND_DISPLAY")
        if not session_type and wayland_display:
            session_type = "wayland"
        return {
            "session_type": session_type,
            "display": display,
            "wayland_display": wayland_display,
        }

    def _check_display_for_capture(self) -> bool:
        if os.name == "nt":
            return True
        info = self._session_info()
        if info.get("display") or info.get("wayland_display"):
            return True
        print("No DISPLAY/WAYLAND_DISPLAY detected. Screenshots may not work.")
        return False

    def _check_display_for_actions(self) -> bool:
        if os.name == "nt":
            return True
        info = self._session_info()
        session_type = (info.get("session_type") or "").lower()
        if session_type == "wayland" and shutil.which("ydotool"):
            return True
        if session_type == "wayland":
            print("Wayland session detected; pyautogui actions are often blocked.")
            print("Try: log into an Xorg session, or install ydotool for Wayland input.")
            return False
        if info.get("display"):
            return True
        print("No DISPLAY detected for X11 actions; refusing to act.")
        return False

    def _load_pyautogui(self):
        try:
            import pyautogui  # type: ignore
        except Exception as e:
            print(f"pyautogui unavailable: {e}")
            print("Install via /plugins install uicontrol or pip install pyautogui.")
            return None
        if not self._check_display_for_actions():
            return None
        try:
            pyautogui.FAILSAFE = True
        except Exception:
            pass
        return pyautogui

    def _load_mss(self):
        try:
            import mss  # type: ignore
            import mss.tools  # type: ignore
        except Exception:
            print("Missing mss. Install via /plugins install uicontrol or pip install mss.")
            return None
        if not self._check_display_for_capture():
            return None
        return mss

    def _use_grim(self) -> bool:
        info = self._session_info()
        session_type = (info.get("session_type") or "").lower()
        return session_type == "wayland" and shutil.which("grim") is not None

    def _use_ydotool(self) -> bool:
        info = self._session_info()
        session_type = (info.get("session_type") or "").lower()
        if session_type != "wayland" or shutil.which("ydotool") is None:
            return False
        return self._ensure_ydotoold()

    def _ydotool_key(self, key: str, down: bool) -> str:
        mapping = {
            "ctrl": 29,
            "shift": 42,
            "alt": 56,
            "enter": 28,
            "return": 28,
            "tab": 15,
            "esc": 1,
            "escape": 1,
            "s": 31,
            "w": 17,
            "c": 46,
            "v": 47,
            "a": 30,
        }
        code = mapping.get(key.lower())
        if code is None:
            raise KeyError(key)
        return f"{code}:{1 if down else 0}"

    def _ydotool_hotkey(self, keys: List[str]) -> bool:
        if not self._use_ydotool():
            return False
        mods = [k for k in keys if k.lower() in {"ctrl", "shift", "alt"}]
        main = [k for k in keys if k.lower() not in {"ctrl", "shift", "alt"}]
        seq: List[str] = []
        try:
            for m in mods:
                seq.append(self._ydotool_key(m, True))
            for k in main:
                seq.append(self._ydotool_key(k, True))
                seq.append(self._ydotool_key(k, False))
            for m in reversed(mods):
                seq.append(self._ydotool_key(m, False))
        except KeyError:
            return False
        try:
            subprocess.run(["ydotool", "key", *seq], check=True)
            return True
        except Exception:
            return False

    def _ydotool_type(self, text: str) -> bool:
        if not self._use_ydotool():
            return False
        try:
            subprocess.run(["ydotool", "type", text], check=True)
            return True
        except Exception:
            return False

    def _ydotool_socket_path(self) -> Path:
        uid = os.getuid()
        return Path(f"/run/user/{uid}/.ydotool_socket")

    def _ensure_ydotoold(self) -> bool:
        sock = self._ydotool_socket_path()
        if sock.exists():
            return True
        if self._ydotoold_started:
            return False
        try:
            subprocess.Popen(
                ["ydotoold"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self._ydotoold_started = True
        except Exception:
            return False
        deadline = time.time() + 2.0
        while time.time() < deadline:
            if sock.exists():
                return True
            time.sleep(0.1)
        return False

    def _use_wtype(self) -> bool:
        info = self._session_info()
        session_type = (info.get("session_type") or "").lower()
        return session_type == "wayland" and shutil.which("wtype") is not None

    def _check_tesseract(self) -> bool:
        if shutil.which("tesseract"):
            return True
        if self.run_cmd:
            try:
                self.run_cmd(["tesseract", "--version"], mode="read")
                return True
            except Exception:
                return False
        return False

    # ---- parsing helpers ----
    def _parse_region_args(
        self,
        args: List[str],
        allow_path: bool,
    ) -> Tuple[Optional[int], Optional[Tuple[int, int, int, int]], Optional[Path], bool, Optional[str]]:
        monitor: Optional[int] = None
        region: Optional[Tuple[int, int, int, int]] = None
        out_path: Optional[Path] = None
        as_json = False
        i = 0
        while i < len(args):
            if args[i] == "--monitor" and i + 1 < len(args):
                try:
                    monitor = int(args[i + 1])
                except Exception:
                    return None, None, None, "Invalid monitor value"
                i += 2
                continue
            if args[i] == "--region" and i + 4 < len(args):
                try:
                    x = int(args[i + 1])
                    y = int(args[i + 2])
                    w = int(args[i + 3])
                    h = int(args[i + 4])
                    region = (x, y, w, h)
                except Exception:
                    return None, None, None, "Invalid region values"
                i += 5
                continue
            if args[i] == "--path" and i + 1 < len(args):
                if not allow_path:
                    return None, None, None, False, "Option --path not supported here"
                out_path = Path(args[i + 1])
                i += 2
                continue
            if args[i] == "--json":
                as_json = True
                i += 1
                continue
            return None, None, None, False, f"Unknown option: {args[i]}"
        return monitor, region, out_path, as_json, None

    def _take_screenshot(
        self,
        monitor: Optional[int],
        region: Optional[Tuple[int, int, int, int]],
        log_command: Optional[str] = None,
    ) -> Optional[Dict[str, object]]:
        out_path = self._next_shot_path
        self._next_shot_path = None
        if out_path is None:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = self.BASE_DIR / "artifacts" / "uicontrol" / f"{ts}.png"
        if not out_path.is_absolute():
            out_path = self.BASE_DIR / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if self._capture_blocked:
            if self._try_alt_screenshot(out_path):
                self._capture_blocked = False
                return {"path": str(out_path), "width": 0, "height": 0, "monitor": monitor, "region": region}
            return None
        info = self._session_info()
        if (info.get("session_type") or "").lower() == "wayland":
            if self._try_portal_screenshot(out_path):
                return {"path": str(out_path), "width": 0, "height": 0, "monitor": monitor, "region": region}
            if self._try_portal_screenshot(out_path, interactive=True):
                return {"path": str(out_path), "width": 0, "height": 0, "monitor": monitor, "region": region}

        if self._use_grim():
            cmd = ["grim"]
            if region:
                x, y, w, h = region
                geom = f"{x},{y} {w}x{h}"
                cmd += ["-g", geom]
            cmd.append(str(out_path))
            try:
                subprocess.run(cmd, check=True)
            except Exception as e:
                print(f"grim failed: {e}")
                if self._try_gnome_screenshot(out_path) or self._try_alt_screenshot(out_path):
                    self._capture_blocked = False
                    return {"path": str(out_path), "width": 0, "height": 0, "monitor": monitor, "region": region}
                if (info.get("session_type") or "").lower() == "wayland":
                    self._capture_blocked = True
                return None
            width = height = 0
            try:
                from PIL import Image  # type: ignore
                with Image.open(out_path) as img:
                    width, height = img.size
            except Exception:
                pass
            info = {
                "path": str(out_path),
                "width": int(width),
                "height": int(height),
                "monitor": monitor,
                "region": region,
            }
            if log_command:
                self._log_event(f"{log_command} | path={info['path']} | monitor={monitor} | region={region}")
            return info
        if (info.get("session_type") or "").lower() == "wayland" and not shutil.which("grim"):
            print("grim not found; install grim for Wayland screenshots.")
            if self._try_alt_screenshot(out_path):
                self._capture_blocked = False
                return {"path": str(out_path), "width": 0, "height": 0, "monitor": monitor, "region": region}

        shot, mss = self._capture_screen(monitor, region)
        if shot is None or mss is None:
            return None
        try:
            mss.tools.to_png(shot.rgb, shot.size, output=str(out_path))
        except Exception as e:
            print(f"Save failed: {e}")
            return None
        width, height = shot.size
        info = {
            "path": str(out_path),
            "width": int(width),
            "height": int(height),
            "monitor": monitor,
            "region": region,
        }
        if log_command:
            self._log_event(f"{log_command} | path={info['path']} | monitor={monitor} | region={region}")
        return info

    def _try_gnome_screenshot(self, out_path: Path) -> bool:
        if not shutil.which("gnome-screenshot"):
            return False
        try:
            subprocess.run(["gnome-screenshot", "-f", str(out_path)], check=True)
            return True
        except Exception as e:
            print(f"gnome-screenshot failed: {e}")
            return False

    def _try_alt_screenshot(self, out_path: Path) -> bool:
        # Fallbacks for Wayland-friendly environments.
        info = self._session_info()
        if (info.get("session_type") or "").lower() == "wayland":
            if self._try_portal_screenshot(out_path):
                return True
            if self._try_portal_screenshot(out_path, interactive=True):
                return True
        if shutil.which("spectacle"):
            try:
                subprocess.run(["spectacle", "-b", "-n", "-o", str(out_path)], check=True)
                return True
            except Exception:
                pass
        if shutil.which("grimshot"):
            try:
                subprocess.run(["grimshot", "save", "screen", str(out_path)], check=True)
                return True
            except Exception:
                pass
        if (info.get("session_type") or "").lower() != "wayland" and shutil.which("import"):
            try:
                subprocess.run(["import", "-window", "root", str(out_path)], check=True)
                return True
            except Exception:
                pass
        return False

    def _try_portal_screenshot(self, out_path: Path, *, interactive: bool = False) -> bool:
        if not shutil.which("gdbus"):
            return False
        token = f"uicontrol{random.randint(1000, 9999)}"
        try:
            call = subprocess.run(
                [
                    "gdbus",
                    "call",
                    "--session",
                    "--dest",
                    "org.freedesktop.portal.Desktop",
                    "--object-path",
                    "/org/freedesktop/portal/desktop",
                    "--method",
                    "org.freedesktop.portal.Screenshot",
                    "",
                    f"{{'handle_token': <'{token}'>, 'interactive': <{str(interactive).lower()}>}}",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
        except Exception:
            return False
        m = re.search(r"'/org/freedesktop/portal/desktop/request/[^']+'", call.stdout or "")
        if not m:
            return False
        path = m.group(0).strip("'")
        try:
            proc = subprocess.Popen(
                [
                    "gdbus",
                    "monitor",
                    "--session",
                    "--dest",
                    "org.freedesktop.portal.Desktop",
                    "--object-path",
                    path,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
        except Exception:
            return False
        uri = ""
        deadline = time.time() + 10.0
        try:
            while time.time() < deadline and proc.stdout:
                ready, _, _ = select.select([proc.stdout], [], [], 0.2)
                if not ready:
                    continue
                line = proc.stdout.readline()
                if not line:
                    continue
                if "file://" in line:
                    match = re.search(r"file://[^'\"\\s]+", line)
                    if match:
                        uri = match.group(0)
                        break
        finally:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=1)
            except Exception:
                pass
        if not uri:
            return False
        parsed = urllib.parse.urlparse(uri)
        if not parsed.path:
            return False
        try:
            shutil.copy(parsed.path, out_path)
            return True
        except Exception:
            return False

    def _ocr_image(self, path: str) -> Dict[str, Optional[object]]:
        try:
            import pytesseract  # type: ignore
            from PIL import Image  # type: ignore
        except Exception:
            raise RuntimeError(
                "Missing pytesseract or Pillow. Install via /plugins install uicontrol or pip install pytesseract pillow."
            )
        if not self._check_tesseract():
            raise RuntimeError(
                "Tesseract not found. Install tesseract-ocr (apt) / tesseract (dnf/pacman)."
            )
        img = Image.open(path)
        text = pytesseract.image_to_string(img)
        return {"text": text, "confidence": None, "engine": "tesseract"}

    def _ocr_image_data(self, path: str) -> List[Dict[str, object]]:
        try:
            import pytesseract  # type: ignore
            from pytesseract import Output  # type: ignore
            from PIL import Image  # type: ignore
        except Exception:
            raise RuntimeError(
                "Missing pytesseract or Pillow. Install via /plugins install uicontrol or pip install pytesseract pillow."
            )
        if not self._check_tesseract():
            raise RuntimeError(
                "Tesseract not found. Install tesseract-ocr (apt) / tesseract (dnf/pacman)."
            )
        img = Image.open(path)
        data = pytesseract.image_to_data(img, output_type=Output.DICT)
        items: List[Dict[str, object]] = []
        n = len(data.get("text", []))
        for i in range(n):
            txt = (data["text"][i] or "").strip()
            if not txt:
                continue
            conf = data.get("conf", [None])[i]
            x = int(data["left"][i])
            y = int(data["top"][i])
            w = int(data["width"][i])
            h = int(data["height"][i])
            items.append({"text": txt, "x": x, "y": y, "w": w, "h": h, "conf": conf})
        return items

    def _ydotool_mousemove(self, x: int, y: int) -> bool:
        try:
            subprocess.run(["ydotool", "mousemove", "--absolute", str(x), str(y)], check=True)
            return True
        except Exception:
            return False

    def _ydotool_click(self, button: str, double: bool = False) -> bool:
        btn_map = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}
        code = btn_map.get(button, "0xC0")
        clicks = 2 if double else 1
        try:
            for _ in range(clicks):
                subprocess.run(["ydotool", "click", code], check=True)
            return True
        except Exception:
            return False

    def _ydotool_scroll(self, amount: int) -> bool:
        code = "0xC4" if amount > 0 else "0xC5"
        times = max(1, min(30, abs(amount)))
        try:
            for _ in range(times):
                subprocess.run(["ydotool", "click", code], check=True)
            return True
        except Exception:
            return False

    def _click_at(self, x: int, y: int, *, button: str = "left", double: bool = False) -> bool:
        if self._use_ydotool():
            if not self._ydotool_mousemove(x, y):
                return False
            return self._ydotool_click(button, double=double)
        pyautogui = self._load_pyautogui()
        if not pyautogui:
            return False
        try:
            pyautogui.moveTo(x, y)
            pyautogui.click(button=button, clicks=2 if double else 1)
            return True
        except Exception:
            return False

    def _capture_screen(self, monitor: Optional[int], region: Optional[Tuple[int, int, int, int]]):
        mss = self._load_mss()
        if not mss:
            return None, None
        try:
            with mss.mss() as sct:
                if region:
                    area = {"left": region[0], "top": region[1], "width": region[2], "height": region[3]}
                elif monitor is not None:
                    if monitor < 0 or monitor >= len(sct.monitors):
                        print("Monitor index out of range.")
                        return None, None
                    area = sct.monitors[monitor]
                else:
                    area = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                shot = sct.grab(area)
            return shot, mss
        except Exception as e:
            print(f"Screenshot failed: {e}")
            return None, None

    # ---- commands ----
    def handle_command(self, line: str, cache: List[Any]) -> Tuple[bool, List[Any]]:
        if not line.startswith("/uicontrol"):
            return False, cache
        self._current_command_line = line
        try:
            parts = shlex.split(line)
        except Exception:
            print("Invalid command syntax.")
            return True, cache
        sub = parts[1] if len(parts) > 1 else "help"
        args = parts[2:]

        if sub == "help":
            self._print_help()
            return True, cache
        if sub == "status":
            self._print_status()
            return True, cache
        if sub == "arm":
            return True, self._handle_arm(args, cache)
        if sub == "allow":
            self._set_ui_control_allowed(True, prompted=True)
            print("uicontrol enabled.")
            return True, cache
        if sub in {"deny", "disable"}:
            self._armed = False
            self._clear_arm_code()
            self._set_ui_control_allowed(False, prompted=True)
            print("uicontrol disabled.")
            return True, cache
        if sub == "autoarm":
            if not args or args[0] not in {"on", "off"}:
                print("Usage: /uicontrol autoarm on|off")
                return True, cache
            try:
                mgr = get_config_manager()
                cfg = mgr.config.to_dict() or {}
                sec = cfg.get("security") or {}
                sec["auto_arm_ui_control"] = (args[0] == "on")
                cfg["security"] = sec
                mgr.update_config(cfg)
                print(f"uicontrol auto-arm: {args[0]}")
            except Exception as e:
                print(f"autoarm failed: {e}")
            return True, cache
        if sub == "disarm":
            self._armed = False
            self._clear_arm_code()
            print("uicontrol disarmed.")
            return True, cache
        if sub == "shot":
            self._handle_shot(args)
            return True, cache
        if sub == "ocr":
            self._handle_ocr(args)
            return True, cache
        if sub == "find":
            self._handle_find(args)
            return True, cache
        if sub == "click-text":
            self._handle_click_text(args)
            return True, cache
        if sub == "move":
            self._handle_move(args)
            return True, cache
        if sub == "click":
            self._handle_click(args)
            return True, cache
        if sub == "scroll":
            self._handle_scroll(args)
            return True, cache
        if sub == "type":
            self._handle_type(args)
            return True, cache
        if sub == "hotkey":
            self._handle_hotkey(args)
            return True, cache
        if sub == "drag":
            self._handle_drag(args)
            return True, cache
        if sub == "safe-click":
            self._handle_safe_click(args)
            return True, cache
        if sub == "macro":
            self._handle_macro(args)
            return True, cache

        print("Unknown uicontrol command. Use /uicontrol help")
        return True, cache

    def _handle_arm(self, args: List[str], cache: List[Any]) -> List[Any]:
        if not self._ensure_ui_consent():
            return cache
        if self._armed and not args:
            print("uicontrol already armed.")
            return cache
        if not args:
            code = self._new_arm_code()
            print(f"Arming requires confirmation. Run: /uicontrol arm {code} (expires in 60s)")
            return cache
        if "--force" in args:
            self._armed = True
            self._clear_arm_code()
            print("uicontrol armed (forced).")
            return cache
        code = args[0]
        if not self._is_arm_pending():
            print("No active arm code. Run /uicontrol arm to generate a new code.")
            return cache
        if code != self._arm_code:
            print("Invalid arm code.")
            return cache
        self._armed = True
        self._clear_arm_code()
        print("uicontrol armed.")
        return cache

    def _handle_shot(self, args: List[str]) -> None:
        monitor, region, out_path, as_json, err = self._parse_region_args(args, allow_path=True)
        if err:
            print(f"shot error: {err}")
            return
        self._next_shot_path = out_path
        info = self._take_screenshot(monitor, region, log_command=(self._current_command_line or "/uicontrol shot"))
        if not info:
            return
        if as_json:
            print(json.dumps(info, ensure_ascii=True))
        else:
            print(str(info["path"]))

    def _handle_ocr(self, args: List[str]) -> None:
        monitor, region, _, as_json, err = self._parse_region_args(args, allow_path=False)
        if err:
            print(f"ocr error: {err}")
            return
        try:
            info = self._take_screenshot(monitor, region)
            if not info:
                return
            result = self._ocr_image(str(info["path"]))
            if as_json:
                print(json.dumps(result, ensure_ascii=True))
            else:
                print(result.get("text") or "")
        except RuntimeError as e:
            print(str(e))
        except Exception as e:
            print(f"OCR failed: {e}")

    def _handle_find(self, args: List[str]) -> None:
        as_json = "--json" in args
        text_parts = [a for a in args if a != "--json"]
        if not text_parts:
            print("Usage: /uicontrol find TEXT [--json]")
            return
        query = " ".join(text_parts).strip()
        info = self._take_screenshot(None, None, log_command=(self._current_command_line or "/uicontrol find"))
        if not info:
            return
        try:
            items = self._ocr_image_data(info["path"])
        except Exception as e:
            print(str(e))
            return
        matches: List[Dict[str, object]] = []
        qlow = query.lower()
        for it in items:
            txt = str(it.get("text") or "")
            if qlow in txt.lower():
                x = int(it["x"])
                y = int(it["y"])
                w = int(it["w"])
                h = int(it["h"])
                matches.append(
                    {
                        "text": txt,
                        "x": x,
                        "y": y,
                        "w": w,
                        "h": h,
                        "cx": int(x + w / 2),
                        "cy": int(y + h / 2),
                    }
                )
        if as_json:
            print(json.dumps({"query": query, "matches": matches}, ensure_ascii=True))
        else:
            if not matches:
                print("No matches.")
            else:
                m = matches[0]
                print(f"{m['text']} @ {m['cx']},{m['cy']}")

    def _handle_click_text(self, args: List[str]) -> None:
        if not self._require_armed():
            return
        text_parts = [a for a in args if a != "--json"]
        if not text_parts:
            print("Usage: /uicontrol click-text TEXT")
            return
        query = " ".join(text_parts).strip()
        info = self._take_screenshot(None, None, log_command=(self._current_command_line or "/uicontrol click-text"))
        if not info:
            return
        try:
            items = self._ocr_image_data(info["path"])
        except Exception as e:
            print(str(e))
            return
        qlow = query.lower()
        for it in items:
            txt = str(it.get("text") or "")
            if qlow in txt.lower():
                x = int(it["x"])
                y = int(it["y"])
                w = int(it["w"])
                h = int(it["h"])
                cx = int(x + w / 2)
                cy = int(y + h / 2)
                if self._click_at(cx, cy, button="left", double=False):
                    return
                print("Click failed.")
                return
        print("No matching text found.")

    def _handle_move(self, args: List[str]) -> None:
        if not args:
            print("Usage: /uicontrol move X Y [--dry-run]")
            return
        dry_run = "--dry-run" in args
        args = [a for a in args if a != "--dry-run"]
        if len(args) != 2:
            print("Usage: /uicontrol move X Y [--dry-run]")
            return
        try:
            x = int(args[0]); y = int(args[1])
        except Exception:
            print("Invalid coordinates.")
            return
        if dry_run:
            print(f"Dry-run: would move to ({x}, {y})")
            return
        if not self._require_armed():
            return
        if self._use_ydotool():
            if not self._ydotool_mousemove(x, y):
                print("Move failed (ydotool).")
            return
        pyautogui = self._load_pyautogui()
        if not pyautogui:
            return
        try:
            pyautogui.moveTo(x, y)
        except Exception as e:
            print(f"Move failed: {e}")

    def _handle_click(self, args: List[str]) -> None:
        if not self._require_armed():
            return
        button = "left"
        clicks = 1
        for a in args:
            if a in {"left", "right", "middle"}:
                button = a
            elif a == "--double":
                clicks = 2
            else:
                print("Usage: /uicontrol click [left|right|middle] [--double]")
                return
        if self._use_ydotool():
            if not self._ydotool_click(button, double=(clicks == 2)):
                print("Click failed (ydotool).")
            return
        pyautogui = self._load_pyautogui()
        if not pyautogui:
            return
        try:
            pyautogui.click(button=button, clicks=clicks)
        except Exception as e:
            print(f"Click failed: {e}")

    def _handle_scroll(self, args: List[str]) -> None:
        if len(args) != 1:
            print("Usage: /uicontrol scroll AMOUNT")
            return
        if not self._require_armed():
            return
        try:
            amount = int(args[0])
        except Exception:
            print("Invalid scroll amount.")
            return
        if self._use_ydotool():
            if not self._ydotool_scroll(amount):
                print("Scroll failed (ydotool).")
            return
        pyautogui = self._load_pyautogui()
        if not pyautogui:
            return
        try:
            pyautogui.scroll(amount)
        except Exception as e:
            print(f"Scroll failed: {e}")

    def _handle_type(self, args: List[str]) -> None:
        if not args:
            print("Usage: /uicontrol type \"TEXT\"")
            return
        if not self._require_armed():
            return
        text = " ".join(args)
        if not self._type_text(text):
            print("Type failed.")

    def _type_text(self, text: str) -> bool:
        if self._use_wtype():
            try:
                subprocess.run(["wtype", text], check=True)
                return True
            except Exception:
                return False
        if self._ydotool_type(text):
            return True
        pyautogui = self._load_pyautogui()
        if not pyautogui:
            return False
        try:
            pyautogui.write(text, interval=0.01)
            return True
        except Exception:
            return False

    def _handle_hotkey(self, args: List[str]) -> None:
        if len(args) != 1:
            print("Usage: /uicontrol hotkey ctrl+shift+t")
            return
        if not self._require_armed():
            return
        keys = [k.strip().lower() for k in args[0].split("+") if k.strip()]
        if not keys:
            print("No hotkey provided.")
            return
        if self._use_wtype():
            mods = []
            main_keys = []
            for k in keys:
                if k in {"ctrl", "control", "shift", "alt", "super", "meta", "win"}:
                    mods.append("ctrl" if k in {"ctrl", "control"} else k)
                else:
                    main_keys.append("return" if k == "enter" else k)
            if not main_keys:
                main_keys = [""]
            cmd = ["wtype"]
            for m in mods:
                cmd += ["-M", m]
            for k in main_keys:
                if k:
                    cmd += ["-k", k]
            for m in reversed(mods):
                cmd += ["-m", m]
            try:
                subprocess.run(cmd, check=True)
                return
            except Exception as e:
                print(f"Hotkey failed (wtype): {e}")
        if self._ydotool_hotkey(keys):
            return
        pyautogui = self._load_pyautogui()
        if not pyautogui:
            print("Hotkey failed (no backend for this session).")
            return
        try:
            pyautogui.hotkey(*keys)
        except Exception as e:
            print(f"Hotkey failed: {e}")

    def _handle_drag(self, args: List[str]) -> None:
        if len(args) != 4:
            print("Usage: /uicontrol drag X1 Y1 X2 Y2")
            return
        if not self._require_armed():
            return
        try:
            x1 = int(args[0]); y1 = int(args[1]); x2 = int(args[2]); y2 = int(args[3])
        except Exception:
            print("Invalid drag coordinates.")
            return
        if self._use_ydotool():
            if not self._ydotool_mousemove(x1, y1):
                print("Drag failed (ydotool move).")
                return
            time.sleep(0.05)
            if not self._ydotool_click("left", double=False):
                print("Drag failed (ydotool click).")
                return
            time.sleep(0.05)
            if not self._ydotool_mousemove(x2, y2):
                print("Drag failed (ydotool move).")
                return
            return
        pyautogui = self._load_pyautogui()
        if not pyautogui:
            return
        try:
            pyautogui.moveTo(x1, y1)
            pyautogui.dragTo(x2, y2, duration=0.2, button="left")
        except Exception as e:
            print(f"Drag failed: {e}")

    def _handle_safe_click(self, args: List[str]) -> None:
        if len(args) != 2:
            print("Usage: /uicontrol safe-click X Y")
            return
        if not self._require_armed():
            return
        try:
            x = int(args[0]); y = int(args[1])
        except Exception:
            print("Invalid coordinates.")
            return
        if self._use_ydotool():
            if not self._click_at(x, y, button="left", double=False):
                print("Safe-click failed (ydotool).")
            return
        pyautogui = self._load_pyautogui()
        if not pyautogui:
            return
        try:
            width, height = pyautogui.size()
            if x < 0 or y < 0 or x >= width or y >= height:
                print("safe-click blocked: coordinates out of bounds.")
                return
            pyautogui.moveTo(x, y)
            pyautogui.click(button="left", clicks=1)
        except Exception as e:
            print(f"Safe-click failed: {e}")

    def _handle_macro(self, args: List[str]) -> None:
        if not args:
            print("Usage: /uicontrol macro focus-browser | paste TEXT | click-center")
            return
        name = args[0]
        rest = args[1:]
        if name == "focus-browser":
            self._macro_focus_browser()
            return
        if name == "paste":
            if not rest:
                print("Usage: /uicontrol macro paste TEXT")
                return
            text = " ".join(rest)
            self._macro_paste(text)
            return
        if name == "click-center":
            self._macro_click_center()
            return
        print("Unknown macro. Use /uicontrol help")

    def _macro_focus_browser(self) -> None:
        if not shutil.which("wmctrl"):
            print("wmctrl not installed. Add to plugins/uicontrol/plugin.json sys.dnf: [\"wmctrl\"]")
            return
        if not self.run_cmd:
            print("run_cmd not available; cannot focus browser window.")
            return
        targets = ["Firefox", "Google Chrome", "Chromium"]
        for name in targets:
            try:
                self.run_cmd(["wmctrl", "-a", name], mode="read")
                return
            except Exception:
                continue
        print("No matching browser window found.")

    def _macro_paste(self, text: str) -> None:
        if not self._require_armed():
            return
        pyautogui = self._load_pyautogui()
        if not pyautogui:
            return
        try:
            import pyperclip  # type: ignore
        except Exception:
            print("pyperclip not installed; falling back to typing.")
            self._type_text(text)
            return
        try:
            pyperclip.copy(text)
            if os.name == "darwin":
                pyautogui.hotkey("command", "v")
            else:
                pyautogui.hotkey("ctrl", "v")
        except Exception as e:
            print(f"Paste failed; falling back to typing. Error: {e}")
            self._type_text(text)

    def _macro_click_center(self) -> None:
        if not self._require_armed():
            return
        mss = self._load_mss()
        if not mss:
            return
        pyautogui = self._load_pyautogui()
        if not pyautogui:
            return
        try:
            with mss.mss() as sct:
                primary = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                x = int(primary["left"] + primary["width"] / 2)
                y = int(primary["top"] + primary["height"] / 2)
        except Exception as e:
            print(f"Click-center failed: {e}")
            return
        for i in range(3, 0, -1):
            print(f"Clicking center in {i}...")
            time.sleep(1)
        try:
            pyautogui.moveTo(x, y)
            pyautogui.click(button="left", clicks=1)
        except Exception as e:
            print(f"Click-center failed: {e}")

    # ---- help/contexts ----
    def _print_help(self) -> None:
        print("uicontrol — screenshot + UI actions (approval-gated):")
        print("  /uicontrol help")
        print("  /uicontrol arm [--force] | /uicontrol arm CODE")
        print("  /uicontrol allow | /uicontrol deny")
        print("  /uicontrol disarm")
        print("  /uicontrol status")
        print("  /uicontrol shot [--monitor N] [--region x y w h] [--path PATH] [--json]")
        print("  /uicontrol ocr [--monitor N] [--region x y w h] [--json]")
        print("  /uicontrol find TEXT [--json]")
        print("  /uicontrol move X Y [--dry-run]")
        print("  /uicontrol click [left|right|middle] [--double]")
        print("  /uicontrol click-text TEXT")
        print("  /uicontrol scroll AMOUNT")
        print("  /uicontrol type \"TEXT\"")
        print("  /uicontrol hotkey ctrl+shift+t")
        print("  /uicontrol drag X1 Y1 X2 Y2")
        print("  /uicontrol safe-click X Y")
        print("  /uicontrol macro focus-browser")
        print("  /uicontrol macro paste TEXT")
        print("  /uicontrol macro click-center")

    def _print_status(self) -> None:
        armed = "yes" if self._armed else "no"
        print(f"uicontrol armed: {armed}")
        allowed = "yes" if self._ui_control_allowed() else "no"
        print(f"uicontrol allowed: {allowed}")
        try:
            cfg = get_config_manager().config.to_dict() or {}
            sec = cfg.get("security") or {}
            auto_arm = "yes" if sec.get("auto_arm_ui_control") else "no"
            print(f"uicontrol auto-arm: {auto_arm}")
        except Exception:
            pass
        if self._is_arm_pending():
            remaining = int(self._arm_expires_at - time.time())
            print(f"Pending arm code expires in {max(0, remaining)}s")
        xdotool = "present" if shutil.which("xdotool") else "missing"
        wmctrl = "present" if shutil.which("wmctrl") else "missing"
        ydotool = "present" if shutil.which("ydotool") else "missing"
        wtype = "present" if shutil.which("wtype") else "missing"
        print(f"xdotool: {xdotool} | wmctrl: {wmctrl}")
        print(f"ydotool: {ydotool} | wtype: {wtype}")
        gdbus = "present" if shutil.which("gdbus") else "missing"
        grim = "present" if shutil.which("grim") else "missing"
        gnome_shot = "present" if shutil.which("gnome-screenshot") else "missing"
        spectacle = "present" if shutil.which("spectacle") else "missing"
        grimshot = "present" if shutil.which("grimshot") else "missing"
        im_import = "present" if shutil.which("import") else "missing"
        info = self._session_info()
        session_type = info.get("session_type") or "unknown"
        display = info.get("display") or "none"
        wayland_display = info.get("wayland_display") or "none"
        session_lower = session_type.lower()
        if os.name == "nt":
            pyauto_ok = "likely"
        elif session_lower == "wayland":
            pyauto_ok = "unlikely"
        elif display != "none":
            pyauto_ok = "likely"
        else:
            pyauto_ok = "unlikely"
        print(f"session_type: {session_type} | DISPLAY: {display} | WAYLAND_DISPLAY: {wayland_display}")
        print(f"pyautogui: {pyauto_ok}")
        print("screenshots:", f"grim={grim}", f"portal(gdbus)={gdbus}", f"gnome-screenshot={gnome_shot}", f"spectacle={spectacle}", f"grimshot={grimshot}", f"import={im_import}")
        if session_lower == "wayland" and grim == "missing" and gdbus == "missing":
            print("Tip: install grim or xdg-desktop-portal (gdbus) for Wayland screenshots.")
        if session_lower == "wayland" and ydotool == "missing" and wtype == "missing":
            print("Tip: install ydotool or wtype for Wayland input.")

    def status_snapshot(self) -> Dict[str, object]:
        info = self._session_info()
        session_type = info.get("session_type") or "unknown"
        display = info.get("display") or "none"
        wayland_display = info.get("wayland_display") or "none"
        session_lower = session_type.lower()
        try:
            cfg = get_config_manager().config.to_dict() or {}
            sec = cfg.get("security") or {}
            auto_arm = bool(sec.get("auto_arm_ui_control"))
        except Exception:
            auto_arm = False
        backends = {
            "xdotool": bool(shutil.which("xdotool")),
            "wmctrl": bool(shutil.which("wmctrl")),
            "ydotool": bool(shutil.which("ydotool")),
            "wtype": bool(shutil.which("wtype")),
            "gdbus": bool(shutil.which("gdbus")),
            "grim": bool(shutil.which("grim")),
            "gnome-screenshot": bool(shutil.which("gnome-screenshot")),
            "spectacle": bool(shutil.which("spectacle")),
            "grimshot": bool(shutil.which("grimshot")),
            "import": bool(shutil.which("import")),
        }
        if os.name == "nt":
            pyauto_ok = "likely"
        elif session_lower == "wayland":
            pyauto_ok = "unlikely"
        elif display != "none":
            pyauto_ok = "likely"
        else:
            pyauto_ok = "unlikely"
        return {
            "allowed": self._ui_control_allowed(),
            "armed": self._armed,
            "auto_arm": auto_arm,
            "capture_blocked": self._capture_blocked,
            "session_type": session_type,
            "display": display,
            "wayland_display": wayland_display,
            "pyautogui": pyauto_ok,
            "backends": backends,
        }

    def capture_probe(self) -> bool:
        if self._capture_blocked:
            return False
        info = self._take_screenshot(None, None, log_command="uicontrol.probe")
        return bool(info)

    def handle_natural(self, text: str) -> bool:
        t = (text or "").strip().lower()
        if not t:
            return False
        if "screenshot" in t or "screen shot" in t or "screen capture" in t:
            print("Try: /uicontrol shot")
            return True
        if ("read" in t and "screen" in t) or "ocr" in t or "extract text" in t or "read what's on the screen" in t:
            print("Try: /uicontrol shot, then /uicontrol ocr")
            return True
        if "click" in t or "press the button" in t or "tap the button" in t:
            print("Try: /uicontrol shot, then /uicontrol safe-click X Y (arm required)")
            return True
        if "type" in t or "enter text" in t or "input text" in t:
            print("Try: /uicontrol arm, then /uicontrol type \"TEXT\"")
            return True
        if "scroll" in t or "page down" in t or "page up" in t:
            print("Try: /uicontrol arm, then /uicontrol scroll AMOUNT")
            return True
        if "move the mouse" in t or "move cursor" in t:
            print("Try: /uicontrol arm, then /uicontrol move X Y")
            return True
        if "drag" in t or "drag and drop" in t:
            print("Try: /uicontrol arm, then /uicontrol drag X1 Y1 X2 Y2")
            return True
        if "hotkey" in t or "shortcut" in t or "press ctrl" in t or "press cmd" in t:
            print("Try: /uicontrol arm, then /uicontrol hotkey ctrl+shift+t")
            return True
        if "paste" in t:
            print("Try: /uicontrol arm, then /uicontrol macro paste TEXT")
            return True
        if "focus browser" in t or "bring browser to front" in t:
            print("Try: /uicontrol macro focus-browser")
            return True
        if "click the center" in t or "center click" in t:
            print("Try: /uicontrol arm, then /uicontrol macro click-center")
            return True
        return False

    def print_help_topic(self, topic: str) -> bool:
        if topic.strip().lower() in {"uicontrol", "ui-control", "ui"}:
            self._print_help()
            return True
        return False

    def print_extra_help(self) -> None:
        print("    /uicontrol help                 UI control: screenshots + mouse/keyboard actions")

    def llm_context(self) -> str:
        return (
            "UIControlPlugin: Must /uicontrol arm before any mouse/keyboard action. "
            "Prefer shot + ocr + safe-click flows, verify coordinates from screenshots. "
            "If a task needs a browser, use /openapp or /web first, then use UIControl for on-screen steps. "
            "Never output placeholder coordinates (X Y) or placeholder TEXT; only use concrete values. "
            "If /uicontrol arm is needed, return only that command and wait for confirmation before other actions. "
            "Always /uicontrol disarm after tasks. Never click without verifying coordinates."
        )

    def metadata(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "about": self.about,
            "capabilities": ["ui-control", "screenshot", "ocr", "mouse", "keyboard"],
            "commands": self.commands_schema(),
            "safety": "Requires allow + arm before input. Prefer click-text/find over coordinates.",
        }

    # ---- programmatic helpers for Hummingbird ----
    def _allow_ui_control(self) -> bool:
        try:
            cfg = get_config_manager().config.to_dict() or {}
            sec = cfg.get("security") or {}
            return bool(sec.get("allow_ui_control"))
        except Exception:
            return False

    def _auto_arm(self) -> bool:
        try:
            cfg = get_config_manager().config.to_dict() or {}
            sec = cfg.get("security") or {}
            return bool(sec.get("auto_arm_ui_control"))
        except Exception:
            return False

    def click_text_direct(self, text: str, *, retries: int = 3, delay: float = 0.6) -> bool:
        if not self._allow_ui_control():
            return False
        if self._capture_blocked:
            return False
        if self._auto_arm() and not self._armed:
            self._armed = True
        if not self._armed:
            return False
        target = (text or "").strip().lower()
        if not target:
            return False
        for _ in range(max(1, retries)):
            info = self._take_screenshot(None, None, log_command="uicontrol.direct.click_text")
            if not info:
                if self._capture_blocked:
                    return False
                time.sleep(delay)
                continue
            try:
                items = self._ocr_image_data(info["path"])
            except Exception:
                time.sleep(delay)
                continue
            for it in items:
                txt = str(it.get("text") or "").strip()
                if target in txt.lower():
                    x = int(it["x"]); y = int(it["y"]); w = int(it["w"]); h = int(it["h"])
                    cx = int(x + w / 2); cy = int(y + h / 2)
                    return self._click_at(cx, cy, button="left", double=False)
            time.sleep(delay)
        return False

    def find_text_direct(self, text: str, *, retries: int = 2, delay: float = 0.4) -> bool:
        if not self._allow_ui_control():
            return False
        if self._capture_blocked:
            return False
        target = (text or "").strip().lower()
        if not target:
            return False
        for _ in range(max(1, retries)):
            info = self._take_screenshot(None, None, log_command="uicontrol.direct.find_text")
            if not info:
                if self._capture_blocked:
                    return False
                time.sleep(delay)
                continue
            try:
                items = self._ocr_image_data(info["path"])
            except Exception:
                time.sleep(delay)
                continue
            for it in items:
                txt = str(it.get("text") or "").strip()
                if target in txt.lower():
                    return True
            time.sleep(delay)
        return False

    def _screen_size_direct(self) -> Optional[Tuple[int, int]]:
        pyautogui = None
        try:
            import pyautogui  # type: ignore
        except Exception:
            pyautogui = None
        if pyautogui:
            try:
                w, h = pyautogui.size()
                return int(w), int(h)
            except Exception:
                pass
        mss = self._load_mss()
        if not mss:
            return None
        try:
            with mss.mss() as sct:
                primary = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                return int(primary["width"]), int(primary["height"])
        except Exception:
            return None

    def click_relative_direct(self, x_frac: float, y_frac: float) -> bool:
        if not self._allow_ui_control():
            return False
        if self._auto_arm() and not self._armed:
            self._armed = True
        if not self._armed:
            return False
        try:
            xf = max(0.0, min(1.0, float(x_frac)))
            yf = max(0.0, min(1.0, float(y_frac)))
        except Exception:
            return False
        size = self._screen_size_direct()
        if not size:
            return False
        w, h = size
        x = int(w * xf)
        y = int(h * yf)
        return self._click_at(x, y, button="left", double=False)

    def commands_schema(self) -> list[str]:
        return [
            "/uicontrol help",
            "/uicontrol arm",
            "/uicontrol allow",
            "/uicontrol deny",
            "/uicontrol disarm",
            "/uicontrol status",
            "/uicontrol shot [--monitor N] [--region x y w h] [--path PATH] [--json]",
            "/uicontrol ocr [--monitor N] [--region x y w h] [--json]",
            "/uicontrol find TEXT [--json]",
            "/uicontrol move X Y [--dry-run]",
            "/uicontrol click [left|right|middle] [--double]",
            "/uicontrol click-text TEXT",
            "/uicontrol scroll AMOUNT",
            "/uicontrol type \"TEXT\"",
            "/uicontrol hotkey ctrl+shift+t",
            "/uicontrol drag X1 Y1 X2 Y2",
            "/uicontrol safe-click X Y",
            "/uicontrol macro focus-browser",
            "/uicontrol macro paste TEXT",
            "/uicontrol macro click-center",
        ]


def get_plugin(env: Dict[str, Any]) -> UIControlPlugin:
    return UIControlPlugin(env)
