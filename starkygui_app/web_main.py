#!/usr/bin/env python3
from __future__ import annotations

import os
import re
import sys
import subprocess
import time
import threading
import http.server
import functools
import base64
import json
import shutil
import socket
import stat
from pathlib import Path
from typing import Any

from PySide6 import QtCore, QtWidgets, QtGui
from PySide6.QtWebChannel import QWebChannel
import warnings
try:
    from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
    from PySide6.QtMultimediaWidgets import QVideoWidget
    MULTIMEDIA_OK = True
except Exception:
    MULTIMEDIA_OK = False

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWebEngineCore import QWebEngineSettings, QWebEnginePage, QWebEngineProfile
    WEB_OK = True
except Exception:
    WEB_OK = False

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

NATIVE_IMPORT_ERROR = ""
try:
    from native_app_host import NativeAppHost
except Exception as e:
    NativeAppHost = None
    NATIVE_IMPORT_ERROR = str(e)

BASE_DIR = Path(__file__).resolve().parents[1]
BRIDGE_SCRIPT = BASE_DIR / 'orchestrator_bridge' / 'server.py'
WEB_DIR = BASE_DIR / 'starkygui_web'
APP_HOST_SCRIPT = BASE_DIR / 'starky_app_host' / 'server.py'
DEFAULT_WEB_PORT = 8764

_audit_lock = threading.Lock()
_gui_settings_lock = threading.Lock()


def _gui_settings_path() -> Path:
    return BASE_DIR / "runtime" / "starky_gui_settings.json"


def _load_gui_settings() -> dict[str, Any]:
    try:
        path = _gui_settings_path()
        if not path.exists():
            return {"start_fullscreen": False, "clear_cache_on_launch": True}
        raw = path.read_text(encoding="utf-8") or "{}"
        data = json.loads(raw)
        if "clear_cache_on_launch" not in data:
            data["clear_cache_on_launch"] = True
        if "start_fullscreen" not in data:
            data["start_fullscreen"] = False
        return data
    except Exception:
        return {"start_fullscreen": False, "clear_cache_on_launch": True}


def _save_gui_settings(data: dict[str, Any]) -> None:
    try:
        path = _gui_settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _gui_settings_lock:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    except Exception:
        pass


def _enable_per_monitor_dpi() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            # Fallback to legacy per-monitor awareness if available
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _audit(action: str, **fields: Any) -> None:
    """Append one line to runtime/starky_audit.jsonl (append-only, no duplicates)."""
    try:
        run_id = fields.pop("run_id", None) or os.environ.get("ORCH_RUN_ID", "")
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "action": action,
            "run_id": run_id,
            **fields,
        }
        logp = BASE_DIR / "runtime" / "starky_audit.jsonl"
        logp.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with _audit_lock:
            fd = os.open(str(logp), os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
            try:
                with os.fdopen(fd, "a", encoding="utf-8") as f:
                    f.write(line)
            finally:
                try:
                    os.close(fd)
                except Exception:
                    pass
    except Exception:
        pass


def start_bridge() -> tuple[str, str, subprocess.Popen[str]]:
    env = os.environ.copy()
    py = sys.executable
    proc: subprocess.Popen[str] = subprocess.Popen(
        [py, str(BRIDGE_SCRIPT)],
        cwd=str(BASE_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    url = token = ''
    assert proc.stdout is not None
    t0 = time.time()
    while time.time() - t0 < 10:
        line = proc.stdout.readline()
        if not line:
            break
        m = re.search(r"BRIDGE_READY port=(\d+) token=(\S+)", line)
        if m:
            port = int(m.group(1))
            token = m.group(2)
            url = f"http://127.0.0.1:{port}"
            break
    if not url:
        raise RuntimeError("Bridge not ready")
    return url, token, proc


def _resolve_web_port() -> int | None:
    env_keys = ("STARKYGUI_WEB_PORT", "STARKYGUI_PORT")
    for key in env_keys:
        val = os.environ.get(key, "").strip()
        if not val:
            continue
        try:
            port = int(val)
            if 0 < port < 65536:
                return port
        except Exception:
            continue
    return None


def start_web_server(preferred_port: int | None = None) -> tuple[http.server.ThreadingHTTPServer, int]:
    class StarkyHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def translate_path(self, path: str) -> str:
            clean = path.split("?", 1)[0].split("#", 1)[0]
            if clean.startswith("/starkyplugins/"):
                rel = clean[len("/starkyplugins/") :]
                return str((BASE_DIR / "starkygui_plugins" / rel).resolve())
            if clean.startswith("/starkyapps/"):
                rel = clean[len("/starkyapps/") :]
                target = (BASE_DIR / rel).resolve()
                base = BASE_DIR.resolve()
                if str(target).startswith(str(base)):
                    # If exact target exists, serve it
                    if target.exists():
                        return str(target)
                    # Try common index.html locations for generated apps
                    try:
                        app_root = target.parent if target.name.lower() == "index.html" else target
                        candidates = [
                            app_root / "index.html",
                            app_root / "app" / "index.html",
                            app_root / "public" / "index.html",
                            app_root / "web" / "index.html",
                            app_root / "dist" / "index.html",
                        ]
                        for cand in candidates:
                            if cand.exists():
                                return str(cand.resolve())
                    except Exception:
                        pass
                    # Fall back to web index to avoid 404
                    return str((WEB_DIR / "index.html").resolve())
                return str((WEB_DIR / "index.html").resolve())
            return str((WEB_DIR / clean.lstrip("/")).resolve())

    handler = functools.partial(StarkyHandler)
    last_err: Exception | None = None
    for port_try in (preferred_port, 0):
        if port_try is None:
            continue
        try:
            httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port_try), handler)
            port = httpd.server_address[1]
            break
        except OSError as e:
            last_err = e
            continue
    else:
        if last_err:
            raise RuntimeError(f"Failed to start web server: {last_err}")
        raise RuntimeError("Failed to start web server")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, port


def start_app_host() -> tuple[str, subprocess.Popen[str]]:
    env = os.environ.copy()
    py = sys.executable
    proc: subprocess.Popen[str] = subprocess.Popen(
        [py, str(APP_HOST_SCRIPT)],
        cwd=str(BASE_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    url = ''
    assert proc.stdout is not None
    t0 = time.time()
    while time.time() - t0 < 10:
        line = proc.stdout.readline()
        if not line:
            break
        m = re.search(r"APP_HOST_READY port=(\d+)", line)
        if m:
            port = int(m.group(1))
            url = f"http://127.0.0.1:{port}"
            break
    return url, proc




def _normalize_registry_paths() -> None:
    """Ensure runtime/starky_apps.json paths are valid for this OS/base dir.
    If entries contain stale absolute paths from another OS, rewrite them to the
    current BASE_DIR location (keeping the same relative subpath under starkygui_apps).
    """
    try:
        registry = BASE_DIR / "runtime" / "starky_apps.json"
        if not registry.exists():
            return
        data = json.loads(registry.read_text() or "{}")
        apps = data.get("apps") or []
        changed = False
        filtered: list[dict[str, Any]] = []
        for app in apps:
            p = str(app.get("path") or "")
            if not p:
                continue
            # Drop deprecated Starky Draw Studio entries
            nm = str(app.get("name") or "").lower()
            pl = p.replace("\\", "/").lower()
            if "starky draw studio" in nm or "/starkygui_apps/running/starky-draw-studio" in pl or "/starkygui_apps/saved/starky-draw-studio" in pl:
                try:
                    tgt = Path(p)
                    if tgt.exists():
                        shutil.rmtree(tgt, ignore_errors=True)
                except Exception:
                    pass
                changed = True
                continue
            p_path = Path(p)
            if p_path.exists():
                filtered.append(app)
                continue
            # Try to rebuild from relative part after 'starkygui_apps/'
            norm = p.replace("\\", "/")
            marker = "/starkygui_apps/"
            idx = norm.find(marker)
            if idx == -1:
                continue
            rel = norm[idx + 1:]  # keep leading without slash to join under BASE_DIR
            new_path = (BASE_DIR / rel).resolve()
            if new_path.exists():
                app["path"] = str(new_path)
                changed = True
                # Best-effort Windows abs_cmd fix for common servers (uvicorn)
                run_cmd = str(app.get("run_cmd") or "")
                abs_cmd = str(app.get("abs_cmd") or run_cmd)
                if os.name == "nt" and ("uvicorn" in abs_cmd or "uvicorn" in run_cmd):
                    venv_py = new_path / ".venv" / "Scripts" / "python.exe"
                    if venv_py.exists():
                        # Extract uvicorn and its arguments
                        src = abs_cmd if "uvicorn" in abs_cmd else run_cmd
                        parts = src.split("uvicorn", 1)
                        rest = parts[1].strip() if len(parts) > 1 else ""
                        app["abs_cmd"] = f'"{venv_py}" -m uvicorn {rest}'.strip()
                        changed = True
                filtered.append(app)
        if changed:
            registry.write_text(json.dumps({"apps": filtered or []}, ensure_ascii=False, indent=2))
    except Exception:
        pass


def main() -> int:
    # MUST come before QApplication creation
    _enable_per_monitor_dpi()
    
    # Suppress Qt6 DPI deprecation noise
    try:
        warnings.filterwarnings("ignore", category=DeprecationWarning)
    except Exception:
        pass
    
    if not WEB_OK:
        print('QtWebEngine not available. Install PySide6 with WebEngine.')
        return 1
    gui_settings = _load_gui_settings()
    # Clear WebEngine cache on launch (honor the saved toggle; default is True).
    if gui_settings.get("clear_cache_on_launch", True):
        try:
            shutil.rmtree(BASE_DIR / "runtime" / "qt_webengine", ignore_errors=True)
        except Exception:
            pass
    try:
        url, token, proc = start_bridge()
    except Exception as e:
        print(f"Bridge start failed: {e}")
        return 1
    app_host_url = ""
    app_host_proc = None
    try:
        app_host_url, app_host_proc = start_app_host()
    except Exception as e:
        print(f"App Host start failed: {e}")
    # Normalize stale registry entries from other OS runs
    _normalize_registry_paths()
    try:
        bridge_state = BASE_DIR / "runtime" / "bridge.json"
        bridge_state.parent.mkdir(parents=True, exist_ok=True)
        bridge_state.write_text(
            json.dumps(
                {"url": url, "token": token, "updated_at": time.time()},
                ensure_ascii=True,
                indent=2,
            )
        )
    except Exception:
        pass
    if app_host_url:
        try:
            host_state = BASE_DIR / "runtime" / "app_host.json"
            host_state.parent.mkdir(parents=True, exist_ok=True)
            host_state.write_text(
                json.dumps(
                    {"url": app_host_url, "updated_at": time.time()},
                    ensure_ascii=True,
                    indent=2,
                )
            )
        except Exception:
            pass
    try:
        preferred_port = _resolve_web_port()
        if preferred_port is None:
            preferred_port = DEFAULT_WEB_PORT
        web_server, web_port = start_web_server(preferred_port)
    except Exception as e:
        print(f"Web server start failed: {e}")
        return 1

    app = QtWidgets.QApplication(sys.argv)
    window = QtWidgets.QMainWindow()
    window.setWindowTitle('StarkyGUI — AI Orchestrator')
    window.resize(1400, 900)
    try:
        window.setWindowState(QtCore.Qt.WindowNoState)
        window.showNormal()
    except Exception:
        pass
    def _force_windowed_default() -> None:
        try:
            screen = QtGui.QGuiApplication.primaryScreen()
            if not screen:
                return
            g = screen.availableGeometry()
            ww = int(g.width() * 0.7)
            hh = int(g.height() * 0.7)
            ww = max(900, ww)
            hh = max(600, hh)
            x = int(g.x() + (g.width() - ww) / 2)
            y = int(g.y() + (g.height() - hh) / 2)
            window.setWindowState(QtCore.Qt.WindowNoState)
            window.showNormal()
            window.setGeometry(x, y, ww, hh)
        except Exception:
            pass

    start_full = bool(gui_settings.get("start_fullscreen"))
    if start_full:
        try:
            window.showFullScreen()
        except Exception:
            pass
    else:
        # Always start windowed by default to avoid stuck fullscreen/maximized state.
        _force_windowed_default()
        try:
            QtCore.QTimer.singleShot(200, _force_windowed_default)
        except Exception:
            pass
    try:
        fs_shortcut = QtGui.QShortcut(QtGui.QKeySequence("F11"), window)
        fs_shortcut.activated.connect(lambda: window.showNormal() if window.isFullScreen() else window.showFullScreen())
    except Exception:
        pass

    class WebGridOverlay(QtWidgets.QWidget):
        def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
            super().__init__(parent)
            self.cols = 12
            self.rows = 8
            self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
            self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
            self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)

        def set_grid(self, cols: int, rows: int) -> None:
            self.cols = max(1, int(cols))
            self.rows = max(1, int(rows))
            self.update()

        def _label(self, idx: int) -> str:
            letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            if idx < len(letters):
                return letters[idx]
            first = letters[(idx // len(letters)) - 1] if (idx // len(letters)) - 1 < len(letters) else "A"
            second = letters[idx % len(letters)]
            return f"{first}{second}"

        def paintEvent(self, event: QtGui.QPaintEvent) -> None:
            if self.cols <= 0 or self.rows <= 0:
                return
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.Antialiasing, False)
            color = QtGui.QColor(0, 229, 255, 90)
            pen = QtGui.QPen(color)
            pen.setWidth(1)
            painter.setPen(pen)
            w = max(1, self.width())
            h = max(1, self.height())
            cell_w = w / self.cols
            cell_h = h / self.rows
            for c in range(1, self.cols):
                x = int(c * cell_w)
                painter.drawLine(x, 0, x, h)
            for r in range(1, self.rows):
                y = int(r * cell_h)
                painter.drawLine(0, y, w, y)
            font = painter.font()
            font.setPointSize(8)
            painter.setFont(font)
            text_pen = QtGui.QPen(QtGui.QColor(180, 235, 255, 160))
            painter.setPen(text_pen)
            for r in range(self.rows):
                for c in range(self.cols):
                    label = f"{self._label(c)}{r + 1}"
                    painter.drawText(int(c * cell_w) + 4, int(r * cell_h) + 12, label)

    class GuardedPage(QWebEnginePage):
        def __init__(self, profile: QWebEngineProfile, parent: QtCore.QObject | None = None) -> None:
            super().__init__(profile, parent)

        def acceptNavigationRequest(self, url: QtCore.QUrl, nav_type: Any, is_main_frame: bool) -> bool:
            if not is_main_frame:
                return True
            if url.scheme() in ('http', 'https') and url.host() in ('127.0.0.1', 'localhost'):
                return True
            if url.scheme() == 'qrc':
                return True
            return False

    profile = QWebEngineProfile("starkygui", app)
    try:
        profile_dir = (BASE_DIR / "runtime" / "qt_webengine").resolve()
        profile_dir.mkdir(parents=True, exist_ok=True)
        profile.setPersistentStoragePath(str(profile_dir / "storage"))
        profile.setCachePath(str(profile_dir / "cache"))
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
        profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    except Exception:
        pass

    view = QWebEngineView(window)
    view.setPage(GuardedPage(profile, view))
    window.setCentralWidget(view)

    settings = view.settings()
    settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
    settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)

    class HostBridge(QtCore.QObject):
        mediaStatus = QtCore.Signal(str)
        appStatus = QtCore.Signal(str)
        appEvent = QtCore.Signal(str, str)
        appUrl = QtCore.Signal(str, str)

        def __init__(self, parent: QtCore.QObject | None = None, view: QWebEngineView | None = None, profile: QWebEngineProfile | None = None) -> None:
            super().__init__(parent)
            self.window = parent if isinstance(parent, QtWidgets.QMainWindow) else None
            self._windowed_geom: QtCore.QRect | None = None
            self.browser_dock: QtWidgets.QDockWidget | None = None
            self.browser_view: QWebEngineView | None = None
            self.media_dock: QtWidgets.QDockWidget | None = None
            self.media_player: QMediaPlayer | None = None
            self.media_audio: QAudioOutput | None = None
            self.media_video: QVideoWidget | None = None
            self.app_processes: list[QtCore.QProcess] = []
            self.app_paths: dict[QtCore.QProcess, str] = {}
            self.bridge_url = url
            self.bridge_token = token
            self.app_host_url = app_host_url
            self.view = view
            self.profile = profile
            self.web_panel_view: QWebEngineView | None = None
            self.web_grid: WebGridOverlay | None = None
            self.native_host = NativeAppHost(BASE_DIR) if NativeAppHost else None
            self.native_panels: dict[str, QtWidgets.QWidget] = {}
            self.native_import_error = NATIVE_IMPORT_ERROR

        def _device_scale(self) -> float:
            try:
                if self.view and self.view.windowHandle():
                    return float(self.view.windowHandle().devicePixelRatio() or 1.0)
            except Exception:
                pass
            try:
                if window.windowHandle():
                    return float(window.windowHandle().devicePixelRatio() or 1.0)
            except Exception:
                pass
            return 1.0

        def _scale_px(self, value: float) -> int:
            dpr = self._device_scale()
            try:
                return int(round(float(value) * dpr))
            except Exception:
                return int(value)

        @QtCore.Slot(result=str)
        def get_bridge_url(self) -> str:
            return self.bridge_url

        @QtCore.Slot(result=str)
        def get_bridge_token(self) -> str:
            return self.bridge_token

        @QtCore.Slot(result=str)
        def get_base_dir(self) -> str:
            return str(BASE_DIR)

        @QtCore.Slot(result=str)
        def list_projects(self) -> str:
            try:
                from runtime.projects_store import list_projects, get_active_project_id
                active = get_active_project_id()
                items = list_projects(limit=200)
                payload = {"active": active, "projects": [vars(it) for it in items]}
                return json.dumps(payload, ensure_ascii=False)
            except Exception:
                return json.dumps({"active": "", "projects": []}, ensure_ascii=False)

        @QtCore.Slot(str, str, result=str)
        def create_project(self, name: str, description: str) -> str:
            try:
                from runtime.projects_store import create_project
                obj = create_project(name, description, set_active=True)
                return json.dumps(obj, ensure_ascii=False)
            except Exception as e:
                return json.dumps({"error": str(e)}, ensure_ascii=False)

        @QtCore.Slot(str, result=bool)
        def set_active_project(self, token: str) -> bool:
            try:
                from runtime.projects_store import resolve_project_id, set_active_project_id
                pid = resolve_project_id(token) or str(token or "").strip()
                if not pid:
                    return False
                return bool(set_active_project_id(pid))
            except Exception:
                return False

        @QtCore.Slot(result=str)
        def get_active_project(self) -> str:
            try:
                from runtime.projects_store import get_active_project_id
                return str(get_active_project_id() or "")
            except Exception:
                return ""

        @QtCore.Slot(result=str)
        def get_app_host_url(self) -> str:
            return self.app_host_url

        @QtCore.Slot(result=str)
        def get_native_host_error(self) -> str:
            if self.native_host:
                return ""
            return self.native_import_error or "Native host not available"

        @QtCore.Slot(result=str)
        def get_gui_settings(self) -> str:
            try:
                return json.dumps(_load_gui_settings(), ensure_ascii=False)
            except Exception:
                return "{}"

        @QtCore.Slot(bool, bool, result=bool)
        def set_gui_settings(self, start_fullscreen: bool, clear_cache_on_launch: bool) -> bool:
            try:
                data = _load_gui_settings()
                data["start_fullscreen"] = bool(start_fullscreen)
                data["clear_cache_on_launch"] = bool(clear_cache_on_launch)
                _save_gui_settings(data)
                return True
            except Exception:
                return False

        @QtCore.Slot(result=str)
        def list_displays(self) -> str:
            try:
                screens = QtGui.QGuiApplication.screens()
                out = []
                for idx, scr in enumerate(screens):
                    g = scr.geometry()
                    ag = scr.availableGeometry()
                    out.append({
                        "index": idx,
                        "name": scr.name(),
                        "geometry": {"x": g.x(), "y": g.y(), "w": g.width(), "h": g.height()},
                        "available": {"x": ag.x(), "y": ag.y(), "w": ag.width(), "h": ag.height()},
                        "dpr": float(scr.devicePixelRatio() or 1.0),
                        "primary": scr is QtGui.QGuiApplication.primaryScreen(),
                    })
                return json.dumps(out, ensure_ascii=False)
            except Exception:
                return "[]"

        @QtCore.Slot(result=str)
        def get_view_geometry(self) -> str:
            try:
                if not self.view:
                    return "{}"
                origin = self.view.mapToGlobal(QtCore.QPoint(0, 0))
                g = self.view.geometry()
                return json.dumps({
                    "x": int(origin.x()),
                    "y": int(origin.y()),
                    "w": int(g.width()),
                    "h": int(g.height()),
                }, ensure_ascii=False)
            except Exception:
                return "{}"

        def _find_screen(self, key: str | None) -> QtGui.QScreen | None:
            screens = QtGui.QGuiApplication.screens()
            if not screens:
                return None
            k = (key or "").strip()
            if not k or k.lower() == "primary":
                return QtGui.QGuiApplication.primaryScreen() or screens[0]
            # Try index
            try:
                idx = int(k)
                if 0 <= idx < len(screens):
                    return screens[idx]
            except Exception:
                pass
            # Try name match
            for scr in screens:
                if scr.name() == k:
                    return scr
            return QtGui.QGuiApplication.primaryScreen() or screens[0]

        @QtCore.Slot(str, str, result=bool)
        def set_display_mode(self, mode: str, screen_key: str) -> bool:
            if not self.window:
                return False
            try:
                m = (mode or "").strip().lower()
                screens = QtGui.QGuiApplication.screens()
                if not screens:
                    return False
                if self.window.isFullScreen():
                    self.window.showNormal()
                if m in ("span", "all", "combine", "virtual"):
                    # Combine all screens into one virtual desktop rect
                    min_x = min(s.geometry().x() for s in screens)
                    min_y = min(s.geometry().y() for s in screens)
                    max_r = max(s.geometry().x() + s.geometry().width() for s in screens)
                    max_b = max(s.geometry().y() + s.geometry().height() for s in screens)
                    self.window.setGeometry(min_x, min_y, max(1, max_r - min_x), max(1, max_b - min_y))
                else:
                    scr = self._find_screen(screen_key)
                    if not scr:
                        return False
                    g = scr.geometry()
                    self.window.setGeometry(g.x(), g.y(), g.width(), g.height())
                self._windowed_geom = self.window.geometry()
                self.window.showNormal()
                self.window.raise_()
                return True
            except Exception:
                return False

        @QtCore.Slot(result=bool)
        def toggle_fullscreen(self) -> bool:
            try:
                if window.isFullScreen() or window.isMaximized():
                    window.setWindowState(QtCore.Qt.WindowNoState)
                    window.showNormal()
                    if self._windowed_geom:
                        window.setGeometry(self._windowed_geom)
                    else:
                        screen = QtGui.QGuiApplication.primaryScreen()
                        if screen:
                            g = screen.availableGeometry()
                            ww = max(900, int(g.width() * 0.7))
                            hh = max(600, int(g.height() * 0.7))
                            x = int(g.x() + (g.width() - ww) / 2)
                            y = int(g.y() + (g.height() - hh) / 2)
                            window.setGeometry(x, y, ww, hh)
                else:
                    self._windowed_geom = window.geometry()
                    window.showFullScreen()
                return bool(window.isFullScreen() or window.isMaximized())
            except Exception:
                return False

        @QtCore.Slot(bool, result=bool)
        def set_fullscreen(self, enabled: bool) -> bool:
            try:
                if enabled:
                    self._windowed_geom = window.geometry()
                    window.showFullScreen()
                else:
                    window.setWindowState(QtCore.Qt.WindowNoState)
                    window.showNormal()
                    if self._windowed_geom:
                        window.setGeometry(self._windowed_geom)
                return bool(window.isFullScreen() or window.isMaximized())
            except Exception:
                return False

        @QtCore.Slot(result=bool)
        def is_fullscreen(self) -> bool:
            try:
                return bool(window.isFullScreen() or window.isMaximized())
            except Exception:
                return False

        @QtCore.Slot(int, int, result=bool)
        def force_windowed(self, w: int, h: int) -> bool:
            try:
                if not self.window:
                    return False
                screen = QtGui.QGuiApplication.primaryScreen()
                if not screen:
                    return False
                g = screen.availableGeometry()
                ww = max(640, int(w or 0)) if w else int(g.width() * 0.7)
                hh = max(480, int(h or 0)) if h else int(g.height() * 0.7)
                x = int(g.x() + (g.width() - ww) / 2)
                y = int(g.y() + (g.height() - hh) / 2)
                self.window.setWindowState(QtCore.Qt.WindowNoState)
                self.window.showNormal()
                self.window.setGeometry(x, y, ww, hh)
                self._windowed_geom = self.window.geometry()
                return True
            except Exception:
                return False

        @QtCore.Slot(result=str)
        def capture_workbench(self) -> str:
            if not self.view:
                return ""
            try:
                pixmap = self.view.grab()
                buf = QtCore.QBuffer()
                buf.open(QtCore.QIODevice.WriteOnly)
                pixmap.save(buf, "PNG")
                data = bytes(buf.data())
                return base64.b64encode(data).decode("ascii")
            except Exception:
                return ""

        @QtCore.Slot(result=int)
        def get_free_port(self) -> int:
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
                sock.close()
                return int(port)
            except Exception:
                return 0

        @QtCore.Slot(str, result=bool)
        def delete_app(self, project_dir: str) -> bool:
            if not project_dir:
                self.appStatus.emit("Missing app path.")
                _audit("delete_app_error", reason="missing_path")
                return False
            try:
                target = Path(project_dir).resolve()
                root_starky = (BASE_DIR / "starkygui_apps").resolve()
                root_saved = (BASE_DIR / "SAVED").resolve()
                root_running = (BASE_DIR / "RUNNING").resolve()
                base_ok = any(
                    str(target).startswith(str(r) + os.sep) or str(target) == str(r)
                    for r in (root_starky, root_saved, root_running)
                )
                if not base_ok:
                    self.appStatus.emit("Refusing to delete path outside workspace.")
                    _audit("delete_app_error", path=str(target), reason="outside_workspace")
                    return False
            except Exception:
                self.appStatus.emit("Invalid app path.")
                _audit("delete_app_error", path=str(project_dir), reason="invalid_path")
                return False
            # Stop any running processes for this app
            for proc in list(self.app_processes):
                try:
                    if proc.workingDirectory() == str(target):
                        proc.terminate()
                except Exception:
                    continue
            # Robust cross-platform delete with retries and OS fallbacks
            def _on_rm_error(func, path, exc_info):
                try:
                    # Clear read-only and try again
                    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
                    try:
                        os.remove(path)
                    except Exception:
                        try:
                            shutil.rmtree(path, ignore_errors=True)
                        except Exception:
                            pass
                except Exception:
                    pass

            def _robust_rmtree(p: Path) -> bool:
                # Try Python rmtree with onerror
                for _ in range(2):
                    try:
                        shutil.rmtree(p, onerror=_on_rm_error)
                    except Exception:
                        time.sleep(0.1)
                    if not p.exists():
                        return True
                # Windows fallback via PowerShell
                if os.name == "nt":
                    try:
                        cmd = [
                            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-Command", f"Remove-Item -LiteralPath '{str(p)}' -Recurse -Force -ErrorAction SilentlyContinue"
                        ]
                        subprocess.run(cmd, cwd=str(BASE_DIR), check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        return not p.exists()
                    except Exception:
                        pass
                else:
                    # POSIX fallback
                    try:
                        subprocess.run(["/bin/rm", "-rf", str(p)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        return not p.exists()
                    except Exception:
                        pass
                return not p.exists()

            ok = _robust_rmtree(target)
            if not ok:
                self.appStatus.emit("Delete failed: could not remove directory (files may be in use)")
                _audit("delete_app_error", path=str(target), reason="in_use")
                return False
            # Remove from Starky registry if present
            try:
                registry = BASE_DIR / "runtime" / "starky_apps.json"
                if registry.exists():
                    data = json.loads(registry.read_text() or "{}")
                    apps = data.get("apps") or []
                    apps = [a for a in apps if a.get("path") != str(target)]
                    data["apps"] = apps
                    registry.write_text(json.dumps(data, ensure_ascii=False, indent=2))
            except Exception:
                pass
            self.appStatus.emit(f"Deleted app: {target.name}")
            _audit("delete_app_ok", path=str(target), name=target.name)
            return True

        @QtCore.Slot()
        def show_web_panel(self) -> None:
            self._ensure_web_panel()
            if self.web_panel_view:
                self.web_panel_view.show()
                self.web_panel_view.raise_()

        @QtCore.Slot()
        def hide_web_panel(self) -> None:
            if self.web_panel_view:
                self.web_panel_view.hide()
            if self.web_grid:
                self.web_grid.hide()

        @QtCore.Slot(int, int, int, int)
        def set_web_panel_rect(self, x: int, y: int, w: int, h: int) -> None:
            self._ensure_web_panel()
            if not self.web_panel_view or not self.view:
                return
            geo = self.view.geometry()
            self.web_panel_view.setGeometry(
                geo.x() + max(0, x),
                geo.y() + max(0, y),
                max(1, w),
                max(1, h),
            )
            self.web_panel_view.raise_()

        @QtCore.Slot()
        def show_web_grid(self) -> None:
            self._ensure_web_grid()
            if self.web_grid:
                self.web_grid.show()
                self.web_grid.raise_()

        @QtCore.Slot()
        def hide_web_grid(self) -> None:
            if self.web_grid:
                self.web_grid.hide()

        @QtCore.Slot(int, int, int, int)
        def set_web_grid_rect(self, x: int, y: int, w: int, h: int) -> None:
            self._ensure_web_grid()
            if not self.web_grid or not self.view:
                return
            geo = self.view.geometry()
            self.web_grid.setGeometry(
                geo.x() + max(0, x),
                geo.y() + max(0, y),
                max(1, w),
                max(1, h),
            )
            self.web_grid.raise_()

        @QtCore.Slot(int, int)
        def set_web_grid_config(self, cols: int, rows: int) -> None:
            self._ensure_web_grid()
            if self.web_grid:
                self.web_grid.set_grid(cols, rows)

        @QtCore.Slot(str)
        def load_web_panel(self, url: str) -> None:
            if not url:
                return
            self._ensure_web_panel()
            if self.web_panel_view:
                self.web_panel_view.setUrl(QtCore.QUrl(url))

        @QtCore.Slot(int, int)
        def web_panel_click(self, x: int, y: int) -> None:
            if not self.web_panel_view:
                return
            self.web_panel_view.setFocus()
            pos = QtCore.QPointF(float(x), float(y))
            gpos = self.web_panel_view.mapToGlobal(QtCore.QPoint(int(x), int(y)))
            press = QtGui.QMouseEvent(
                QtCore.QEvent.MouseButtonPress,
                pos,
                QtCore.QPointF(gpos),
                QtCore.Qt.LeftButton,
                QtCore.Qt.LeftButton,
                QtCore.Qt.NoModifier,
            )
            release = QtGui.QMouseEvent(
                QtCore.QEvent.MouseButtonRelease,
                pos,
                QtCore.QPointF(gpos),
                QtCore.Qt.LeftButton,
                QtCore.Qt.LeftButton,
                QtCore.Qt.NoModifier,
            )
            QtWidgets.QApplication.postEvent(self.web_panel_view, press)
            QtWidgets.QApplication.postEvent(self.web_panel_view, release)

        @QtCore.Slot(str)
        def web_panel_type(self, text: str) -> None:
            if not self.web_panel_view:
                return
            safe = text.replace("'", "\\'")
            script = (
                "(function(){"
                "const t='" + safe + "';"
                "const el=document.activeElement||document.querySelector('input,textarea,[contenteditable=\"true\"]');"
                "if(!el){return 'no target';}"
                "if('value' in el){el.focus();el.value=t;el.dispatchEvent(new Event('input',{bubbles:true}));return 'typed';}"
                "el.textContent=t;return 'typed';"
                "})()"
            )
            self.web_panel_view.page().runJavaScript(script)

        def _ensure_web_panel(self) -> None:
            if self.web_panel_view is not None:
                return
            self.web_panel_view = QWebEngineView(window)
            if self.profile is not None:
                self.web_panel_view.setPage(QWebEnginePage(self.profile, self.web_panel_view))
            self.web_panel_view.setContextMenuPolicy(QtCore.Qt.NoContextMenu)
            self.web_panel_view.setFocusPolicy(QtCore.Qt.ClickFocus)
            self.web_panel_view.setAttribute(QtCore.Qt.WA_TranslucentBackground, False)
            self.web_panel_view.show()

        def _ensure_web_grid(self) -> None:
            if self.web_grid is not None:
                return
            self.web_grid = WebGridOverlay(window)
            self.web_grid.hide()

        def _ensure_native_panel_key(self, key: str) -> QtWidgets.QWidget | None:
            if not key:
                return None
            existing = self.native_panels.get(key)
            if existing is not None:
                return existing
            # Use a top-level frameless tool window to avoid QtWebEngine child window issues.
            panel = QtWidgets.QWidget(None)
            panel.setWindowFlags(
                QtCore.Qt.Tool |
                QtCore.Qt.FramelessWindowHint
            )
            panel.setAttribute(QtCore.Qt.WA_NativeWindow, True)
            panel.setAttribute(QtCore.Qt.WA_TranslucentBackground, False)
            panel.setStyleSheet("background: #05070b;")
            panel.hide()
            self.native_panels[key] = panel
            return panel

        def _ensure_native_panel(self, app_id: str) -> QtWidgets.QWidget | None:
            return self._ensure_native_panel_key(app_id)

        @QtCore.Slot(result=str)
        def list_native_apps(self) -> str:
            if not self.native_host:
                return "[]"
            try:
                return json.dumps(self.native_host.list_apps(), ensure_ascii=False)
            except Exception:
                return "[]"

        @QtCore.Slot(str, int, result=str)
        def find_native_app(self, query: str, limit: int) -> str:
            if not self.native_host:
                return "[]"
            try:
                hits = self.native_host.find_apps(query, limit or 20)
                return json.dumps(hits, ensure_ascii=False)
            except Exception:
                return "[]"

        @QtCore.Slot(str, str, str, str, result=str)
        def launch_native_app(self, cmd: str, args_json: str, cwd: str, name: str) -> str:
            if not self.native_host:
                err = self.native_import_error or "Native host not available"
                return json.dumps({"id": "", "error": err}, ensure_ascii=False)
            args = []
            if args_json:
                try:
                    parsed = json.loads(args_json)
                    if isinstance(parsed, list):
                        args = [str(a) for a in parsed if a is not None]
                except Exception:
                    args = [a for a in args_json.split(" ") if a]
            app_id, err = self.native_host.launch(cmd, args, cwd or None, name or None)
            return json.dumps({"id": app_id or "", "error": err or ""}, ensure_ascii=False)

        @QtCore.Slot(str, str, str, str, result=str)
        def register_native_app(self, cmd: str, args_json: str, cwd: str, name: str) -> str:
            if not self.native_host:
                err = self.native_import_error or "Native host not available"
                return json.dumps({"id": "", "error": err}, ensure_ascii=False)
            args: list[str] = []
            if args_json:
                try:
                    parsed = json.loads(args_json)
                    if isinstance(parsed, list):
                        args = [str(a) for a in parsed if a is not None]
                except Exception:
                    args = [a for a in args_json.split(" ") if a]
            app_id, err = self.native_host.register(cmd, args, cwd or None, name or None, auto_attach=True)
            return json.dumps({"id": app_id or "", "error": err or ""}, ensure_ascii=False)

        @QtCore.Slot(str, result=str)
        def list_native_windows(self, app_id: str) -> str:
            if not self.native_host:
                return "[]"
            try:
                wins = self.native_host.list_windows(app_id)
                return json.dumps(wins, ensure_ascii=False)
            except Exception:
                return "[]"

        @QtCore.Slot(str, int, result=str)
        def wait_native_windows(self, app_id: str, timeout_ms: int) -> str:
            if not self.native_host:
                return "[]"
            try:
                ms = max(0, int(timeout_ms or 0))
                timeout_s = min(30.0, max(1.0, ms / 1000.0)) if ms else 8.0
                wins = self.native_host.wait_for_window(app_id, timeout_s=timeout_s)
                return json.dumps(wins, ensure_ascii=False)
            except Exception:
                return "[]"

        @QtCore.Slot(str, str, result=bool)
        def attach_native_window(self, app_id: str, window_id: str) -> bool:
            """Attach native window to a panel and embed it in the workbench."""
            if not self.native_host:
                return False
            panel = self._ensure_native_panel(app_id)
            if not panel:
                return False
            try:
                result = self.native_host.attach(app_id, window_id, int(panel.winId()))
                if result:
                    panel.show()
                    panel.raise_()
                    # Force immediate resize to the panel's current size
                    dpr = self._device_scale()
                    pw = int(round(max(1, panel.width()) * dpr))
                    ph = int(round(max(1, panel.height()) * dpr))
                    self.native_host.resize(app_id, pw, ph)
                return result
            except Exception as e:
                print(f"[ATTACH] Error: {e}")
                return False

        @QtCore.Slot(str, str, str, result=bool)
        def attach_native_window_multi(self, app_id: str, window_id: str, attach_id: str) -> bool:
            """Attach native window to a panel and embed it in the workbench."""
            if not self.native_host:
                return False
            panel = self._ensure_native_panel_key(f"attach:{attach_id}")
            if not panel:
                return False
            try:
                result = self.native_host.attach_multi(attach_id, app_id, window_id, int(panel.winId()))
                if result:
                    panel.show()
                    panel.raise_()
                    # Force immediate resize to the panel's current size
                    dpr = self._device_scale()
                    pw = int(round(max(1, panel.width()) * dpr))
                    ph = int(round(max(1, panel.height()) * dpr))
                    self.native_host.resize_multi(attach_id, pw, ph)
                return result
            except Exception as e:
                print(f"[ATTACH_MULTI] Error: {e}")
                return False

        @QtCore.Slot(str, result=bool)
        def detach_native_window(self, app_id: str) -> bool:
            if not self.native_host:
                return False
            ok = bool(self.native_host.detach(app_id))
            panel = self.native_panels.get(app_id)
            if panel:
                panel.hide()
            return ok

        @QtCore.Slot(str, result=bool)
        def detach_native_window_multi(self, attach_id: str) -> bool:
            if not self.native_host:
                return False
            ok = bool(self.native_host.detach_multi(attach_id))
            if ok:
                key = f"attach:{attach_id}"
                panel = self.native_panels.pop(key, None)
                if panel:
                    panel.hide()
            return ok

        @QtCore.Slot(str, result=bool)
        def close_native_app(self, app_id: str) -> bool:
            if not self.native_host:
                return False
            detached_ids = []
            try:
                detached_ids = self.native_host.detach_all_for_app(app_id)
            except Exception:
                detached_ids = []
            ok = self.native_host.close(app_id)
            panel = self.native_panels.get(app_id)
            if panel:
                panel.hide()
            for attach_id in detached_ids:
                if attach_id == app_id:
                    continue
                key = f"attach:{attach_id}"
                attach_panel = self.native_panels.pop(key, None)
                if attach_panel:
                    attach_panel.hide()
            return bool(ok)

        @QtCore.Slot(str, result=str)
        def relaunch_native_app(self, app_id: str) -> str:
            if not self.native_host:
                return json.dumps({"ok": False, "error": "Native host not available"}, ensure_ascii=False)
            ok, err = self.native_host.relaunch(app_id)
            return json.dumps({"ok": bool(ok), "error": err or ""}, ensure_ascii=False)

        @QtCore.Slot(str, result=bool)
        def delete_native_app(self, app_id: str) -> bool:
            if not self.native_host:
                return False
            detached_ids = []
            try:
                detached_ids = self.native_host.detach_all_for_app(app_id)
            except Exception:
                detached_ids = []
            ok = bool(self.native_host.delete(app_id, terminate=True))
            panel = self.native_panels.pop(app_id, None)
            if panel:
                panel.hide()
            for attach_id in detached_ids:
                if attach_id == app_id:
                    continue
                key = f"attach:{attach_id}"
                attach_panel = self.native_panels.pop(key, None)
                if attach_panel:
                    attach_panel.hide()
            return ok

        @QtCore.Slot(str, int, int, int, int)
        def set_native_rect(self, app_id: str, x: int, y: int, w: int, h: int) -> None:
            """Sync native window to panel position when user drags/resizes panel."""
            panel = self._ensure_native_panel(app_id)
            if not panel or not self.view:
                return
            if self.native_host and not self.native_host.is_attached(app_id):
                panel.hide()
                return
            try:
                # JS gives viewport (web view) coords in CSS pixels.
                # Convert to global screen coords using the web view's global origin.
                origin = self.view.mapToGlobal(QtCore.QPoint(0, 0))
                lw = max(1, int(w))
                lh = max(1, int(h))
                lx = int(origin.x() + int(x))
                ly = int(origin.y() + int(y))

                # Clamp to avoid insane sizes
                if lw > 10000 or lh > 10000:
                    return

                # Position the native host panel widget
                panel.setGeometry(lx, ly, lw, lh)
                panel.show()
                panel.raise_()

                # Resize the embedded native window in physical pixels
                if self.native_host:
                    dpr = self._device_scale()
                    pw = int(round(lw * dpr))
                    ph = int(round(lh * dpr))
                    if pw > 10000 or ph > 10000:
                        return
                    self.native_host.resize(app_id, pw, ph)
            except Exception as e:
                print(f"[SET_NATIVE] Error: {e}")

        @QtCore.Slot(str, int, int, int, int)
        def set_native_rect_multi(self, attach_id: str, x: int, y: int, w: int, h: int) -> None:
            """Sync native window to panel position when user drags/resizes panel."""
            if not self.native_host or not self.view:
                return
            if not self.native_host.is_attached_multi(attach_id):
                panel = self.native_panels.get(f"attach:{attach_id}")
                if panel:
                    panel.hide()
                return
            try:
                lw = max(1, int(w))
                lh = max(1, int(h))
                origin = self.view.mapToGlobal(QtCore.QPoint(0, 0))
                lx = int(origin.x() + int(x))
                ly = int(origin.y() + int(y))
                if lw > 10000 or lh > 10000:
                    return
                panel = self._ensure_native_panel_key(f"attach:{attach_id}")
                if panel:
                    panel.setGeometry(lx, ly, lw, lh)
                    panel.show()
                    panel.raise_()

                dpr = self._device_scale()
                pw = int(round(lw * dpr))
                ph = int(round(lh * dpr))
                if pw > 10000 or ph > 10000:
                    return
                self.native_host.resize_multi(attach_id, pw, ph)
            except Exception as e:
                print(f"[SET_NATIVE_MULTI] Error: {e}")

        @QtCore.Slot(str)
        def show_native_panel(self, app_id: str) -> None:
            panel = self._ensure_native_panel(app_id)
            if panel:
                geom = panel.geometry()
                print(f"[SHOW_NATIVE] app_id={app_id} geometry={geom.x()},{geom.y()}+{geom.width()}x{geom.height()}")
                panel.show()
                panel.raise_()
                print(f"[SHOW_NATIVE] panel visible={panel.isVisible()}")

        @QtCore.Slot(str)
        def hide_native_panel(self, app_id: str) -> None:
            panel = self.native_panels.get(app_id)
            if panel:
                print(f"[HIDE_NATIVE] app_id={app_id}")
                panel.hide()

        @QtCore.Slot(str)
        def hide_native_panel_multi(self, attach_id: str) -> None:
            key = f"attach:{attach_id}"
            panel = self.native_panels.get(key)
            if panel:
                panel.hide()

        @QtCore.Slot(str, result=bool)
        def focus_native_app(self, app_id: str) -> bool:
            if not self.native_host:
                return False
            return bool(self.native_host.focus(app_id))

        @QtCore.Slot(str, result=bool)
        def focus_native_multi(self, attach_id: str) -> bool:
            if not self.native_host:
                return False
            return bool(self.native_host.focus_multi(attach_id))

        @QtCore.Slot(str)
        def open_url(self, url: str) -> None:
            if not url:
                return
            self._ensure_browser_dock()
            if self.browser_view:
                self.browser_view.setUrl(QtCore.QUrl(url))

        @QtCore.Slot(str)
        def click_text(self, text: str) -> None:
            if not text:
                return
            self._ensure_browser_dock()
            if not self.browser_view:
                return
            safe = text.replace("'", "\\'")
            script = (
                "(function(){"
                "const t='" + safe + "';"
                "const els=[...document.querySelectorAll('a,button,input,div,span')];"
                "const el=els.find(e=>((e.innerText||e.value||'').trim().includes(t)));"
                "if(el){el.click();return 'clicked';}"
                "return 'not found';"
                "})()"
            )
            self.browser_view.page().runJavaScript(script)

        @QtCore.Slot(str)
        def type_text(self, text: str) -> None:
            self._ensure_browser_dock()
            if not self.browser_view:
                return
            safe = text.replace("'", "\\'")
            script = (
                "(function(){"
                "const t='" + safe + "';"
                "const el=document.activeElement||document.querySelector('input,textarea,[contenteditable=\"true\"]');"
                "if(!el){return 'no target';}"
                "if('value' in el){el.focus();el.value=t;el.dispatchEvent(new Event('input',{bubbles:true}));return 'typed';}"
                "el.textContent=t;return 'typed';"
                "})()"
            )
            self.browser_view.page().runJavaScript(script)

        @QtCore.Slot()
        def open_media(self) -> None:
            if not MULTIMEDIA_OK:
                self.mediaStatus.emit("QtMultimedia not available")
                return
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                window,
                'Open media',
                str(BASE_DIR),
                'Media Files (*.mp3 *.mp4 *.wav *.m4a *.mov *.mkv);;All Files (*)'
            )
            if not path:
                return
            self._ensure_media_dock()
            if self.media_player:
                self.media_player.setSource(QtCore.QUrl.fromLocalFile(path))
                self.media_player.play()
                self.mediaStatus.emit(f"Playing: {Path(path).name}")

        @QtCore.Slot()
        def play_media(self) -> None:
            if self.media_player:
                self.media_player.play()

        @QtCore.Slot()
        def pause_media(self) -> None:
            if self.media_player:
                self.media_player.pause()

        @QtCore.Slot()
        def stop_media(self) -> None:
            if self.media_player:
                self.media_player.stop()

        def _ensure_media_dock(self) -> None:
            if self.media_dock is not None:
                self.media_dock.show()
                return
            self.media_dock = QtWidgets.QDockWidget('Media', window)
            self.media_video = QVideoWidget(self.media_dock)
            self.media_dock.setWidget(self.media_video)
            self.media_dock.setFloating(True)
            window.addDockWidget(QtCore.Qt.RightDockWidgetArea, self.media_dock)
            self.media_dock.resize(640, 420)
            self.media_dock.show()
            self.media_player = QMediaPlayer(self.media_dock)
            self.media_audio = QAudioOutput(self.media_dock)
            self.media_player.setAudioOutput(self.media_audio)
            self.media_player.setVideoOutput(self.media_video)

        def _ensure_browser_dock(self) -> None:
            if self.browser_dock is None:
                self.browser_dock = QtWidgets.QDockWidget('Browser', window)
                self.browser_view = QWebEngineView(self.browser_dock)
                if self.profile is not None:
                    self.browser_view.setPage(QWebEnginePage(self.profile, self.browser_view))
                self.browser_dock.setWidget(self.browser_view)
                self.browser_dock.setAllowedAreas(QtCore.Qt.RightDockWidgetArea)
                self.browser_dock.setFloating(False)
                window.addDockWidget(QtCore.Qt.RightDockWidgetArea, self.browser_dock)
                self.browser_dock.resize(720, 520)
                self.browser_dock.show()

        @QtCore.Slot(str, str)
        def open_app(self, project_dir: str, run_cmd: str) -> None:
            if not project_dir:
                self.appStatus.emit("Missing app path.")
                _audit("open_app_error", reason="missing_path")
                return
            if not run_cmd:
                self.appStatus.emit("No run command provided.")
                _audit("open_app_error", path=str(project_dir), reason="missing_run_cmd")
                return
            # Normalize and (if needed) bootstrap environment for Windows server apps.
            # Run heavy work in a background thread to avoid freezing the UI.
            rc = run_cmd.strip()
            need_uvicorn = False
            venv_py = None
            if sys.platform.startswith("win"):
                need_uvicorn = " uvicorn " in f" {rc} " or rc.lower().startswith("uvicorn ") or "-m uvicorn" in rc.lower()
                venv_py = Path(project_dir) / ".venv" / "Scripts" / "python.exe"

            # Extract/allocate a port and inject only if missing
            def _alloc_port() -> int:
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    sock.bind(("127.0.0.1", 0))
                    p = sock.getsockname()[1]
                    sock.close()
                    return int(p)
                except Exception:
                    return 0

            def _extract_port(cmd: str) -> int:
                try:
                    text = (cmd or "")
                    patterns = [
                        r"--listen\s*=[^\s:]+:(\d+)",
                        r"--listen\s+[^\s:]+:(\d+)",
                        r"--bind\s*=[^\s:]+:(\d+)",
                        r"--bind\s+[^\s:]+:(\d+)",
                        r"-b\s+[^\s:]+:(\d+)",
                        r"--port\s*=(\d+)",
                        r"--port\s+(\d+)",
                        r"-p\s+(\d+)",
                    ]
                    for pat in patterns:
                        m = re.search(pat, text, flags=re.IGNORECASE)
                        if m:
                            val = int(m.group(1))
                            if 0 < val < 65536:
                                return val
                except Exception:
                    pass
                return 0

            desired_port = _extract_port(rc)
            port = desired_port or _alloc_port()

            def _do_launch(final_cmd: str) -> None:
                proc = QtCore.QProcess(self)
                proc.setWorkingDirectory(project_dir)
                if sys.platform.startswith("win"):
                    program = "cmd"; args = ["/c", final_cmd]
                else:
                    program = "/bin/sh"; args = ["-c", final_cmd]
                proc.setProgram(program)
                proc.setArguments(args)
                proc.readyReadStandardOutput.connect(lambda: self._handle_app_output(proc))
                proc.readyReadStandardError.connect(lambda: self._handle_app_output(proc))
                proc.finished.connect(lambda *_: self._handle_app_finished(proc))
                proc.start()
                self.app_processes.append(proc)
                self.app_paths[proc] = project_dir
                self.appStatus.emit(f"Launching app: {project_dir}")
                self.appEvent.emit(project_dir, f"Launching app: {project_dir}")
                _audit("open_app_launch", path=str(project_dir), cmd=final_cmd)
                # Proactively publish the expected URL so the UI can try to embed while waiting for logs
                if port:
                    try:
                        self.appUrl.emit(project_dir, f"http://127.0.0.1:{port}")
                    except Exception:
                        pass

            if sys.platform.startswith("win") and need_uvicorn:
                # Bootstrap in a thread
                def worker() -> None:
                    try:
                        self.appStatus.emit("Preparing app environment (this may take a minute)…")
                        _audit("open_app_prepare", path=str(project_dir))
                        # Ensure uvicorn is available in the global interpreter as a reliable fallback
                        try:
                            subprocess.run([sys.executable, "-m", "pip", "install", "uvicorn", "fastapi"], cwd=project_dir, check=False)
                        except Exception:
                            pass
                        _audit("open_app_prepared", path=str(project_dir), venv=str(venv_py) if venv_py else "")
                        # Rebuild command to use venv python if available
                        uv_idx = rc.lower().find("uvicorn")
                        uvicorn_and_args = rc[uv_idx:] if uv_idx != -1 else "uvicorn"
                        if uvicorn_and_args.lower().startswith("uvicorn"):
                            uvicorn_and_args = uvicorn_and_args[len("uvicorn"):].lstrip()
                        # Force host/port if not already set
                        hp_port = desired_port or port or 0
                        hostport = f"--host 127.0.0.1 --port {hp_port}" if hp_port else ""
                        # Always use the global interpreter to avoid venv path issues
                        final_cmd = f'"{sys.executable}" -m uvicorn {uvicorn_and_args} {hostport}'.strip()
                        # Inject PORT env for frameworks that read it, but only if not already present
                        if port and "set PORT=" not in rc and "PORT=" not in rc:
                            final_cmd = f"set PORT={hp_port}&& " + final_cmd if hp_port else final_cmd
                    except Exception:
                        final_cmd = rc
                    # Launch back on the GUI thread
                    QtCore.QTimer.singleShot(0, lambda: _do_launch(final_cmd))

                threading.Thread(target=worker, daemon=True).start()
            else:
                # Windows: fix brittle venv python paths and prefer global interpreter for server.py
                final_rc = rc
                if sys.platform.startswith("win"):
                    try:
                        rc_low = rc.lower()
                        server_py = (Path(project_dir) / "server.py").resolve()
                        bad_venv = (".venv\\scripts\\python.exe" in rc_low) or (".venv/scripts/python.exe" in rc_low) or (".venvscriptspython.exe" in rc_low)
                        if server_py.exists() and (bad_venv or "server.py" in rc_low):
                            # Build command with global python and quoted server path
                            final_rc = f'"{sys.executable}" -u "{server_py}"'
                    except Exception:
                        final_rc = rc
                # Prefix command with PORT only if not already provided and port known
                if port and "PORT=" not in final_rc and "set PORT=" not in final_rc and "--port" not in final_rc and " -p " not in final_rc:
                    if sys.platform.startswith("win"):
                        final_rc = f"set PORT={port}&& {final_rc}"
                    else:
                        final_rc = f"PORT={port} {final_rc}"
                _do_launch(final_rc)

        @QtCore.Slot(str)
        def stop_app(self, project_dir: str) -> None:
            if not project_dir:
                self.appStatus.emit("Missing app path.")
                return
            stopped = False
            for proc in list(self.app_processes):
                if proc.workingDirectory() == project_dir:
                    proc.terminate()
                    stopped = True
            if stopped:
                self.appStatus.emit(f"Stopping app: {project_dir}")
                self.appEvent.emit(project_dir, f"Stopping app: {project_dir}")
                _audit("stop_app", path=str(project_dir))
            else:
                self.appStatus.emit("No matching app process.")

        def _handle_app_output(self, proc: QtCore.QProcess) -> None:
            data = bytes(proc.readAllStandardOutput()).decode("utf-8", errors="replace")
            data += bytes(proc.readAllStandardError()).decode("utf-8", errors="replace")
            if not data:
                return
            msg = data.strip()
            self.appStatus.emit(msg)
            project_dir = self.app_paths.get(proc, proc.workingDirectory())
            if project_dir:
                self.appEvent.emit(project_dir, msg)
            match = re.search(r"https?://(?:127\\.0\\.0\\.1|localhost)[:\\d/\\.-]*", data)
            if match:
                url = match.group(0)
                if project_dir:
                    self.appUrl.emit(project_dir, url)
                    _audit("app_url_detected", path=str(project_dir), url=url)

        def _handle_app_finished(self, proc: QtCore.QProcess) -> None:
            project_dir = self.app_paths.get(proc, proc.workingDirectory())
            self.appStatus.emit("App process exited.")
            if project_dir:
                self.appEvent.emit(project_dir, "App process exited.")

    channel = QWebChannel(view.page())
    host = HostBridge(window, view, profile)
    channel.registerObject('host', host)
    view.page().setWebChannel(channel)

    def handle_download(download: Any) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            window,
            'Save download',
            str(BASE_DIR / download.suggestedFileName()),
            'All Files (*)'
        )
        if not path:
            download.cancel()
            return
        download.setPath(path)
        download.accept()

    view.page().profile().downloadRequested.connect(handle_download)

    qurl = QtCore.QUrl(f"http://127.0.0.1:{web_port}/index.html")
    query = QtCore.QUrlQuery()
    query.addQueryItem("bridge_url", url)
    query.addQueryItem("bridge_token", token)
    qurl.setQuery(query)
    view.setUrl(qurl)
    window.show()

    rc = app.exec()
    try:
        proc.terminate()
    except Exception:
        pass
    try:
        web_server.shutdown()
    except Exception:
        pass
    return rc


if __name__ == '__main__':
    raise SystemExit(main())
