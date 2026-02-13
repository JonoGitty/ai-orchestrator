#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from PySide6 import QtCore, QtGui, QtWidgets
try:
    from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
    from PySide6.QtMultimediaWidgets import QVideoWidget
    MULTIMEDIA_OK = True
except Exception:
    MULTIMEDIA_OK = False

BASE_DIR = Path(__file__).resolve().parents[1]
BRIDGE_SCRIPT = BASE_DIR / 'orchestrator_bridge' / 'server.py'

THEME = {
    'bg': '#0b0f17',
    'bg_alt': '#111826',
    'panel': 'rgba(255,255,255,0.05)',
    'panel_border': 'rgba(255,255,255,0.10)',
    'text': '#e8f3ff',
    'muted': '#9fb4c8',
    'energy': '#00e5ff',
    'energy_dim': 'rgba(0,229,255,0.15)',
    'accent': '#ffb347',
    'danger': '#ff6b6b',
    'panel_dark': 'rgba(8,12,20,0.75)',
    'panel_edge': 'rgba(0,229,255,0.18)',
    'panel_edge_soft': 'rgba(255,255,255,0.06)',
}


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


def http_json(method: str, url: str, token: str, payload: dict | None = None) -> Any:
    import urllib.request
    import urllib.error
    data = None
    if payload is not None:
        data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(url=url, data=data, method=method, headers={
        'Content-Type': 'application/json', 'Authorization': f'Bearer {token}'
    })
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = resp.read().decode('utf-8', errors='replace')
        if not body:
            return None
        try:
            return json.loads(body)
        except Exception:
            return body


class ApprovalStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.session_allow: set[str] = set()
        try:
            self.always: set[str] = set(json.loads(path.read_text()))
        except Exception:
            self.always = set()

    def save(self) -> None:
        try:
            self.path.write_text(json.dumps(sorted(self.always)))
        except Exception:
            pass

    def key(self, cmd_str: str, cwd: str) -> str:
        return f"{cmd_str}|{cwd}"


class CanvasArea(QtWidgets.QMdiArea):
    def drawBackground(self, painter: QtGui.QPainter, rect: QtCore.QRectF) -> None:
        painter.save()
        grad = QtGui.QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, QtGui.QColor('#0b0f17'))
        grad.setColorAt(1.0, QtGui.QColor('#101824'))
        painter.fillRect(rect, grad)
        grid = QtGui.QColor(10, 20, 32, 60)
        painter.setPen(grid)
        step = 36
        left = int(rect.left()) - (int(rect.left()) % step)
        top = int(rect.top()) - (int(rect.top()) % step)
        for x in range(left, int(rect.right()), step):
            painter.drawLine(x, int(rect.top()), x, int(rect.bottom()))
        for y in range(top, int(rect.bottom()), step):
            painter.drawLine(int(rect.left()), y, int(rect.right()), y)
        painter.restore()


class TitleBar(QtWidgets.QFrame):
    def __init__(self, panel: 'PanelWidget') -> None:
        super().__init__()
        self.panel = panel
        self._drag_pos: Optional[QtCore.QPoint] = None
        self._start_pos: Optional[QtCore.QPoint] = None

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.LeftButton and self.panel.subwindow:
            self._drag_pos = event.globalPosition().toPoint()
            self._start_pos = self.panel.subwindow.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._drag_pos and self._start_pos and self.panel.subwindow:
            delta = event.globalPosition().toPoint() - self._drag_pos
            self.panel.subwindow.move(self._start_pos + delta)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        self._drag_pos = None
        self._start_pos = None
        super().mouseReleaseEvent(event)


class ResizeHandle(QtWidgets.QFrame):
    def __init__(self, panel: 'PanelWidget') -> None:
        super().__init__()
        self.panel = panel
        self._drag_pos: Optional[QtCore.QPoint] = None
        self._start_size: Optional[QtCore.QSize] = None
        self.setCursor(QtCore.Qt.SizeFDiagCursor)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.LeftButton and self.panel.subwindow:
            self._drag_pos = event.globalPosition().toPoint()
            self._start_size = self.panel.subwindow.size()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._drag_pos and self._start_size and self.panel.subwindow:
            delta = event.globalPosition().toPoint() - self._drag_pos
            new_w = max(260, self._start_size.width() + delta.x())
            new_h = max(200, self._start_size.height() + delta.y())
            self.panel.subwindow.resize(new_w, new_h)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        self._drag_pos = None
        self._start_size = None
        super().mouseReleaseEvent(event)


class PanelWidget(QtWidgets.QFrame):
    closeRequested = QtCore.Signal()

    def __init__(self, title: str) -> None:
        super().__init__()
        self.subwindow: Optional[QtWidgets.QMdiSubWindow] = None
        self.setObjectName('panelRoot')
        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.title_bar = TitleBar(self)
        self.title_bar.setObjectName('panelTitleBar')
        title_layout = QtWidgets.QHBoxLayout(self.title_bar)
        title_layout.setContentsMargins(8, 6, 8, 6)
        self.title_label = QtWidgets.QLabel(title)
        self.title_label.setObjectName('panelTitle')
        btn_close = QtWidgets.QPushButton('×')
        btn_close.setObjectName('panelClose')
        btn_close.setFixedSize(24, 24)
        btn_close.clicked.connect(self.closeRequested.emit)
        title_layout.addWidget(self.title_label)
        title_layout.addStretch(1)
        title_layout.addWidget(btn_close)

        self.body = QtWidgets.QFrame()
        self.body.setObjectName('panelBody')
        body_layout = QtWidgets.QVBoxLayout(self.body)
        body_layout.setContentsMargins(6, 6, 6, 6)
        body_layout.setSpacing(8)

        self.resize_handle = ResizeHandle(self)
        self.resize_handle.setObjectName('panelResize')
        self.resize_handle.setFixedSize(16, 16)

        layout.addWidget(self.title_bar, 0, 0)
        layout.addWidget(self.body, 1, 0)
        layout.addWidget(self.resize_handle, 2, 0, QtCore.Qt.AlignRight | QtCore.Qt.AlignBottom)
        layout.setRowStretch(1, 1)

    def set_subwindow(self, sub: QtWidgets.QMdiSubWindow) -> None:
        self.subwindow = sub

    def set_body(self, widget: QtWidgets.QWidget) -> None:
        layout = self.body.layout()
        assert layout is not None
        layout.addWidget(widget)

class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, bridge_url: str, token: str, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.bridge_url = bridge_url
        self.token = token
        self.setWindowTitle('StarkyGUI — AI Orchestrator')
        self.resize(1200, 750)
        self.allow_store = ApprovalStore(BASE_DIR / 'runtime' / 'starkygui_allowlist.json')
        self.current_run: Optional[str] = None
        self.next_idx: int = 0
        self.run_index: dict[str, dict] = {}
        self.run_poll_timer: Optional[QtCore.QTimer] = None
        self.approval_queue: list[dict] = []
        self.current_approval: Optional[dict] = None
        self.subwindows: dict[str, QtWidgets.QMdiSubWindow] = {}
        self.window_manager: Optional[QtWidgets.QMdiSubWindow] = None
        self.last_prompt: str = ''
        self.layout_mode: str = 'auto'

        # Core widgets
        self._build_ui()
        self.poll_timer = QtCore.QTimer(self)
        self.poll_timer.setInterval(800)
        self.poll_timer.timeout.connect(self._poll)
        self.run_poll_timer = QtCore.QTimer(self)
        self.run_poll_timer.setInterval(2000)
        self.run_poll_timer.timeout.connect(self._refresh_runs)
        self.run_poll_timer.start()

    def _build_ui(self) -> None:
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        v = QtWidgets.QVBoxLayout(central)
        v.setContentsMargins(12, 12, 12, 12)
        v.setSpacing(10)

        top_bar = QtWidgets.QFrame()
        top_bar.setObjectName('topBar')
        top_layout = QtWidgets.QHBoxLayout(top_bar)
        top_layout.setContentsMargins(14, 12, 14, 12)
        top_layout.setSpacing(12)

        logo_wrap = QtWidgets.QWidget()
        logo_layout = QtWidgets.QVBoxLayout(logo_wrap)
        logo_layout.setContentsMargins(0, 0, 0, 0)
        logo = QtWidgets.QLabel('StarkyGUI')
        logo.setObjectName('logo')
        slogan = QtWidgets.QLabel('powered by AI Orchestrate — the ultimate AI integrated computer controller')
        slogan.setWordWrap(True)
        slogan.setObjectName('slogan')
        logo_layout.addWidget(logo)
        logo_layout.addWidget(slogan)

        mission_wrap = QtWidgets.QWidget()
        mission_layout = QtWidgets.QHBoxLayout(mission_wrap)
        mission_layout.setContentsMargins(0, 0, 0, 0)
        self.txtCmd = QtWidgets.QLineEdit()
        self.txtCmd.setObjectName('missionInput')
        self.txtCmd.setPlaceholderText('What would you like me to do?')
        self.btnRun = QtWidgets.QPushButton('Run')
        self.btnRun.setObjectName('primaryBtn')
        self.btnRun.clicked.connect(self._start_run)
        mission_layout.addWidget(self.txtCmd, 1)
        mission_layout.addWidget(self.btnRun)

        actions_wrap = QtWidgets.QWidget()
        actions_layout = QtWidgets.QHBoxLayout(actions_wrap)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        self.btnPanels = QtWidgets.QToolButton()
        self.btnPanels.setText('Panels')
        self.btnPanels.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        panels_menu = QtWidgets.QMenu(self)
        panels_menu.addAction('Run view', self._show_run_view_panel)
        panels_menu.addAction('Runs', self._show_runs_panel)
        panels_menu.addAction('Media', self._show_media_panel)
        panels_menu.addAction('Workspace', self._show_workspace_panel)
        arrange_menu = panels_menu.addMenu('Arrange')
        arrange_menu.addAction('Auto', lambda: self._auto_arrange_panels('auto'))
        arrange_menu.addAction('Side by side', lambda: self._auto_arrange_panels('side'))
        arrange_menu.addAction('Stack', lambda: self._auto_arrange_panels('stack'))
        arrange_menu.addAction('Grid', lambda: self._auto_arrange_panels('grid'))
        panels_menu.addSeparator()
        panels_menu.addAction('Export report', self._export_report)
        self.btnPanels.setMenu(panels_menu)
        self.btnDetails = QtWidgets.QPushButton('Details')
        self.btnDetails.setObjectName('ghostBtn')
        self.btnDetails.setCheckable(True)
        self.btnDetails.toggled.connect(self._toggle_status_strip)
        actions_layout.addWidget(self.btnPanels)
        actions_layout.addWidget(self.btnDetails)

        top_layout.addWidget(logo_wrap)
        top_layout.addWidget(mission_wrap, 1)
        self.lblStatus = QtWidgets.QLabel('Ready')
        self.lblStatus.setObjectName('statusPill')
        top_layout.addWidget(self.lblStatus)
        top_layout.addWidget(actions_wrap)
        v.addWidget(top_bar)

        self.statusStrip = QtWidgets.QFrame()
        self.statusStrip.setObjectName('statusStrip')
        status_layout = QtWidgets.QHBoxLayout(self.statusStrip)
        status_layout.setContentsMargins(12, 6, 12, 6)
        status_layout.setSpacing(16)
        self.lblBridge = QtWidgets.QLabel(self.bridge_url)
        self.lblRun = QtWidgets.QLabel('—')
        status_layout.addWidget(QtWidgets.QLabel('Bridge'))
        status_layout.addWidget(self.lblBridge)
        status_layout.addSpacing(12)
        status_layout.addWidget(QtWidgets.QLabel('Run'))
        status_layout.addWidget(self.lblRun)
        status_layout.addStretch(1)
        self.statusStrip.setVisible(False)
        v.addWidget(self.statusStrip)

        self.canvas = CanvasArea()
        self.canvas.setObjectName('canvas')
        self.canvas.setViewMode(QtWidgets.QMdiArea.SubWindowView)
        self.canvas.setOption(QtWidgets.QMdiArea.DontMaximizeSubWindowOnActivation, True)
        v.addWidget(self.canvas, 1)

        self._build_run_view_panel()
        self._build_runs_panel()
        self._build_media_panel()
        self._build_window_manager_panel()

        # In-app approval modal
        self.approvalOverlay = QtWidgets.QFrame(self)
        self.approvalOverlay.setObjectName('approvalOverlay')
        self.approvalOverlay.setVisible(False)
        overlay_layout = QtWidgets.QVBoxLayout(self.approvalOverlay)
        overlay_layout.setContentsMargins(0, 0, 0, 0)
        overlay_layout.addStretch(1)
        self.approvalCard = QtWidgets.QFrame()
        self.approvalCard.setObjectName('approvalCard')
        card_layout = QtWidgets.QVBoxLayout(self.approvalCard)
        title = QtWidgets.QLabel('Action approval required')
        title.setObjectName('approvalTitle')
        self.lblApprovalCmd = QtWidgets.QLabel('Command: —')
        self.lblApprovalCmd.setWordWrap(True)
        self.lblApprovalCwd = QtWidgets.QLabel('CWD: —')
        self.lblApprovalRisk = QtWidgets.QLabel('Risk: —')
        card_layout.addWidget(title)
        card_layout.addWidget(self.lblApprovalCmd)
        card_layout.addWidget(self.lblApprovalCwd)
        card_layout.addWidget(self.lblApprovalRisk)
        btn_row = QtWidgets.QHBoxLayout()
        self.btnAllowOnce = QtWidgets.QPushButton('Allow once')
        self.btnAllowSession = QtWidgets.QPushButton('Allow for session')
        self.btnAlwaysAllow = QtWidgets.QPushButton('Always allow')
        self.btnDeny = QtWidgets.QPushButton('Deny')
        self.btnManageAllow = QtWidgets.QPushButton('Manage allowlist')
        self.btnAllowOnce.clicked.connect(lambda: self._resolve_current_approval('once'))
        self.btnAllowSession.clicked.connect(lambda: self._resolve_current_approval('session'))
        self.btnAlwaysAllow.clicked.connect(lambda: self._resolve_current_approval('always'))
        self.btnDeny.clicked.connect(lambda: self._resolve_current_approval('deny'))
        self.btnManageAllow.clicked.connect(self._open_allowlist_manager)
        btn_row.addWidget(self.btnAllowOnce)
        btn_row.addWidget(self.btnAllowSession)
        btn_row.addWidget(self.btnAlwaysAllow)
        btn_row.addWidget(self.btnDeny)
        card_layout.addLayout(btn_row)
        card_layout.addWidget(self.btnManageAllow)
        overlay_layout.addWidget(self.approvalCard, 0, QtCore.Qt.AlignHCenter)
        overlay_layout.addStretch(1)

        # Subtle ping overlay
        self.ping = QtWidgets.QLabel(self)
        self.ping.setObjectName('ping')
        self.ping.setVisible(False)

        # Style (dark, glassy-ish)
        self._apply_theme()

    def _build_run_view_panel(self) -> None:
        run_view = QtWidgets.QWidget()
        run_layout = QtWidgets.QVBoxLayout(run_view)
        run_layout.setContentsMargins(8, 8, 8, 8)

        pipeline_wrap = QtWidgets.QFrame()
        pipeline_wrap.setObjectName('pipelineWrap')
        pipeline_v = QtWidgets.QVBoxLayout(pipeline_wrap)
        pipeline_title = QtWidgets.QLabel('Pipeline')
        pipeline_title.setObjectName('sectionTitle')
        self.pipeline = QtWidgets.QFlowLayout() if hasattr(QtWidgets, 'QFlowLayout') else QtWidgets.QHBoxLayout()
        self.pipelineBox = QtWidgets.QWidget()
        self.pipelineBox.setLayout(self.pipeline)
        pipeline_v.addWidget(pipeline_title)
        pipeline_v.addWidget(self.pipelineBox)
        run_layout.addWidget(pipeline_wrap)

        tabs = QtWidgets.QTabWidget()
        self.outputs = QtWidgets.QTextEdit()
        self.outputs.setReadOnly(True)
        self.console = QtWidgets.QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setPlaceholderText('Console / Trace')
        tabs.addTab(self.outputs, 'Outputs')
        tabs.addTab(self.console, 'Console')
        run_layout.addWidget(tabs, 1)

        actions = QtWidgets.QHBoxLayout()
        self.btnExport = QtWidgets.QPushButton('Export Run Report')
        self.btnExport.clicked.connect(self._export_report)
        actions.addStretch(1)
        actions.addWidget(self.btnExport)
        run_layout.addLayout(actions)

        panel = PanelWidget('Run view')
        panel.set_body(run_view)
        self._create_panel('run_view', panel, QtCore.QSize(560, 520))

    def _build_runs_panel(self) -> None:
        runs = QtWidgets.QWidget()
        runs_v = QtWidgets.QVBoxLayout(runs)
        runs_v.setContentsMargins(8, 8, 8, 8)

        runs_title = QtWidgets.QLabel('Runs')
        runs_title.setObjectName('sectionTitle')
        run_filters = QtWidgets.QHBoxLayout()
        self.runFilter = QtWidgets.QLineEdit()
        self.runFilter.setPlaceholderText('Filter by id/status')
        self.runFilter.textChanged.connect(self._refresh_runs)
        self.runStatus = QtWidgets.QComboBox()
        self.runStatus.addItems(['All', 'running', 'success', 'failed'])
        self.runStatus.currentIndexChanged.connect(self._refresh_runs)
        run_filters.addWidget(self.runFilter, 1)
        run_filters.addWidget(self.runStatus)
        self.runList = QtWidgets.QListWidget()
        self.runList.itemDoubleClicked.connect(self._attach_selected_run)
        self.runList.currentItemChanged.connect(self._update_run_details)
        run_actions = QtWidgets.QHBoxLayout()
        self.btnAttach = QtWidgets.QPushButton('Attach')
        self.btnAttach.clicked.connect(self._attach_selected_run)
        self.btnRefreshRuns = QtWidgets.QPushButton('Refresh')
        self.btnRefreshRuns.clicked.connect(self._refresh_runs)
        run_actions.addWidget(self.btnAttach)
        run_actions.addWidget(self.btnRefreshRuns)
        run_actions.addStretch(1)

        details_wrap = QtWidgets.QFrame()
        details_wrap.setObjectName('detailsWrap')
        details_v = QtWidgets.QVBoxLayout(details_wrap)
        details_title = QtWidgets.QLabel('Run details')
        details_title.setObjectName('sectionTitle')
        details_form = QtWidgets.QFormLayout()
        self.lblRunStatus = QtWidgets.QLabel('—')
        self.lblRunStarted = QtWidgets.QLabel('—')
        self.lblRunEnded = QtWidgets.QLabel('—')
        self.lblRunExit = QtWidgets.QLabel('—')
        details_form.addRow('Status', self.lblRunStatus)
        details_form.addRow('Started', self.lblRunStarted)
        details_form.addRow('Ended', self.lblRunEnded)
        details_form.addRow('Exit', self.lblRunExit)
        details_v.addWidget(details_title)
        details_v.addLayout(details_form)

        runs_v.addWidget(runs_title)
        runs_v.addLayout(run_filters)
        runs_v.addWidget(self.runList, 1)
        runs_v.addLayout(run_actions)
        runs_v.addWidget(details_wrap)

        panel = PanelWidget('Runs')
        panel.set_body(runs)
        self._create_panel('runs', panel, QtCore.QSize(440, 520))

    def _build_window_manager_panel(self) -> None:
        mgr = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(mgr)
        v.setContentsMargins(8, 8, 8, 8)
        title = QtWidgets.QLabel('Workspace')
        title.setObjectName('sectionTitle')
        self.windowList = QtWidgets.QListWidget()
        self.windowList.itemDoubleClicked.connect(self._toggle_window_item)
        btn_row = QtWidgets.QHBoxLayout()
        btn_show = QtWidgets.QPushButton('Show')
        btn_hide = QtWidgets.QPushButton('Hide')
        btn_show.clicked.connect(lambda: self._toggle_window_item(self.windowList.currentItem(), force_show=True))
        btn_hide.clicked.connect(lambda: self._toggle_window_item(self.windowList.currentItem(), force_show=False))
        btn_row.addWidget(btn_show)
        btn_row.addWidget(btn_hide)
        btn_row.addStretch(1)
        v.addWidget(title)
        v.addWidget(self.windowList, 1)
        v.addLayout(btn_row)

        panel = PanelWidget('Workspace')
        panel.set_body(mgr)
        self.window_manager = self._create_panel('workspace', panel, QtCore.QSize(360, 420))
        self._refresh_window_manager()

    def _build_media_panel(self) -> None:
        media = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(media)
        v.setContentsMargins(8, 8, 8, 8)
        title = QtWidgets.QLabel('Media')
        title.setObjectName('sectionTitle')
        v.addWidget(title)

        controls = QtWidgets.QHBoxLayout()
        self.btnMediaOpen = QtWidgets.QPushButton('Open media')
        self.btnMediaPlay = QtWidgets.QPushButton('Play')
        self.btnMediaPause = QtWidgets.QPushButton('Pause')
        self.btnMediaStop = QtWidgets.QPushButton('Stop')
        controls.addWidget(self.btnMediaOpen)
        controls.addWidget(self.btnMediaPlay)
        controls.addWidget(self.btnMediaPause)
        controls.addWidget(self.btnMediaStop)
        controls.addStretch(1)
        v.addLayout(controls)

        self.mediaStatus = QtWidgets.QLabel('No media loaded')
        self.mediaStatus.setObjectName('mutedLabel')
        v.addWidget(self.mediaStatus)

        if MULTIMEDIA_OK:
            self.mediaPlayer = QMediaPlayer(self)
            self.mediaAudio = QAudioOutput(self)
            self.mediaPlayer.setAudioOutput(self.mediaAudio)
            self.mediaVideo = QVideoWidget()
            self.mediaPlayer.setVideoOutput(self.mediaVideo)
            v.addWidget(self.mediaVideo, 1)
            self.btnMediaOpen.clicked.connect(self._open_media_file)
            self.btnMediaPlay.clicked.connect(self.mediaPlayer.play)
            self.btnMediaPause.clicked.connect(self.mediaPlayer.pause)
            self.btnMediaStop.clicked.connect(self.mediaPlayer.stop)
        else:
            info = QtWidgets.QLabel('QtMultimedia not available on this system.')
            info.setWordWrap(True)
            v.addWidget(info)
            self.btnMediaOpen.setEnabled(False)
            self.btnMediaPlay.setEnabled(False)
            self.btnMediaPause.setEnabled(False)
            self.btnMediaStop.setEnabled(False)

        panel = PanelWidget('Media')
        panel.set_body(media)
        self._create_panel('media', panel, QtCore.QSize(520, 420))

    def _create_panel(self, key: str, panel: PanelWidget, size: QtCore.QSize) -> QtWidgets.QMdiSubWindow:
        sub = QtWidgets.QMdiSubWindow()
        sub.setWidget(panel)
        sub.setWindowTitle(panel.title_label.text())
        sub.setAttribute(QtCore.Qt.WA_DeleteOnClose, False)
        sub.setWindowFlags(sub.windowFlags() | QtCore.Qt.FramelessWindowHint)
        sub.setOption(QtWidgets.QMdiSubWindow.RubberBandResize, True)
        sub.setOption(QtWidgets.QMdiSubWindow.RubberBandMove, True)
        sub.resize(size)
        self.canvas.addSubWindow(sub)
        panel.set_subwindow(sub)
        panel.closeRequested.connect(lambda: self._hide_panel(key))
        sub.hide()
        self.subwindows[key] = sub
        return sub

    def _show_run_view_panel(self) -> None:
        sub = self.subwindows.get('run_view')
        if sub:
            self._show_subwindow(sub)

    def _show_runs_panel(self) -> None:
        sub = self.subwindows.get('runs')
        if sub:
            self._show_subwindow(sub)

    def _show_media_panel(self) -> None:
        sub = self.subwindows.get('media')
        if sub:
            self._show_subwindow(sub)

    def _show_workspace_panel(self) -> None:
        sub = self.subwindows.get('workspace')
        if sub:
            self._show_subwindow(sub)

    def _hide_panel(self, key: str) -> None:
        sub = self.subwindows.get(key)
        if not sub:
            return
        sub.hide()
        self._refresh_window_manager()

    def _refresh_window_manager(self) -> None:
        if not hasattr(self, 'windowList'):
            return
        self.windowList.clear()
        for key, sub in self.subwindows.items():
            label = sub.windowTitle()
            state = 'open' if sub.isVisible() else 'closed'
            item = QtWidgets.QListWidgetItem(f"{label} — {state}")
            item.setData(QtCore.Qt.UserRole, key)
            self.windowList.addItem(item)

    def _toggle_window_item(self, item: Optional[QtWidgets.QListWidgetItem], force_show: Optional[bool] = None) -> None:
        if not item:
            return
        key = item.data(QtCore.Qt.UserRole)
        sub = self.subwindows.get(key)
        if not sub:
            return
        want_show = force_show if force_show is not None else (not sub.isVisible())
        if want_show:
            self._show_subwindow(sub)
        else:
            sub.hide()
        self._refresh_window_manager()

    def _show_subwindow(self, sub: QtWidgets.QMdiSubWindow) -> None:
        was_hidden = not sub.isVisible()
        if was_hidden:
            sub.setWindowOpacity(0.0)
            sub.show()
            mode = None if self.layout_mode == 'auto' else self.layout_mode
            self._auto_arrange_panels(mode)
        sub.raise_()
        if was_hidden:
            end_geom = sub.geometry()
            start_geom = QtCore.QRect(end_geom)
            start_geom.setWidth(int(end_geom.width() * 0.92))
            start_geom.setHeight(int(end_geom.height() * 0.92))
            start_geom.moveCenter(end_geom.center())
            sub.setGeometry(start_geom)
            anim_geo = QtCore.QPropertyAnimation(sub, b'geometry', self)
            anim_geo.setDuration(200)
            anim_geo.setStartValue(start_geom)
            anim_geo.setEndValue(end_geom)
            anim_geo.setEasingCurve(QtCore.QEasingCurve.OutCubic)
            anim_geo.start(QtCore.QAbstractAnimation.DeleteWhenStopped)

        anim = QtCore.QPropertyAnimation(sub, b'windowOpacity', self)
        anim.setDuration(220)
        anim.setStartValue(sub.windowOpacity())
        anim.setEndValue(1.0)
        anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        anim.start(QtCore.QAbstractAnimation.DeleteWhenStopped)
        self._refresh_window_manager()

    def _toggle_status_strip(self, show: bool) -> None:
        self.statusStrip.setVisible(show)
        self._refresh_window_manager()

    def _set_status(self, text: str) -> None:
        self.lblStatus.setText(text)
        self.lblStatus.setStyleSheet(self.lblStatus.styleSheet())

    def _infer_layout_from_prompt(self) -> str:
        p = self.last_prompt.lower()
        if any(k in p for k in ['side by side', 'left and right', 'split', 'beside']):
            return 'side'
        if any(k in p for k in ['stack', 'vertical', 'top and bottom']):
            return 'stack'
        if any(k in p for k in ['grid', 'tiles', 'tile']):
            return 'grid'
        return 'auto'

    def _auto_arrange_panels(self, mode: Optional[str] = None) -> None:
        panels = [s for s in self.subwindows.values() if s.isVisible()]
        if not panels:
            return
        if mode == 'auto':
            self.layout_mode = 'auto'
            layout_mode = self._infer_layout_from_prompt()
        elif mode:
            self.layout_mode = mode
            layout_mode = mode
        else:
            layout_mode = self._infer_layout_from_prompt()
        rect = self.canvas.viewport().rect().adjusted(20, 20, -20, -20)
        if rect.width() <= 0 or rect.height() <= 0:
            return

        if layout_mode == 'side' or (layout_mode == 'auto' and len(panels) == 2):
            w = rect.width() // 2 - 8
            h = rect.height()
            for idx, sub in enumerate(panels[:2]):
                x = rect.left() + idx * (w + 16)
                sub.setGeometry(QtCore.QRect(x, rect.top(), w, h))
            return
        if layout_mode == 'stack':
            h = rect.height() // max(1, len(panels))
            for idx, sub in enumerate(panels):
                y = rect.top() + idx * h
                sub.setGeometry(QtCore.QRect(rect.left(), y, rect.width(), h))
            return

        if len(panels) == 1:
            w = int(rect.width() * 0.68)
            h = int(rect.height() * 0.68)
            x = rect.center().x() - w // 2
            y = rect.center().y() - h // 2
            panels[0].setGeometry(QtCore.QRect(x, y, w, h))
            return

        cols = 2 if len(panels) <= 4 else int((len(panels) ** 0.5) + 0.999)
        rows = (len(panels) + cols - 1) // cols
        cell_w = rect.width() // cols
        cell_h = rect.height() // rows
        for idx, sub in enumerate(panels):
            r = idx // cols
            c = idx % cols
            x = rect.left() + c * cell_w
            y = rect.top() + r * cell_h
            sub.setGeometry(QtCore.QRect(x, y, cell_w - 8, cell_h - 8))

    def _apply_theme(self) -> None:
        self.setStyleSheet(f'''
            QMainWindow {{ background-color: {THEME['bg']}; }}
            QLabel, QLineEdit, QPushButton, QTextEdit, QPlainTextEdit, QFrame, QListWidget, QToolButton, QComboBox, QTabWidget {{
                color: {THEME['text']};
                background: {THEME['panel']};
                border: 1px solid {THEME['panel_edge_soft']};
            }}
            #logo {{ font-size: 18px; font-weight: 700; letter-spacing: 0.6px; }}
            #slogan {{ color: {THEME['muted']}; font-size: 11px; }}
            #topBar {{ background: {THEME['panel_dark']}; border-radius: 14px; border: 1px solid {THEME['panel_edge']}; }}
            #missionInput {{
                padding: 10px;
                border-radius: 12px;
                font-size: 14px;
                background: rgba(6,10,18,0.85);
                border: 1px solid {THEME['panel_edge']};
            }}
            #statusPill {{
                background: rgba(6,12,20,0.75);
                border: 1px solid {THEME['panel_edge']};
                border-radius: 999px;
                padding: 4px 10px;
                color: {THEME['muted']};
            }}
            #statusStrip {{ background: {THEME['panel_dark']}; border-radius: 10px; }}
            #sectionTitle {{ color: {THEME['muted']}; letter-spacing: 0.6px; }}
            #detailsWrap {{ border-radius: 10px; }}
            #pipelineWrap {{ border-radius: 10px; }}
            #canvas {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #0b0f17, stop:1 #101824);
                border: 1px solid {THEME['panel_edge_soft']};
            }}
            #panelRoot {{
                background: {THEME['panel_dark']};
                border: 1px solid {THEME['panel_edge']};
                border-radius: 12px;
            }}
            #panelTitleBar {{
                background: rgba(8,12,20,0.85);
                border-bottom: 1px solid {THEME['panel_edge_soft']};
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
            }}
            #panelTitle {{ color: {THEME['muted']}; letter-spacing: 0.4px; }}
            #panelClose {{
                background: rgba(255,107,107,0.22);
                border: 1px solid rgba(255,107,107,0.5);
                border-radius: 12px;
                color: {THEME['text']};
                font-weight: 700;
            }}
            #panelBody {{ background: transparent; border: none; }}
            #panelResize {{
                background: rgba(0,229,255,0.15);
                border: 1px solid rgba(0,229,255,0.35);
                border-radius: 4px;
            }}
            #approvalOverlay {{ background: rgba(3, 6, 12, 0.65); }}
            #approvalCard {{
                background: {THEME['bg_alt']};
                border: 1px solid {THEME['panel_border']};
                border-radius: 12px;
                padding: 12px;
                min-width: 520px;
                max-width: 760px;
            }}
            #approvalTitle {{ font-size: 16px; font-weight: 600; }}
            #ping {{
                background: rgba(0,229,255,0.18);
                border: 1px solid rgba(0,229,255,0.35);
                border-radius: 999px;
                color: #9beaff; padding: 6px 12px;
                font-weight: 600;
            }}
            QPushButton {{
                background: rgba(10,16,26,0.8);
                color: {THEME['text']};
                font-weight: 600; padding: 6px 12px; border-radius: 10px;
                border: 1px solid {THEME['panel_edge_soft']};
            }}
            #primaryBtn {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {THEME['energy']}, stop:1 #0077ff);
                color: #00151b;
                border: 1px solid rgba(0,229,255,0.35);
            }}
            #ghostBtn {{
                background: rgba(10,16,26,0.4);
                border: 1px solid {THEME['panel_edge_soft']};
            }}
            QToolButton {{
                background: rgba(10,16,26,0.6);
                color: {THEME['text']};
                padding: 6px 12px;
                border-radius: 10px;
            }}
            QLineEdit {{ padding: 8px; border-radius: 10px; }}
            QTextEdit, QPlainTextEdit {{ border-radius: 10px; }}
            #mutedLabel {{ color: {THEME['muted']}; }}
            QTabWidget::pane {{ border: 1px solid {THEME['panel_edge_soft']}; border-radius: 10px; }}
            QTabBar::tab {{
                background: rgba(8,12,20,0.65);
                padding: 6px 10px;
                border: 1px solid {THEME['panel_edge_soft']};
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
            }}
        ''')

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.approvalOverlay:
            self.approvalOverlay.setGeometry(self.rect())
        if self.ping:
            m = 16
            self.ping.setGeometry(self.width()-320-m, m, 320, 36)

    def _start_run(self) -> None:
        prompt = self.txtCmd.text().strip()
        if not prompt:
            return
        self.last_prompt = prompt
        try:
            self._set_status('Submitting request…')
            obj = http_json('POST', f'{self.bridge_url}/v1/run', self.token, { 'prompt': prompt })
            run_id = (obj or {}).get('run_id')
            if run_id:
                self.current_run = run_id
                self.next_idx = 0
                self.lblRun.setText(run_id)
                self.console.clear(); self.outputs.clear(); self._clear_pipeline()
                self.poll_timer.start()
                self._refresh_runs()
                self._set_status(f'Run started: {run_id}')
                self._show_ping('request submitted')
        except Exception as e:
            self._set_status('Run failed')
            QtWidgets.QMessageBox.critical(self, 'Run error', str(e))

    def _open_media_file(self) -> None:
        if not MULTIMEDIA_OK:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            'Open media',
            str(BASE_DIR),
            'Media Files (*.mp3 *.mp4 *.wav *.m4a *.mov *.mkv);;All Files (*)'
        )
        if not path:
            return
        url = QtCore.QUrl.fromLocalFile(path)
        self.mediaPlayer.setSource(url)
        self.mediaPlayer.play()
        name = os.path.basename(path)
        self.mediaStatus.setText(f'Playing: {name}')
        self._set_status('Media playback started')

    def _add_pipeline_chip(self, text: str) -> None:
        lab = QtWidgets.QLabel(text)
        lab.setStyleSheet('QLabel { padding: 4px 8px; border-radius: 12px; background: rgba(0,229,255,.12); border: 1px solid rgba(0,229,255,.25); color: #9beaff; }')
        if isinstance(self.pipeline, QtWidgets.QHBoxLayout):
            self.pipeline.addWidget(lab)
        else:
            self.pipeline.addWidget(lab)

    def _clear_pipeline(self) -> None:
        layout = self.pipeline
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

    def _poll(self) -> None:
        if not self.current_run:
            return
        try:
            obj = http_json('GET', f'{self.bridge_url}/v1/runs/{self.current_run}/events?since={self.next_idx}', self.token)
            events = (obj or {}).get('events') or []
            self.next_idx = int((obj or {}).get('next') or self.next_idx)
            for e in events:
                self._handle_event(e)
        except Exception:
            # stop polling on error; could add retry/backoff later
            self.poll_timer.stop()

    def _refresh_runs(self) -> None:
        try:
            obj = http_json('GET', f'{self.bridge_url}/v1/runs', self.token)
            runs = (obj or {}).get('runs') or []
            selected = self.runList.currentItem()
            selected_id = selected.data(QtCore.Qt.UserRole) if selected else None
            self.runList.clear()
            self.run_index = {r.get('run_id'): r for r in runs if r.get('run_id')}
            text_filter = self.runFilter.text().strip().lower()
            status_filter = self.runStatus.currentText()
            for r in sorted(runs, key=lambda x: x.get('started') or '', reverse=True):
                rid = r.get('run_id')
                status = r.get('status', 'unknown')
                started = r.get('started', '')
                label = f"{rid} — {status} {started}"
                hay = f"{rid} {status} {started}".lower()
                if text_filter and text_filter not in hay:
                    continue
                if status_filter != 'All' and status_filter != status:
                    continue
                item = QtWidgets.QListWidgetItem(label)
                item.setData(QtCore.Qt.UserRole, rid)
                self.runList.addItem(item)
                if selected_id and rid == selected_id:
                    item.setSelected(True)
            self._update_run_details(self.runList.currentItem())
        except Exception:
            pass

    def _attach_selected_run(self) -> None:
        item = self.runList.currentItem()
        if not item:
            return
        run_id = item.data(QtCore.Qt.UserRole)
        if not run_id:
            return
        self.current_run = str(run_id)
        self.next_idx = 0
        self.lblRun.setText(str(run_id))
        self.console.clear(); self.outputs.clear(); self._clear_pipeline()
        self.poll_timer.start()

    def _update_run_details(self, item: Optional[QtWidgets.QListWidgetItem]) -> None:
        if not item:
            self.lblRunStatus.setText('—')
            self.lblRunStarted.setText('—')
            self.lblRunEnded.setText('—')
            self.lblRunExit.setText('—')
            return
        rid = item.data(QtCore.Qt.UserRole)
        run = self.run_index.get(rid, {})
        self.lblRunStatus.setText(str(run.get('status', '—')))
        self.lblRunStarted.setText(str(run.get('started', '—')))
        self.lblRunEnded.setText(str(run.get('ended', '—')))
        self.lblRunExit.setText(str(run.get('exit_code', '—')))

    def _handle_event(self, e: dict) -> None:
        t = (e.get('timestamp') or '')
        stage = e.get('stage') or e.get('type') or ''
        msg = e.get('message') or ''
        if e.get('type') == 'approval_request':
            self._handle_approval(e); return
        if stage == 'log':
            self.console.appendPlainText(msg)
        elif stage in ('start','plan','generate','install','run','tests','finalize','end'):
            self._add_pipeline_chip(stage)
            if msg:
                self.outputs.append(f"[{t}] {stage}: {msg}")
            self._show_ping(stage)
        elif stage == 'error':
            self.outputs.append(f"❌ {msg}")

    def _handle_approval(self, e: dict) -> None:
        cmd_str = e.get('cmd_str') or ''
        cwd = e.get('cwd') or ''
        req_id = e.get('id')
        key = self.allow_store.key(cmd_str, cwd)
        if key in self.allow_store.always or key in self.allow_store.session_allow:
            try:
                http_json('POST', f'{self.bridge_url}/v1/approve_decision', self.token, { 'id': req_id, 'allow': True })
            except Exception:
                pass
            return
        self._enqueue_approval(e)

    def _enqueue_approval(self, e: dict) -> None:
        self.approval_queue.append(e)
        self._show_next_approval()

    def _show_next_approval(self) -> None:
        if self.current_approval or not self.approval_queue:
            return
        self.current_approval = self.approval_queue.pop(0)
        cmd_str = self.current_approval.get('cmd_str') or ''
        cwd = self.current_approval.get('cwd') or ''
        risk = self.current_approval.get('risk', 'medium')
        self.lblApprovalCmd.setText(f"Command: {cmd_str}")
        self.lblApprovalCwd.setText(f"CWD: {cwd}")
        self.lblApprovalRisk.setText(f"Risk: {risk}")
        self.approvalOverlay.setVisible(True)

    def _resolve_current_approval(self, mode: str) -> None:
        if not self.current_approval:
            return
        e = self.current_approval
        cmd_str = e.get('cmd_str') or ''
        cwd = e.get('cwd') or ''
        req_id = e.get('id')
        key = self.allow_store.key(cmd_str, cwd)
        allow = False
        if mode == 'once':
            allow = True
        elif mode == 'session':
            self.allow_store.session_allow.add(key)
            allow = True
        elif mode == 'always':
            self.allow_store.always.add(key)
            self.allow_store.save()
            allow = True
        else:
            allow = False
        try:
            http_json('POST', f'{self.bridge_url}/v1/approve_decision', self.token, { 'id': req_id, 'allow': bool(allow) })
        except Exception:
            pass
        self.current_approval = None
        self.approvalOverlay.setVisible(False)
        self._show_next_approval()

    def _show_ping(self, text: str) -> None:
        self.ping.setText(f"  {text.upper()}  ")
        self.ping.setVisible(True)
        self.ping.setStyleSheet(self.ping.styleSheet())
        QtCore.QTimer.singleShot(1400, lambda: self.ping.setVisible(False))

    def _open_allowlist_manager(self) -> None:
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle('Allowlist manager')
        dlg.resize(600, 320)
        v = QtWidgets.QVBoxLayout(dlg)
        info = QtWidgets.QLabel('Always-allow entries')
        info.setObjectName('sectionTitle')
        v.addWidget(info)
        lst = QtWidgets.QListWidget()
        for key in sorted(self.allow_store.always):
            lst.addItem(key)
        v.addWidget(lst, 1)
        btns = QtWidgets.QHBoxLayout()
        btn_remove = QtWidgets.QPushButton('Remove selected')
        btn_clear = QtWidgets.QPushButton('Clear all')
        btn_close = QtWidgets.QPushButton('Close')
        btns.addWidget(btn_remove)
        btns.addWidget(btn_clear)
        btns.addStretch(1)
        btns.addWidget(btn_close)
        v.addLayout(btns)

        def remove_selected() -> None:
            items = lst.selectedItems()
            if not items:
                return
            for it in items:
                key = it.text()
                if key in self.allow_store.always:
                    self.allow_store.always.remove(key)
            self.allow_store.save()
            for it in items:
                lst.takeItem(lst.row(it))

        def clear_all() -> None:
            self.allow_store.always.clear()
            self.allow_store.save()
            lst.clear()

        btn_remove.clicked.connect(remove_selected)
        btn_clear.clicked.connect(clear_all)
        btn_close.clicked.connect(dlg.accept)
        dlg.exec()

    def _export_report(self) -> None:
        if not self.current_run:
            QtWidgets.QMessageBox.information(self, 'Export', 'No active run')
            return
        # fetch all events
        next_idx = 0; events: list[dict] = []
        while True:
            obj = http_json('GET', f'{self.bridge_url}/v1/runs/{self.current_run}/events?since={next_idx}', self.token)
            ev = (obj or {}).get('events') or []
            next_idx = int((obj or {}).get('next') or next_idx)
            events.extend(ev)
            if not ev:
                break
        lines = [f"# Run Report {self.current_run}"]
        if events:
            lines.append(f"Started: {events[0].get('timestamp','')}")
        lines.append('')
        lines.append('## Timeline')
        for e in events:
            lines.append(f"- [{e.get('timestamp','')}] {e.get('stage') or e.get('type')}: {e.get('message','')}")
        out_dir = BASE_DIR / 'runs' / self.current_run
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / 'report.md').write_text("\n".join(lines), encoding='utf-8')
        QtWidgets.QMessageBox.information(self, 'Export', f'Report saved: {out_dir / "report.md"}')


def main() -> int:
    try:
        url, token, proc = start_bridge()
    except Exception as e:
        print(f"Bridge start failed: {e}")
        return 1
    app = QtWidgets.QApplication(sys.argv)
    w = MainWindow(url, token)
    w.show()
    rc = app.exec()
    try:
        proc.terminate()
    except Exception:
        pass
    return rc


if __name__ == '__main__':
    raise SystemExit(main())
