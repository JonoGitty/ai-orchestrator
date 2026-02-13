#!/usr/bin/env python3
"""
Deprecated GUI (legacy). This file is retained only for backward compatibility.
Use the new StarkyGUI desktop:
  /starkygui           # launches PySide6 StarkyGUI
  /starkygui install   # installs PySide6
"""
import sys
print("This GUI is deprecated. Please run '/starkygui' to launch the new StarkyGUI desktop.")
sys.exit(0)
        vl = QtWidgets.QVBoxLayout(central)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.addWidget(topBar)
        vl.addWidget(split, 1)
        self.setCentralWidget(central)

        # Worker in thread
        self.worker = OrchestratorWorker()
        self.thread = QtCore.QThread(self)
        self.worker.moveToThread(self.thread)
        self.thread.start()

        # Wire signals
        self.runBtn.clicked.connect(self._on_run_clicked)
        self.stopBtn.clicked.connect(self.worker.stop)
        self.viewToggle.toggled.connect(self._toggle_view)
        self.openUrlBtn.clicked.connect(self._prompt_open_url)

        self.worker.log.connect(self._append_log)
        self.worker.projectReady.connect(self._on_project_ready)
        self.worker.serverUrl.connect(self._on_server_url)

    def closeEvent(self, e):
        try:
            self.worker.stop()
        except Exception:
            pass
        try:
            # Gracefully stop the worker thread to avoid QThread warnings/crash
            self.thread.quit()
            self.thread.wait(3000)
        except Exception:
            pass
        super().closeEvent(e)

    @QtCore.Slot()
    def _on_run_clicked(self) -> None:
        text = self.prompt.text().strip()
        if not text:
            return
        # Default policy A; could prompt later if needed
        QtCore.QMetaObject.invokeMethod(
            self.worker,
            "generate_and_run",
            QtCore.Qt.QueuedConnection,
            QtCore.Q_ARG(str, text),
            QtCore.Q_ARG(str, "A"),
        )

    @QtCore.Slot(bool)
    def _toggle_view(self, checked: bool) -> None:
        self.web.setVisible(checked)
        self.viewToggle.setText("Hide Webview" if checked else "Show Webview")

    @QtCore.Slot(str)
    def _append_log(self, text: str) -> None:
        try:
            self.log.moveCursor(QtGui.QTextCursor.End)
        except Exception:
            pass
        self.log.insertPlainText(text)
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    @QtCore.Slot(str, str)
    def _on_project_ready(self, project_dir: str, run_cmd: str) -> None:
        self._append_log(f"\nProject ready: {project_dir}\nRun: {run_cmd}\n")

    @QtCore.Slot(str)
    def _on_server_url(self, url: str) -> None:
        self._append_log(f"\nDetected URL: {url}\n")
        try:
            self.web.load(QtCore.QUrl(url))
        except Exception:
            pass

    @QtCore.Slot()
    def _prompt_open_url(self) -> None:
        url, ok = QtWidgets.QInputDialog.getText(self, "Open URL", "URL:")
        if ok and url.strip():
            try:
                self.web.load(QtCore.QUrl(url.strip()))
            except Exception:
                pass


def main() -> None:
    # Ensure base dir on sys.path
    sys.path.insert(0, str(BASE_DIR))
    app = QtWidgets.QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
