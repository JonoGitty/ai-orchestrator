"""
Native Window Manager - manages independent native windows within StarkyGUI workbench.
Windows float freely, are movable/resizable, with optional grid snapping.
No forced embedding or attachment - just window management.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
import os
import sys

IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes
    
    user32 = ctypes.windll.user32
    SetWindowPos = user32.SetWindowPos
    GetWindowRect = user32.GetWindowRect
    IsWindowVisible = user32.IsWindowVisible
    ShowWindow = user32.ShowWindow
    SetForegroundWindow = user32.SetForegroundWindow
    
    SWP_NOZORDER = 0x0004
    SWP_FRAMECHANGED = 0x0020


class NativeWindowManager:
    """Manages native windows as independent floating windows in workbench."""
    
    def __init__(self, base_dir: Path):
        self.base_dir = base_dir
        self.managed_windows: dict[str, dict[str, Any]] = {}  # hwnd -> window info
        self.grid_config = {
            "enabled": False,
            "cell_size": 32,
            "show_lines": False,
        }
    
    def register_window(self, app_id: str, hwnd: int, title: str = "") -> None:
        """Register a native window as managed by workbench."""
        if not IS_WINDOWS:
            return
        
        try:
            hwnd_int = int(hwnd)
            rect = wintypes.RECT()
            if GetWindowRect(wintypes.HWND(hwnd_int), ctypes.byref(rect)):
                self.managed_windows[str(hwnd_int)] = {
                    "app_id": app_id,
                    "hwnd": hwnd_int,
                    "title": title,
                    "x": rect.left,
                    "y": rect.top,
                    "width": rect.right - rect.left,
                    "height": rect.bottom - rect.top,
                    "registered_at": time.time(),
                }
                print(f"[NATIVE_WM] Registered window {app_id}: HWND={hex(hwnd_int)} at ({rect.left},{rect.top})")
        except Exception as e:
            print(f"[NATIVE_WM] Register failed: {e}")
    
    def move_window(self, hwnd: int, x: int, y: int) -> bool:
        """Move a managed window to new position."""
        if not IS_WINDOWS:
            return False
        
        try:
            hwnd_int = int(hwnd)
            rect = wintypes.RECT()
            if GetWindowRect(wintypes.HWND(hwnd_int), ctypes.byref(rect)):
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                SetWindowPos(
                    wintypes.HWND(hwnd_int),
                    None,
                    int(x), int(y), w, h,
                    SWP_NOZORDER | SWP_FRAMECHANGED
                )
                # Update tracking
                if str(hwnd_int) in self.managed_windows:
                    self.managed_windows[str(hwnd_int)]["x"] = x
                    self.managed_windows[str(hwnd_int)]["y"] = y
                print(f"[NATIVE_WM] Moved HWND {hex(hwnd_int)} to ({x},{y})")
                return True
        except Exception as e:
            print(f"[NATIVE_WM] Move failed: {e}")
        return False
    
    def resize_window(self, hwnd: int, width: int, height: int) -> bool:
        """Resize a managed window."""
        if not IS_WINDOWS:
            return False
        
        try:
            hwnd_int = int(hwnd)
            rect = wintypes.RECT()
            if GetWindowRect(wintypes.HWND(hwnd_int), ctypes.byref(rect)):
                SetWindowPos(
                    wintypes.HWND(hwnd_int),
                    None,
                    rect.left, rect.top,
                    max(1, int(width)), max(1, int(height)),
                    SWP_NOZORDER | SWP_FRAMECHANGED
                )
                # Update tracking
                if str(hwnd_int) in self.managed_windows:
                    self.managed_windows[str(hwnd_int)]["width"] = width
                    self.managed_windows[str(hwnd_int)]["height"] = height
                print(f"[NATIVE_WM] Resized HWND {hex(hwnd_int)} to {width}x{height}")
                return True
        except Exception as e:
            print(f"[NATIVE_WM] Resize failed: {e}")
        return False
    
    def unregister_window(self, hwnd: int) -> None:
        """Unregister a window (closed or detached)."""
        hwnd_str = str(int(hwnd))
        if hwnd_str in self.managed_windows:
            del self.managed_windows[hwnd_str]
            print(f"[NATIVE_WM] Unregistered HWND {hex(int(hwnd))}")
    
    def get_managed_windows(self) -> list[dict[str, Any]]:
        """Get list of all managed windows."""
        return list(self.managed_windows.values())
    
    def set_grid_config(self, enabled: bool = False, cell_size: int = 32, show_lines: bool = False) -> None:
        """Configure grid overlay."""
        self.grid_config["enabled"] = enabled
        self.grid_config["cell_size"] = cell_size
        self.grid_config["show_lines"] = show_lines
