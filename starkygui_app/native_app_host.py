from __future__ import annotations

import json
import os
import subprocess
import time
import shutil
import difflib
import shlex
import sys
from pathlib import Path
from typing import Any

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    EnumWindows = user32.EnumWindows
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    GetWindowThreadProcessId = user32.GetWindowThreadProcessId
    GetWindowTextW = user32.GetWindowTextW
    GetWindowTextLengthW = user32.GetWindowTextLengthW
    GetClassNameW = user32.GetClassNameW
    IsWindowVisible = user32.IsWindowVisible
    GetWindow = user32.GetWindow
    GetParent = user32.GetParent
    GetWindowLongW = user32.GetWindowLongW
    SetWindowLongW = user32.SetWindowLongW
    # Prefer *LongPtr on 64-bit to avoid overflow
    try:
        GetWindowLongPtrW = user32.GetWindowLongPtrW
    except AttributeError:
        GetWindowLongPtrW = GetWindowLongW
    try:
        SetWindowLongPtrW = user32.SetWindowLongPtrW
    except AttributeError:
        SetWindowLongPtrW = SetWindowLongW
    SetParent = user32.SetParent
    MoveWindow = user32.MoveWindow
    SetForegroundWindow = user32.SetForegroundWindow
    SetFocus = user32.SetFocus
    ShowWindow = user32.ShowWindow
    SetWindowPos = user32.SetWindowPos
    UpdateWindow = user32.UpdateWindow
    RedrawWindow = user32.RedrawWindow
    GetWindowRect = user32.GetWindowRect
    EnumChildWindows = user32.EnumChildWindows

    GWL_STYLE = -16
    GWL_EXSTYLE = -20
    WS_CAPTION = 0x00C00000
    WS_THICKFRAME = 0x00040000
    WS_SYSMENU = 0x00080000
    WS_MINIMIZEBOX = 0x00020000
    WS_MAXIMIZEBOX = 0x00010000
    WS_CHILD = 0x40000000
    WS_POPUP = 0x80000000
    WS_VISIBLE = 0x10000000
    WS_CLIPSIBLINGS = 0x04000000
    WS_CLIPCHILDREN = 0x02000000

    GW_OWNER = 4

    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOZORDER = 0x0004
    SWP_FRAMECHANGED = 0x0020
    RDW_INVALIDATE = 0x0001
    RDW_UPDATENOW = 0x0100
    RDW_ALLCHILDREN = 0x0080


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _safe_json_load(path: Path) -> dict[str, Any]:
    try:
        if not path.exists():
            return {}
        raw = path.read_text(encoding="utf-8") or "{}"
        return json.loads(raw)
    except Exception:
        return {}


def _safe_json_write(path: Path, data: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    except Exception:
        pass


def _normalize_cmd_args(cmd: str, args: list[str] | None) -> tuple[str, list[str]]:
    """Normalize command strings across OSes (e.g., 'flatpak run app')."""
    raw_cmd = str(cmd or "").strip()
    out_args = [str(a) for a in (args or []) if a is not None]
    if not raw_cmd:
        return "", out_args
    # On Windows, command paths commonly include spaces; leave them intact.
    if IS_WINDOWS:
        return raw_cmd, out_args
    # If the command is an existing path (e.g., /Applications/App.app), keep it intact.
    if Path(raw_cmd).exists():
        return raw_cmd, out_args
    if " " not in raw_cmd:
        return raw_cmd, out_args
    try:
        parts = shlex.split(raw_cmd)
    except Exception:
        parts = []
    if not parts:
        return raw_cmd, out_args
    head = parts[0]
    tail = parts[1:]
    return head, [*tail, *out_args]


def _command_exists(cmd: str) -> bool:
    if not cmd:
        return False
    if Path(cmd).exists():
        return True
    return shutil.which(cmd) is not None


class NativeAppHost:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.registry_path = base_dir / "runtime" / "starkygui_native_apps.json"
        self.apps: dict[str, dict[str, Any]] = {}
        self.processes: dict[str, subprocess.Popen[Any]] = {}
        self.attached_hwnds: dict[str, int] = {}
        self.attached_hwnds_multi: dict[str, int] = {}
        self.window_styles: dict[str, dict[str, Any]] = {}
        self.window_styles_multi: dict[str, dict[str, Any]] = {}
        self.attach_to_app: dict[str, str] = {}
        self._load_registry()
        # Known Office/Chromium frame classes to treat gently when reparenting
        # NOTE: Removed "applicationframewindow" as it conflicts with Settings, Mail, etc.
        self.office_like_classes = {
            "xlmain", "excel7", "opusapp", "pptframe", "chrome_widgetwin", "nuialog"
        }

    def _load_registry(self) -> None:
        data = _safe_json_load(self.registry_path)
        items = data.get("apps") or []
        changed = False
        if isinstance(items, list):
            for app in items:
                if not isinstance(app, dict):
                    continue
                app_id = app.get("id")
                if not app_id:
                    continue
                if "auto_attach" not in app:
                    app["auto_attach"] = True
                    changed = True
                self.apps[app_id] = app
        if changed:
            self._save_registry()

    def _save_registry(self) -> None:
        _safe_json_write(self.registry_path, {"apps": list(self.apps.values())})

    def _make_id(self, name: str) -> str:
        base = "".join(ch.lower() if ch.isalnum() else "_" for ch in (name or "native_app"))
        base = base.strip("_") or "native_app"
        return f"native_{base}_{int(time.time())}"

    def list_apps(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for app_id, app in self.apps.items():
            status = app.get("status", "stopped")
            proc = self.processes.get(app_id)
            if proc and proc.poll() is None:
                status = "running"
            elif status == "running":
                status = "stopped"
            entry = {**app, "status": status}
            if proc and proc.poll() is None:
                entry["pid"] = proc.pid
            items.append(entry)
        return items

    def _find_existing_app(self, norm_cmd: str, app_name: str) -> dict[str, Any] | None:
        if not norm_cmd:
            return None
        name_low = (app_name or "").strip().lower()
        by_cmd: dict[str, Any] | None = None
        for app in self.apps.values():
            if str(app.get("cmd") or "") != norm_cmd:
                continue
            if name_low and str(app.get("name") or "").strip().lower() == name_low:
                return app
            if by_cmd is None:
                by_cmd = app
        return by_cmd

    def register(
        self,
        cmd: str,
        args: list[str] | None = None,
        cwd: str | None = None,
        name: str | None = None,
        auto_attach: bool = True,
    ) -> tuple[str | None, str | None]:
        """Add an app to the registry without launching it."""
        norm_cmd, norm_args = _normalize_cmd_args(cmd, args)
        if not norm_cmd:
            return None, "Missing command"
        app_name = name or Path(norm_cmd).stem or Path(str(cmd)).stem or "Native App"
        existing = self._find_existing_app(norm_cmd, app_name)
        if existing:
            existing["name"] = app_name
            existing["cmd"] = norm_cmd
            existing["args"] = norm_args
            existing["cwd"] = cwd or ""
            existing["auto_attach"] = bool(auto_attach)
            existing["last_opened"] = _now_iso()
            existing.setdefault("last_error", "")
            self._save_registry()
            return str(existing.get("id") or ""), None

        app_id = self._make_id(app_name)
        entry = {
            "id": app_id,
            "name": app_name,
            "cmd": norm_cmd,
            "args": norm_args,
            "cwd": cwd or "",
            "last_window_id": "",
            "auto_attach": bool(auto_attach),
            "last_opened": _now_iso(),
            "status": "stopped",
            "last_error": "",
        }
        self.apps[app_id] = entry
        self._save_registry()
        if not _command_exists(norm_cmd):
            entry["last_error"] = "Command not found"
            self._save_registry()
            return app_id, "Command not found"
        return app_id, None

    def launch(self, cmd: str, args: list[str] | None = None, cwd: str | None = None, name: str | None = None) -> tuple[str | None, str | None]:
        norm_cmd, norm_args = _normalize_cmd_args(cmd, args)
        if not norm_cmd:
            return None, "Missing command"
        if IS_LINUX and norm_cmd.lower().endswith(".desktop") and Path(norm_cmd).exists():
            desk_cmd, desk_args = _linux_exec_from_desktop(norm_cmd)
            if desk_cmd:
                norm_cmd, norm_args = _normalize_cmd_args(desk_cmd, [*desk_args, *norm_args])
        app_name = name or Path(norm_cmd).stem or Path(str(cmd)).stem or "Native App"
        existing = self._find_existing_app(norm_cmd, app_name)
        if existing:
            app_id = str(existing.get("id") or "") or self._make_id(app_name)
            entry = existing
            entry["id"] = app_id
            entry["name"] = app_name
            entry["cmd"] = norm_cmd
            entry["args"] = norm_args
            entry["cwd"] = cwd or ""
            entry["auto_attach"] = True
            entry["last_opened"] = _now_iso()
            # If already running, reuse the same entry/id.
            proc = self.processes.get(app_id)
            if proc and proc.poll() is None:
                entry["status"] = "running"
                entry["last_error"] = ""
                self.apps[app_id] = entry
                self._save_registry()
                return app_id, None
        else:
            app_id = self._make_id(app_name)
            entry = {
                "id": app_id,
                "name": app_name,
                "cmd": norm_cmd,
                "args": norm_args,
                "cwd": cwd or "",
                "last_window_id": "",
                "auto_attach": True,
                "last_opened": _now_iso(),
                "status": "stopped",
                "last_error": "",
            }
            self.apps[app_id] = entry
            self._save_registry()
        mac_app_bundle = IS_MAC and norm_cmd.lower().endswith(".app") and Path(norm_cmd).exists()
        if not mac_app_bundle and not _command_exists(norm_cmd):
            entry["last_error"] = "Command not found"
            self._save_registry()
            return app_id, "Command not found"
        try:
            if mac_app_bundle:
                proc = subprocess.Popen(["open", "-a", norm_cmd, "--args", *norm_args], cwd=cwd or None)
            else:
                proc = subprocess.Popen([norm_cmd, *norm_args], cwd=cwd or None)
            self.processes[app_id] = proc
            entry["status"] = "running"
            entry["last_error"] = ""
            self._save_registry()
            return app_id, None
        except Exception as exc:
            # Windows fallback via cmd start
            if IS_WINDOWS:
                try:
                    args_str = " ".join(f'"{a}"' if " " in a else a for a in norm_args)
                    start_cmd = f'start "" "{norm_cmd}" {args_str}'.strip()
                    proc = subprocess.Popen(["cmd", "/c", start_cmd], cwd=cwd or None)
                    self.processes[app_id] = proc
                    entry["status"] = "running"
                    entry["last_error"] = ""
                    self._save_registry()
                    return app_id, None
                except Exception as exc2:
                    entry["last_error"] = str(exc2)
                    self._save_registry()
                    return app_id, str(exc2)
            entry["last_error"] = str(exc)
            self._save_registry()
            return app_id, str(exc)

    def close(self, app_id: str) -> bool:
        if IS_WINDOWS:
            self.detach_all_for_app(app_id)
        proc = self.processes.get(app_id)
        if proc:
            try:
                proc.terminate()
            except Exception:
                pass
        app = self.apps.get(app_id)
        if app:
            app["status"] = "stopped"
            self._save_registry()
        return True

    def relaunch(self, app_id: str) -> tuple[bool, str | None]:
        app = self.apps.get(app_id)
        if not app:
            return False, "App not found"
        proc = self.processes.get(app_id)
        if proc and proc.poll() is None:
            app["status"] = "running"
            app["last_error"] = ""
            app["last_opened"] = _now_iso()
            self._save_registry()
            return True, None
        cmd = app.get("cmd") or ""
        args = app.get("args") or []
        cwd = app.get("cwd") or None
        norm_cmd, norm_args = _normalize_cmd_args(str(cmd), list(args))
        if IS_LINUX and norm_cmd.lower().endswith(".desktop") and Path(norm_cmd).exists():
            desk_cmd, desk_args = _linux_exec_from_desktop(norm_cmd)
            if desk_cmd:
                norm_cmd, norm_args = _normalize_cmd_args(desk_cmd, [*desk_args, *norm_args])
        if not norm_cmd:
            return False, "Missing command"
        mac_app_bundle = IS_MAC and norm_cmd.lower().endswith(".app") and Path(norm_cmd).exists()
        if not mac_app_bundle and not _command_exists(norm_cmd):
            app["last_error"] = "Command not found"
            self._save_registry()
            return False, "Command not found"
        try:
            if mac_app_bundle:
                proc = subprocess.Popen(["open", "-a", norm_cmd, "--args", *norm_args], cwd=cwd or None)
            else:
                proc = subprocess.Popen([norm_cmd, *norm_args], cwd=cwd or None)
            self.processes[app_id] = proc
            app["status"] = "running"
            app["last_error"] = ""
            app["last_opened"] = _now_iso()
            app["cmd"] = norm_cmd
            app["args"] = norm_args
            self._save_registry()
            return True, None
        except Exception as exc:
            if IS_WINDOWS:
                try:
                    args_str = " ".join(f'"{a}"' if " " in a else a for a in norm_args)
                    start_cmd = f'start "" "{norm_cmd}" {args_str}'.strip()
                    proc = subprocess.Popen(["cmd", "/c", start_cmd], cwd=cwd or None)
                    self.processes[app_id] = proc
                    app["status"] = "running"
                    app["last_error"] = ""
                    app["last_opened"] = _now_iso()
                    self._save_registry()
                    return True, None
                except Exception as exc2:
                    app["last_error"] = str(exc2)
                    self._save_registry()
                    return False, str(exc2)
            app["last_error"] = str(exc)
            self._save_registry()
            return False, str(exc)

    def delete(self, app_id: str, terminate: bool = True) -> bool:
        if IS_WINDOWS:
            self.detach_all_for_app(app_id)
        proc = self.processes.get(app_id)
        if terminate and proc:
            try:
                proc.terminate()
            except Exception:
                pass
        self.processes.pop(app_id, None)
        self.attached_hwnds.pop(app_id, None)
        self.window_styles.pop(app_id, None)
        if app_id in self.apps:
            self.apps.pop(app_id, None)
            self._save_registry()
        return True

    def list_windows(self, app_id: str) -> list[dict[str, Any]]:
        app = self.apps.get(app_id)
        if not app:
            return []
        proc = self.processes.get(app_id)
        pid = proc.pid if proc and proc.poll() is None else None
        if not pid:
            if IS_WINDOWS:
                name = app.get("name") or ""
                hits: list[dict[str, Any]] = []
                if name:
                    hits = _get_windows_by_title(name)
                if not hits:
                    # Office/Chromium fallback by class
                    try:
                        hits = _get_windows_by_class(getattr(self, "office_like_classes", set()), name)
                    except Exception:
                        hits = []
                return hits
            return []
        if not IS_WINDOWS:
            return []
        wins = _get_windows_for_pid(pid)
        if wins:
            return wins
        name = app.get("name") or ""
        if name:
            hits = _get_windows_by_title(name)
            if not hits:
                try:
                    hits = _get_windows_by_class(getattr(self, "office_like_classes", set()), name)
                except Exception:
                    hits = []
            return hits
        return []

    def wait_for_window(self, app_id: str, timeout_s: float = 10.0) -> list[dict[str, Any]]:
        if not IS_WINDOWS:
            return []
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            wins = self.list_windows(app_id)
            if wins:
                return wins
            time.sleep(0.2)
        return []

    def is_attached(self, app_id: str) -> bool:
        hwnd = self.attached_hwnds.get(app_id)
        return bool(hwnd)

    def is_attached_multi(self, attach_id: str) -> bool:
        hwnd = self.attached_hwnds_multi.get(attach_id)
        return bool(hwnd)

    def attached_multi_ids_for_app(self, app_id: str) -> list[str]:
        target = str(app_id or "")
        if not target:
            return []
        return [attach_id for attach_id, owner in self.attach_to_app.items() if owner == target]

    def detach_all_for_app(self, app_id: str) -> list[str]:
        detached: list[str] = []
        if not app_id:
            return detached
        # Main attach (single panel)
        if self.detach(app_id):
            detached.append(app_id)
        # Multi attaches
        for attach_id in list(self.attached_multi_ids_for_app(app_id)):
            if self.detach_multi(attach_id):
                detached.append(attach_id)
        return detached

    def attach(self, app_id: str, window_id: str | int, parent_hwnd: int) -> bool:
        if not IS_WINDOWS:
            return False
        try:
            hwnd = _normalize_hwnd(window_id)
            if not hwnd:
                print(f"[ATTACH] FAIL: Could not normalize window_id={window_id}")
                return False
            prev_hwnd = self.attached_hwnds.get(app_id)
            if prev_hwnd and int(prev_hwnd) != int(hwnd):
                self.detach(app_id)
            snap = self.window_styles.get(app_id)
            if not snap or int(snap.get("main", {}).get("hwnd") or 0) != int(hwnd):
                self.window_styles[app_id] = _snapshot_window_styles(int(hwnd))
            cls = _get_class_name(int(hwnd))
            low = (cls or "").lower()
            office_like = any(k in low for k in ["xlmain", "opusapp", "pptframe", "chrome_widgetwin", "applicationframewindow"]) if low else False
            print(f"[ATTACH] hwnd={hex(int(hwnd))} class={cls} office_like={office_like}")
            _set_child_style(hwnd, allow_style_change=not office_like)
            print(f"[ATTACH] SetParent({hex(int(hwnd))}, {hex(parent_hwnd)})")
            SetParent(wintypes.HWND(hwnd), wintypes.HWND(parent_hwnd))

            # After SetParent, coordinates are parent-relative. Fill parent host rect.
            parent_l, parent_t, parent_r, parent_b = _get_window_rect(int(parent_hwnd))
            parent_width = max(1, int(parent_r) - int(parent_l))
            parent_height = max(1, int(parent_b) - int(parent_t))
            MoveWindow(wintypes.HWND(hwnd), 0, 0, max(1, parent_width), max(1, parent_height), True)
            print(f"[ATTACH] Positioned at (0,0) with size {parent_width}x{parent_height}")
            _refresh_embedded_window(int(hwnd))

            try:
                ShowWindow(wintypes.HWND(hwnd), 5)
            except Exception:
                pass
            try:
                SetForegroundWindow(wintypes.HWND(hwnd))
                SetFocus(wintypes.HWND(hwnd))
            except Exception:
                pass
            # Apply child styles and reparent owned modal windows if present.
            try:
                _apply_child_style_tree(int(hwnd))
                proc_id = wintypes.DWORD()
                GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(proc_id))
                
                # Reparent owned modal dialogs (Save As, Print, etc.) with safety checks
                for owned_hwnd in _get_owned_windows(int(hwnd), int(proc_id.value)):
                    # Safety: only reparent if visible
                    if not IsWindowVisible(wintypes.HWND(int(owned_hwnd))):
                        continue
                    
                    # Safety: skip transient popups (tooltips, IME, pagers)
                    owned_cls = _get_class_name(int(owned_hwnd)).lower()
                    if any(skip in owned_cls for skip in ['tooltip', 'ime', 'pager']):
                        continue
                    
                    _set_child_style(int(owned_hwnd), allow_style_change=False)
                    SetParent(wintypes.HWND(int(owned_hwnd)), wintypes.HWND(parent_hwnd))
                    SetWindowPos(wintypes.HWND(int(owned_hwnd)), 0, 0, 0, 0, 0, 
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
            except Exception as e:
                print(f"[ATTACH] Modal reparent error: {e}")
            self.attached_hwnds[app_id] = int(hwnd)
            app = self.apps.get(app_id)
            if app:
                app["last_window_id"] = hex(int(hwnd))
                app["status"] = "running"
                self._save_registry()
            print(f"[ATTACH] SUCCESS: {app_id} -> {hex(int(hwnd))}")
            return True
        except Exception as e:
            print(f"[ATTACH] FATAL ERROR for {app_id}: {e}")
            import traceback
            traceback.print_exc()
            return False

    def detach(self, app_id: str) -> bool:
        if not IS_WINDOWS:
            return False
        hwnd = self.attached_hwnds.get(app_id)
        if not hwnd:
            return False
        snap = self.window_styles.pop(app_id, None)
        if snap:
            _restore_window_styles(snap)
        else:
            SetParent(wintypes.HWND(hwnd), 0)
            _refresh_embedded_window(int(hwnd))
        self.attached_hwnds.pop(app_id, None)
        return True

    def resize(self, app_id: str, width: int, height: int) -> bool:
        if not IS_WINDOWS:
            return False
        try:
            hwnd = self.attached_hwnds.get(app_id)
            if not hwnd:
                return False
            w = max(1, int(width or 1))
            h = max(1, int(height or 1))
            if w > 10000 or h > 10000:  # Safety check
                return False
            MoveWindow(wintypes.HWND(hwnd), 0, 0, w, h, True)
            _refresh_embedded_window(int(hwnd))
            return True
        except Exception:
            return False

    def focus(self, app_id: str) -> bool:
        if not IS_WINDOWS:
            return False
        hwnd = self.attached_hwnds.get(app_id)
        if not hwnd:
            return False
        ShowWindow(wintypes.HWND(hwnd), 5)
        SetForegroundWindow(wintypes.HWND(hwnd))
        return True

    # --- Multi-attach support (multiple windows per native app) ---
    def attach_multi(self, attach_id: str, app_id: str, window_id: str | int, parent_hwnd: int) -> bool:
        if not IS_WINDOWS:
            return False
        if not attach_id:
            return False
        hwnd = _normalize_hwnd(window_id)
        if not hwnd:
            print(f"[ATTACH_MULTI] FAIL: Could not normalize window_id={window_id}")
            return False
        try:
            prev_hwnd = self.attached_hwnds_multi.get(attach_id)
            if prev_hwnd and int(prev_hwnd) != int(hwnd):
                self.detach_multi(attach_id)
            snap = self.window_styles_multi.get(attach_id)
            if not snap or int(snap.get("main", {}).get("hwnd") or 0) != int(hwnd):
                self.window_styles_multi[attach_id] = _snapshot_window_styles(int(hwnd))
            cls = _get_class_name(int(hwnd))
            low = (cls or "").lower()
            office_like = any(k in low for k in ["xlmain", "opusapp", "pptframe", "chrome_widgetwin", "applicationframewindow"]) if low else False
            print(f"[ATTACH_MULTI] hwnd={hex(int(hwnd))} class={cls} office_like={office_like}")
            _set_child_style(hwnd, allow_style_change=not office_like)
            print(f"[ATTACH_MULTI] SetParent({hex(int(hwnd))}, {hex(parent_hwnd)})")
            SetParent(wintypes.HWND(hwnd), wintypes.HWND(parent_hwnd))

            parent_l, parent_t, parent_r, parent_b = _get_window_rect(int(parent_hwnd))
            parent_width = max(1, int(parent_r) - int(parent_l))
            parent_height = max(1, int(parent_b) - int(parent_t))
            MoveWindow(wintypes.HWND(hwnd), 0, 0, parent_width, parent_height, True)
            _refresh_embedded_window(int(hwnd))
            try:
                ShowWindow(wintypes.HWND(hwnd), 5)
            except Exception:
                pass
            try:
                SetForegroundWindow(wintypes.HWND(hwnd))
                SetFocus(wintypes.HWND(hwnd))
            except Exception:
                pass
            try:
                _apply_child_style_tree(int(hwnd))
                proc_id = wintypes.DWORD()
                GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(proc_id))
                for owned_hwnd in _get_owned_windows(int(hwnd), int(proc_id.value)):
                    if not IsWindowVisible(wintypes.HWND(int(owned_hwnd))):
                        continue
                    owned_cls = _get_class_name(int(owned_hwnd)).lower()
                    if any(skip in owned_cls for skip in ["tooltip", "ime", "pager"]):
                        continue
                    _set_child_style(int(owned_hwnd), allow_style_change=False)
                    SetParent(wintypes.HWND(int(owned_hwnd)), wintypes.HWND(parent_hwnd))
                    SetWindowPos(
                        wintypes.HWND(int(owned_hwnd)),
                        0,
                        0,
                        0,
                        0,
                        0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED,
                    )
            except Exception as e:
                print(f"[ATTACH_MULTI] Modal reparent error: {e}")
            self.attached_hwnds_multi[attach_id] = int(hwnd)
            self.attach_to_app[attach_id] = str(app_id)
            app = self.apps.get(app_id)
            if app:
                app["last_window_id"] = hex(int(hwnd))
                app["status"] = "running"
                self._save_registry()
            print(f"[ATTACH_MULTI] SUCCESS: {attach_id} -> {hex(int(hwnd))}")
            return True
        except Exception as e:
            print(f"[ATTACH_MULTI] FATAL ERROR for {attach_id}: {e}")
            import traceback
            traceback.print_exc()
            return False

    def resize_multi(self, attach_id: str, width: int, height: int) -> bool:
        if not IS_WINDOWS:
            return False
        try:
            hwnd = self.attached_hwnds_multi.get(attach_id)
            if not hwnd:
                return False
            w = max(1, int(width or 1))
            h = max(1, int(height or 1))
            if w > 10000 or h > 10000:  # Safety check
                return False
            MoveWindow(wintypes.HWND(hwnd), 0, 0, w, h, True)
            _refresh_embedded_window(int(hwnd))
            return True
        except Exception:
            return False

    def focus_multi(self, attach_id: str) -> bool:
        if not IS_WINDOWS:
            return False
        hwnd = self.attached_hwnds_multi.get(attach_id)
        if not hwnd:
            return False
        ShowWindow(wintypes.HWND(hwnd), 5)
        SetForegroundWindow(wintypes.HWND(hwnd))
        return True

    def detach_multi(self, attach_id: str) -> bool:
        if not IS_WINDOWS:
            return False
        hwnd = self.attached_hwnds_multi.pop(attach_id, None)
        if not hwnd:
            return False
        snap = self.window_styles_multi.pop(attach_id, None)
        if snap:
            _restore_window_styles(snap)
        else:
            try:
                SetParent(wintypes.HWND(hwnd), 0)
                _refresh_embedded_window(int(hwnd))
            except Exception:
                pass
        self.attach_to_app.pop(attach_id, None)
        return True

    def find_apps(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Best-effort local discovery of native apps by name."""
        needle = (query or "").strip().lower()
        if not needle:
            return []
        cap = max(1, min(int(limit or 20), 60))
        results: dict[str, dict[str, Any]] = {}

        def score_name(name: str) -> float:
            low = (name or "").strip().lower()
            if not low:
                return 0.0
            if needle == low:
                return 1.0
            if needle in low:
                return 0.92
            return difflib.SequenceMatcher(None, needle, low).ratio()

        def add_candidate(name: str, path: str, source: str) -> None:
            p = str(path or "").strip()
            if not p:
                return
            try:
                norm = str(Path(p))
            except Exception:
                norm = p
            sc = score_name(name) or score_name(Path(norm).stem)
            if sc < 0.45:
                return
            prev = results.get(norm)
            entry = {
                "name": name or Path(norm).stem or "App",
                "path": norm,
                "source": source,
                "score": sc,
            }
            if not prev or sc > float(prev.get("score") or 0.0):
                results[norm] = entry

        # 1) Registered apps (fast, already known-good).
        for app in self.apps.values():
            add_candidate(str(app.get("name") or ""), str(app.get("cmd") or ""), "registry")

        # 2) PATH lookup.
        which_hit = shutil.which(needle)
        if which_hit:
            add_candidate(Path(which_hit).stem, which_hit, "path")

        # 3) Windows discovery via Start Menu + common program folders.
        if IS_WINDOWS:
            for hit in _win_discover_apps(needle, cap):
                add_candidate(str(hit.get("name") or ""), str(hit.get("path") or ""), str(hit.get("source") or "windows"))
            for hit in _win_office_candidates(needle):
                add_candidate(str(hit.get("name") or ""), str(hit.get("path") or ""), str(hit.get("source") or "office"))
        elif IS_MAC:
            for hit in _mac_discover_apps(needle, cap):
                add_candidate(str(hit.get("name") or ""), str(hit.get("path") or ""), str(hit.get("source") or "mac"))
        elif IS_LINUX:
            for hit in _linux_discover_apps(needle, cap):
                add_candidate(str(hit.get("name") or ""), str(hit.get("path") or ""), str(hit.get("source") or "linux"))

        ranked = sorted(results.values(), key=lambda r: float(r.get("score") or 0.0), reverse=True)
        trimmed = ranked[:cap]
        for item in trimmed:
            item.pop("score", None)
        return trimmed


def _normalize_hwnd(value: str | int) -> int:
    if isinstance(value, int):
        return value
    if not value:
        return 0
    try:
        if isinstance(value, str) and value.lower().startswith("0x"):
            return int(value, 16)
        return int(value)
    except Exception:
        return 0


def _get_class_name(hwnd: int) -> str:
    if not IS_WINDOWS:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        GetClassNameW(wintypes.HWND(hwnd), buf, 256)
        return buf.value or ""
    except Exception:
        return ""


def _get_windows_for_pid(pid: int) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []

    def _callback(hwnd: wintypes.HWND, lparam: wintypes.LPARAM) -> bool:
        if not IsWindowVisible(hwnd):
            return True
        proc_id = wintypes.DWORD()
        GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value != pid:
            return True
        length = GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
        # Window class name (helps pick main app frames like Excel's XLMAIN)
        cls = _get_class_name(int(hwnd))
        style = GetWindowLongW(hwnd, GWL_STYLE)
        if not (style & WS_VISIBLE):
            return True
        # Filter out tiny tool windows by size, but keep known Office classes
        l, t, r, b = _get_window_rect(int(hwnd))
        w = max(0, int(r) - int(l))
        h = max(0, int(b) - int(t))
        cls_low = (_get_class_name(int(hwnd)) or "").lower()
        if (w < 20 or h < 20) and cls_low not in {"xlmain", "opusapp", "pptframe", "applicationframewindow", "chrome_widgetwin"}:
            return True
        result.append({
            "id": hex(int(hwnd)),
            "title": title or "Window",
            "visible": True,
            "class": cls,
            "width": w,
            "height": h,
        })
        return True

    EnumWindows(EnumWindowsProc(_callback), 0)
    return result


def _get_windows_by_title(needle: str) -> list[dict[str, Any]]:
    if not IS_WINDOWS:
        return []
    needle_low = (needle or "").strip().lower()
    if not needle_low:
        return []
    result: list[dict[str, Any]] = []

    def _callback(hwnd: wintypes.HWND, lparam: wintypes.LPARAM) -> bool:
        if not IsWindowVisible(hwnd):
            return True
        # Skip child windows; native embedding expects top-level windows.
        if int(GetParent(hwnd)) != 0:
            return True
        length = GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value or ""
        if needle_low in title.lower():
            cls = _get_class_name(int(hwnd))
            cls_low = (cls or "").lower()
            l, t, r, b = _get_window_rect(int(hwnd))
            w = max(0, int(r) - int(l))
            h = max(0, int(b) - int(t))
            if (w < 40 or h < 40) and cls_low not in {"xlmain", "opusapp", "pptframe", "applicationframewindow", "chrome_widgetwin"}:
                return True
            result.append({
                "id": hex(int(hwnd)),
                "title": title,
                "visible": True,
                "class": cls,
                "width": w,
                "height": h,
            })
        return True

    EnumWindows(EnumWindowsProc(_callback), 0)
    result.sort(key=lambda w: -int((w.get("width") or 0) * (w.get("height") or 0)))
    return result


def _get_windows_by_class(classes: set[str], title_hint: str = "") -> list[dict[str, Any]]:
    if not IS_WINDOWS:
        return []
    wanted = {c.lower() for c in (classes or set()) if c}
    hint = (title_hint or "").strip().lower()
    results: list[dict[str, Any]] = []
    
    # System windows to explicitly skip (Settings, Mail, etc. that use generic classes)
    skip_titles_lower = {"settings", "mail", "calendar", "feedback hub", "xbox"}

    def _callback(hwnd: wintypes.HWND, lparam: wintypes.LPARAM) -> bool:
        if not IsWindowVisible(hwnd):
            return True
        cls = _get_class_name(int(hwnd)).lower()
        # If specific classes wanted, only include matching ones
        if wanted and cls not in wanted:
            return True
        length = GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
        # Skip common system apps unless explicitly matching by name
        title_lower = (title or "").lower().strip()
        if title_lower in skip_titles_lower and hint and hint not in title_lower:
            return True
        # Don't skip on title mismatch - just use it for sorting later
        l, t, r, b = _get_window_rect(int(hwnd))
        w = max(0, int(r) - int(l))
        h = max(0, int(b) - int(t))
        results.append({
            "id": hex(int(hwnd)),
            "title": title or "Window",
            "visible": True,
            "class": cls,
            "width": w,
            "height": h,
        })
        return True

    try:
        EnumWindows(EnumWindowsProc(_callback), 0)
    except Exception:
        return []
    # If hint provided, sort to prioritize title matches first
    if hint:
        results.sort(key=lambda w: (0 if hint in (w.get("title") or "").lower() else 1, -int((w.get("width") or 0) * (w.get("height") or 0))))
    else:
        results.sort(key=lambda w: -int((w.get("width") or 0) * (w.get("height") or 0)))
    return results


def _set_child_style(hwnd: int, allow_style_change: bool = True) -> None:
    if not IS_WINDOWS:
        return
    if allow_style_change:
        # Use LongPtr to read full pointer-sized style flags
        style = int(GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_STYLE))
        style &= ~(WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)
        style &= ~WS_POPUP
        style |= WS_CHILD | WS_CLIPSIBLINGS
        style |= 0x02000000  # WS_CLIPCHILDREN
        PTR_T = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
        SetWindowLongPtrW(wintypes.HWND(hwnd), GWL_STYLE, PTR_T(style))
    SetWindowPos(wintypes.HWND(hwnd), 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)


def _refresh_embedded_window(hwnd: int) -> None:
    if not IS_WINDOWS:
        return
    try:
        RedrawWindow(
            wintypes.HWND(hwnd),
            None,
            None,
            RDW_INVALIDATE | RDW_ALLCHILDREN | RDW_UPDATENOW,
        )
        UpdateWindow(wintypes.HWND(hwnd))
    except Exception:
        pass


def _get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    if not IS_WINDOWS:
        return (0, 0, 0, 0)
    rect = wintypes.RECT()
    if GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        return (rect.left, rect.top, rect.right, rect.bottom)
    return (0, 0, 0, 0)


def _enumerate_child_windows(hwnd: int) -> list[int]:
    if not IS_WINDOWS:
        return []
    items: list[int] = []

    def _cb(child: wintypes.HWND, lparam: wintypes.LPARAM) -> bool:
        items.append(int(child))
        return True

    EnumChildWindows(wintypes.HWND(hwnd), EnumWindowsProc(_cb), 0)
    return items


def _get_owned_windows(owner_hwnd: int, pid: int) -> list[int]:
    if not IS_WINDOWS:
        return []
    results: list[int] = []

    def _callback(hwnd: wintypes.HWND, lparam: wintypes.LPARAM) -> bool:
        if not IsWindowVisible(hwnd):
            return True
        if int(GetWindow(hwnd, GW_OWNER)) != int(owner_hwnd):
            return True
        proc_id = wintypes.DWORD()
        GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value != pid:
            return True
        results.append(int(hwnd))
        return True

    EnumWindows(EnumWindowsProc(_callback), 0)
    return results


def _snapshot_window_styles(hwnd: int) -> dict[str, Any]:
    if not IS_WINDOWS:
        return {}
    style = int(GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_STYLE))
    exstyle = int(GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE))
    parent = int(GetParent(wintypes.HWND(hwnd)))
    rect = _get_window_rect(hwnd)
    children = []
    for child in _enumerate_child_windows(hwnd):
        try:
            children.append({
                "hwnd": int(child),
                "style": int(GetWindowLongPtrW(wintypes.HWND(child), GWL_STYLE)),
                "exstyle": int(GetWindowLongPtrW(wintypes.HWND(child), GWL_EXSTYLE)),
            })
        except Exception:
            continue
    proc_id = wintypes.DWORD()
    GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(proc_id))
    owned = []
    for owned_hwnd in _get_owned_windows(hwnd, int(proc_id.value)):
        try:
            owned.append({
                "hwnd": int(owned_hwnd),
                    "style": int(GetWindowLongPtrW(wintypes.HWND(owned_hwnd), GWL_STYLE)),
                    "exstyle": int(GetWindowLongPtrW(wintypes.HWND(owned_hwnd), GWL_EXSTYLE)),
                "parent": int(GetParent(wintypes.HWND(owned_hwnd))),
                "rect": _get_window_rect(int(owned_hwnd)),
            })
        except Exception:
            continue
    return {
        "main": {"hwnd": int(hwnd), "style": int(style), "exstyle": int(exstyle), "parent": parent, "rect": rect},
        "children": children,
        "owned": owned,
    }


def _restore_window_styles(snapshot: dict[str, Any]) -> None:
    if not IS_WINDOWS or not snapshot:
        return
    main = snapshot.get("main") or {}
    hwnd = int(main.get("hwnd") or 0)
    if hwnd:
        try:
            PTR_T = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
            SetWindowLongPtrW(wintypes.HWND(hwnd), GWL_STYLE, PTR_T(int(main.get("style") or 0)))
            SetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE, PTR_T(int(main.get("exstyle") or 0)))
            SetParent(wintypes.HWND(hwnd), wintypes.HWND(int(main.get("parent") or 0)))
            l, t, r, b = main.get("rect") or (0, 0, 0, 0)
            w = max(1, int(r) - int(l))
            h = max(1, int(b) - int(t))
            MoveWindow(wintypes.HWND(hwnd), int(l), int(t), w, h, True)
            SetWindowPos(wintypes.HWND(hwnd), 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
        except Exception:
            pass
    for child in snapshot.get("children") or []:
        try:
            ch = int(child.get("hwnd") or 0)
            if not ch:
                continue
            PTR_T = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
            SetWindowLongPtrW(wintypes.HWND(ch), GWL_STYLE, PTR_T(int(child.get("style") or 0)))
            SetWindowLongPtrW(wintypes.HWND(ch), GWL_EXSTYLE, PTR_T(int(child.get("exstyle") or 0)))
            SetWindowPos(wintypes.HWND(ch), 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
        except Exception:
            continue
    for owned in snapshot.get("owned") or []:
        try:
            oh = int(owned.get("hwnd") or 0)
            if not oh:
                continue
            PTR_T = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
            SetWindowLongPtrW(wintypes.HWND(oh), GWL_STYLE, PTR_T(int(owned.get("style") or 0)))
            SetWindowLongPtrW(wintypes.HWND(oh), GWL_EXSTYLE, PTR_T(int(owned.get("exstyle") or 0)))
            SetParent(wintypes.HWND(oh), wintypes.HWND(int(owned.get("parent") or 0)))
            l, t, r, b = owned.get("rect") or (0, 0, 0, 0)
            w = max(1, int(r) - int(l))
            h = max(1, int(b) - int(t))
            MoveWindow(wintypes.HWND(oh), int(l), int(t), w, h, True)
            SetWindowPos(wintypes.HWND(oh), 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
        except Exception:
            continue


def _apply_child_style_tree(owner_hwnd: int) -> list[int]:
    if not IS_WINDOWS:
        return []
    children = _enumerate_child_windows(owner_hwnd)
    for child in children:
        try:
            _set_child_style(int(child))
        except Exception:
            continue
    return children


def _win_discover_apps(query: str, limit: int) -> list[dict[str, str]]:
    """Use PowerShell to scan Start Menu shortcuts and app folders."""
    if not IS_WINDOWS:
        return []
    q = (query or "").strip().lower()
    if not q:
        return []
    cap = max(1, min(int(limit or 20), 80))
    ps = r"""
$ErrorActionPreference = 'SilentlyContinue'
$q = $args[0].ToLower()
$limit = [int]$args[1]
$paths = @(
  "$env:APPDATA\Microsoft\Windows\Start Menu\Programs",
  "$env:ProgramData\Microsoft\Windows\Start Menu\Programs",
  "$env:LocalAppData\Programs"
) | Where-Object { $_ -and (Test-Path $_) }
$results = New-Object System.Collections.Generic.List[object]
$wsh = $null
try { $wsh = New-Object -ComObject WScript.Shell } catch {}
function Add-Result($name, $path, $source) {
  if (-not $path) { return }
  $results.Add([pscustomobject]@{ name=$name; path=$path; source=$source }) | Out-Null
}
foreach ($p in $paths) {
  Get-ChildItem -Path $p -Recurse -File -Include *.lnk,*.exe | ForEach-Object {
    if ($results.Count -ge $limit) { return }
    $base = ($_.BaseName | Out-String).Trim().ToLower()
    $full = ($_.FullName | Out-String).Trim()
    if ($base -notlike "*$q*" -and $full.ToLower() -notlike "*$q*") { return }
    if ($_.Extension -ieq ".lnk" -and $wsh) {
      $target = ""
      try { $target = $wsh.CreateShortcut($full).TargetPath } catch {}
      if ($target) { Add-Result $_.BaseName $target "startmenu" }
    } elseif ($_.Extension -ieq ".exe") {
      Add-Result $_.BaseName $full "exe"
    }
  }
}
$results | Select-Object -Unique path -First $limit | ConvertTo-Json -Compress
"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps, q, str(cap)],
            capture_output=True,
            text=True,
            timeout=12,
            check=False,
        )
        out = (proc.stdout or "").strip()
        if not out:
            return []
        data = json.loads(out)
        if isinstance(data, dict):
            data = [data]
        if isinstance(data, list):
            cleaned: list[dict[str, str]] = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                path = str(item.get("path") or "").strip()
                if not name or not path:
                    continue
                cleaned.append({"name": name, "path": path, "source": str(item.get("source") or "windows")})
            return cleaned[:cap]
    except Exception:
        return []
    return []


def _win_office_candidates(query: str) -> list[dict[str, str]]:
    """Fast path for common Office apps (Excel/Word/etc)."""
    if not IS_WINDOWS:
        return []
    q = (query or "").strip().lower()
    if not q:
        return []
    known = {
        "excel": "EXCEL.EXE",
        "word": "WINWORD.EXE",
        "powerpoint": "POWERPNT.EXE",
        "outlook": "OUTLOOK.EXE",
        "onenote": "ONENOTE.EXE",
    }
    hits: list[dict[str, str]] = []
    for name, exe in known.items():
        if name not in q and q not in name:
            continue
        roots = [
            os.environ.get("ProgramFiles", ""),
            os.environ.get("ProgramFiles(x86)", ""),
        ]
        for root in roots:
            if not root:
                continue
            base = Path(root)
            candidates = [
                base / "Microsoft Office" / "root" / "Office16" / exe,
                base / "Microsoft Office" / "Office16" / exe,
                base / "Microsoft Office" / "root" / "Office15" / exe,
            ]
            for cand in candidates:
                if cand.exists():
                    hits.append({"name": name.title(), "path": str(cand), "source": "office"})
                    break
            if hits:
                break
    return hits


def _mac_discover_apps(query: str, limit: int) -> list[dict[str, str]]:
    """Scan common macOS application folders for .app bundles."""
    if not IS_MAC:
        return []
    q = (query or "").strip().lower()
    if not q:
        return []
    cap = max(1, min(int(limit or 20), 80))
    roots = [
        Path("/Applications"),
        Path("/System/Applications"),
        Path.home() / "Applications",
    ]
    hits: list[dict[str, str]] = []
    seen: set[str] = set()
    for root in roots:
        if not root.exists():
            continue
        try:
            apps = sorted(root.glob("*.app"))
        except Exception:
            apps = []
        for app in apps:
            if len(hits) >= cap:
                break
            name = app.stem
            name_low = name.lower()
            path_low = str(app).lower()
            if q not in name_low and q not in path_low:
                continue
            key = str(app)
            if key in seen:
                continue
            seen.add(key)
            hits.append({"name": name, "path": str(app), "source": "applications"})
        if len(hits) >= cap:
            break
    return hits[:cap]


def _linux_clean_exec(exec_line: str) -> tuple[str, list[str]]:
    raw = (exec_line or "").strip()
    if not raw:
        return "", []
    try:
        parts = shlex.split(raw)
    except Exception:
        parts = raw.split()
    cleaned = [p for p in parts if p and not p.startswith("%")]
    if not cleaned:
        return "", []
    return cleaned[0], cleaned[1:]


def _linux_exec_from_desktop(path: str) -> tuple[str, list[str]]:
    """Extract an executable command from a .desktop file."""
    p = Path(path)
    if not p.exists():
        return "", []
    name = ""
    exec_line = ""
    try:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not name and line.startswith("Name="):
                name = line.split("=", 1)[1].strip()
            if not exec_line and line.startswith("Exec="):
                exec_line = line.split("=", 1)[1].strip()
            if name and exec_line:
                break
    except Exception:
        return "", []
    cmd, args = _linux_clean_exec(exec_line)
    if not cmd:
        return "", []
    return cmd, args


def _linux_discover_apps(query: str, limit: int) -> list[dict[str, str]]:
    """Scan .desktop entries for discoverable GUI apps on Linux."""
    if not IS_LINUX:
        return []
    q = (query or "").strip().lower()
    if not q:
        return []
    cap = max(1, min(int(limit or 20), 80))
    roots = [
        Path("/usr/share/applications"),
        Path("/usr/local/share/applications"),
        Path.home() / ".local" / "share" / "applications",
    ]
    hits: list[dict[str, str]] = []
    seen: set[str] = set()
    for root in roots:
        if not root.exists():
            continue
        try:
            entries = sorted(root.glob("*.desktop"))
        except Exception:
            entries = []
        for entry in entries:
            if len(hits) >= cap:
                break
            name = entry.stem
            exec_cmd = ""
            exec_args: list[str] = []
            try:
                for line in entry.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith("Name="):
                        name = line.split("=", 1)[1].strip() or name
                    elif line.startswith("Exec=") and not exec_cmd:
                        exec_cmd, exec_args = _linux_clean_exec(line.split("=", 1)[1].strip())
                    if exec_cmd and name:
                        break
            except Exception:
                continue
            name_low = name.lower()
            if q not in name_low and q not in entry.name.lower():
                continue
            full_cmd = " ".join([exec_cmd, *exec_args]).strip() if exec_cmd else ""
            if not full_cmd:
                continue
            if full_cmd in seen:
                continue
            seen.add(full_cmd)
            hits.append({"name": name, "path": full_cmd, "source": "desktop"})
        if len(hits) >= cap:
            break
    return hits[:cap]
