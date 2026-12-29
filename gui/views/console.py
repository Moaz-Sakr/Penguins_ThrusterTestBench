"""Collapsible serial console at the bottom of the window."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

import theme
from controller import BenchController, Level
from protocol import ThrustMode
from simulator import INJECTIONS
from views import icons
from views.widgets import button, label

MAX_LINES = 2000  # Older lines are dropped


class ConsoleDrawer(QFrame):
    """Collapsed it shows the last message, opened the complete traffic and a command line.

    In mock mode the bar also has the simulated scale value and the fault selection.
    """

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self.setObjectName("consoleBar")

        self._toggle = button("Serial console", "ghost")
        self._toggle.setCheckable(True)
        self._toggle.toggled.connect(self._set_open)
        self._last = label("", "muted")
        self._scale = label("", "mono")
        self._scale.setToolTip("Simulated scale display, type this value as reading")
        self._inject_label = label("Inject fault", "muted")
        self._inject = QComboBox()
        self._inject.setFixedWidth(190)
        for name, text in INJECTIONS.items():
            self._inject.addItem(text, name)
        self._inject.currentIndexChanged.connect(lambda: controller.inject(self._inject.currentData()))
        bar = QHBoxLayout()
        bar.setSpacing(10)
        bar.addWidget(self._toggle)
        bar.addWidget(self._last, 1)
        bar.addWidget(self._scale)
        bar.addSpacing(10)
        bar.addWidget(self._inject_label)
        bar.addWidget(self._inject)

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(MAX_LINES)
        self._log.setFixedHeight(150)
        self._telemetry = QCheckBox("Show telemetry and heartbeat")
        self._input = QLineEdit()
        self._input.setProperty("numeric", True)
        self._input.setPlaceholderText("Raw command, e.g. PING")
        self._input.returnPressed.connect(self._send)
        send = button("Send")
        send.clicked.connect(self._send)
        clear = button("Clear")
        clear.clicked.connect(self._log.clear)
        entry = QHBoxLayout()
        entry.setSpacing(10)
        entry.addWidget(self._input, 1)
        entry.addWidget(send)
        entry.addWidget(clear)
        entry.addWidget(self._telemetry)
        self._drawer = QWidget()
        drawer = QVBoxLayout(self._drawer)
        drawer.setContentsMargins(0, 0, 0, 6)
        drawer.setSpacing(8)
        drawer.addWidget(self._log)
        drawer.addLayout(entry)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 2, 14, 3)
        layout.setSpacing(4)
        layout.addLayout(bar)
        layout.addWidget(self._drawer)
        self._set_open(False)

        controller.console_line.connect(self._on_line)
        controller.notice.connect(self._on_notice)
        controller.changed.connect(self._refresh)
        controller.telemetry_received.connect(self._show_simulated_scale)
        self._refresh()

    def _set_open(self, is_open: bool) -> None:
        self._drawer.setVisible(is_open)
        self._toggle.setIcon(icons.icon("chevron_down" if is_open else "chevron_up"))
        if is_open:
            self._scroll_to_end()

    def _refresh(self) -> None:
        mock = self._controller.simulated and self._controller.online
        self._scale.setVisible(mock and self._controller.uses_scale)
        self._inject_label.setVisible(mock)
        self._inject.setVisible(mock)
        load_cell = self._inject.model().item(self._inject.findData("load_cell_off"))
        load_cell.setEnabled(self._controller.config.thrust_mode is ThrustMode.HX711)
        if not mock and self._inject.currentIndex():
            self._inject.setCurrentIndex(0)

    def _show_simulated_scale(self) -> None:
        grams = self._controller.simulated_scale_g
        if grams is not None:
            self._scale.setText(f"Scale {round(grams):6d} g")

    def _on_line(self, direction: str, line: str) -> None:
        """Adds a line. Telemetry and heartbeats are left out unless the box is checked."""
        routine = line == "HB" or line.startswith("TEL,")
        if routine and not self._telemetry.isChecked():
            return
        bar = self._log.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 4
        self._log.appendPlainText(f"{self._stamp()}  {direction}  {line}")
        if follow:
            self._scroll_to_end()

    def _scroll_to_end(self) -> None:
        self._log.moveCursor(QTextCursor.MoveOperation.End)
        self._log.moveCursor(QTextCursor.MoveOperation.StartOfLine)
        self._log.ensureCursorVisible()

    def _on_notice(self, level: Level, text: str) -> None:
        self._last.setText(f"{self._stamp()[:8]}  {text}")
        theme.restyle(self._last, tone="" if level is Level.INFO else level.value)
        self._log.appendPlainText(f"{self._stamp()}  -  {text}")

    def _send(self) -> None:
        if line := self._input.text().strip():
            self._controller.send_raw(line)
            self._input.clear()

    @staticmethod
    def _stamp() -> str:
        return datetime.now().strftime("%H:%M:%S.%f")[:-3]
