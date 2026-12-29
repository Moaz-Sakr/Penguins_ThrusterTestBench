"""Top bar shown on every page: link controls, system state, RESET and E-STOP."""

from __future__ import annotations

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QPushButton

from controller import BenchController, Link
from serial_worker import available_ports
from views.widgets import STATE_NAMES, STATE_TONES, StatusPill, button, label, separator, set_available

# Parts of the port descriptions of common Arduino boards and clones
LIKELY_ARDUINO = ("arduino", "ch340", "usb-serial", "usb serial", "cp210", "ftdi")


class Header(QFrame):
    """E-STOP is never disabled, not even without a connection."""

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self.setObjectName("header")
        self.setFixedHeight(50)

        self._title = label("", "pageTitle")
        self._ports = QComboBox()
        self._ports.setFixedWidth(200)
        self._ports.setPlaceholderText("Simulator")
        self._ports.setToolTip("Serial port of the Arduino")
        self._refresh_ports = button("Refresh")
        self._refresh_ports.setToolTip("Search serial ports again")
        self._refresh_ports.clicked.connect(self.reload_ports)
        self._connect = button("Connect", "primary")
        self._connect.setFixedWidth(100)
        self._connect.clicked.connect(self._on_connect)
        self._state = StatusPill()
        self._state.setFixedWidth(134)  # Fits the longest state, so the bar never shifts
        self._reset = button("RESET")
        self._reset.setToolTip("Clears latched faults once their cause is gone")
        self._reset.clicked.connect(controller.reset_faults)
        self._estop = QPushButton("E-STOP")
        self._estop.setObjectName("estop")
        self._estop.setToolTip("Neutral at once, latches fault, disarms. Shortcut: Esc")
        self._estop.pressed.connect(controller.emergency_stop)  # On press, not on release
        QShortcut(QKeySequence("Esc"), self, activated=controller.emergency_stop)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 7, 14, 7)
        layout.setSpacing(8)
        layout.addWidget(self._title)
        layout.addStretch()
        layout.addWidget(self._ports)
        layout.addWidget(self._refresh_ports)
        layout.addWidget(self._connect)
        layout.addWidget(separator())
        layout.addWidget(self._state)
        layout.addWidget(self._reset)
        layout.addWidget(separator())
        layout.addSpacing(6)
        layout.addWidget(self._estop)

        controller.changed.connect(self._refresh)
        self.reload_ports()
        self._refresh()

    def set_title(self, title: str) -> None:
        self._title.setText(title)

    def reload_ports(self) -> None:
        """Keeps the selected port if it still exists, otherwise prefers a likely Arduino."""
        selected = self._ports.currentData()
        ports = available_ports()
        self._ports.clear()
        for device, description in ports:
            name = description.replace(f"({device})", "").strip()
            self._ports.addItem(f"{device}  {name}" if name and name != "n/a" else device, device)
        if not ports:
            self._ports.addItem("No serial port", None)
        index = self._ports.findData(selected) if selected else -1
        if index < 0:
            index = next(
                (i for i, (_, text) in enumerate(ports) if any(hint in text.lower() for hint in LIKELY_ARDUINO)), 0
            )
        self._ports.setCurrentIndex(index)
        self._refresh()

    def _on_connect(self) -> None:
        controller = self._controller
        if controller.link is not Link.OFFLINE:
            controller.disconnect_link()
        elif port := self._ports.currentData():
            controller.connect_serial(port)

    def _refresh(self) -> None:
        controller = self._controller
        offline = controller.link is Link.OFFLINE
        if controller.simulated and not offline:
            self._ports.setCurrentIndex(-1)  # Shows the placeholder
        elif self._ports.currentIndex() < 0:
            self._ports.setCurrentIndex(0)
        self._ports.setEnabled(offline)
        self._refresh_ports.setEnabled(offline)
        self._connect.setText("Connect" if offline else "Disconnect")
        set_available(
            self._connect,
            "NO SERIAL PORT \u2014 Plug in controller, click Refresh." if offline and not self._ports.currentData() else "",
            "" if offline else "Stops motor, disarms, closes port",
        )
        self._reset.setEnabled(controller.online)

        if controller.link is Link.CONNECTING:
            self._state.set("CONNECTING", "warn")
        elif controller.state is None:
            self._state.set("DISCONNECTED" if offline else "WAITING", "" if offline else "warn")
        elif controller.telemetry_stale:
            self._state.set("NO DATA", "danger")
        else:
            name = STATE_NAMES.get(controller.state, controller.state.name)
            self._state.set(name, STATE_TONES.get(controller.state, ""))
