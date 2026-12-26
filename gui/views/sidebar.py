"""Left sidebar: brand, navigation and the link status card."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QVBoxLayout

import theme
from controller import BenchController, Link
from protocol import PROTOCOL_VERSION
from views import icons
from views.widgets import Card, Dot, ToggleSwitch, button, label

WIDTH = 220
LOGO_HEIGHT = 38
HEARTBEAT_REST = "#5034D399"  # theme.OK_TEXT at 31 % opacity
NAVIGATION = (
    ("MONITOR", (("dashboard", "Live Dashboard"), ("manual", "Manual Control"))),
    ("TESTING", (("config", "Test Config"), ("sessions", "Sessions & Compare"))),
)


class Sidebar(QFrame):
    """Emits page_selected and mock_toggled, MainWindow carries them out."""

    page_selected = Signal(int)
    mock_toggled = Signal(bool)

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self.setObjectName("sidebar")
        self.setFixedWidth(WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 16, 12, 14)
        layout.setSpacing(4)
        layout.addLayout(self._build_brand())

        self._buttons = QButtonGroup(self)
        for section, pages in NAVIGATION:
            layout.addSpacing(18)
            heading = label(section, "section")
            heading.setContentsMargins(12, 0, 0, 4)
            layout.addWidget(heading)
            for icon_name, title in pages:
                item = button("  " + title.replace("&", "&&"), "nav")
                item.setIcon(icons.nav_icon(icon_name))
                item.setCheckable(True)
                self._buttons.addButton(item, len(self._buttons.buttons()))
                layout.addWidget(item)
        self._buttons.button(0).setChecked(True)
        self._buttons.idClicked.connect(self.page_selected)

        layout.addStretch()
        layout.addWidget(self._build_status_card())
        controller.changed.connect(self._refresh)
        controller.heartbeat_sent.connect(self._on_heartbeat)
        self._refresh()

    def _build_brand(self) -> QHBoxLayout:
        logo = QLabel()
        image = QPixmap(str(theme.ASSETS / "penguins_logo.png"))
        ratio = self.devicePixelRatioF()
        image = image.scaledToHeight(round(LOGO_HEIGHT * ratio), Qt.TransformationMode.SmoothTransformation)
        image.setDevicePixelRatio(ratio)
        logo.setPixmap(image)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label("Team Penguins", "brand"))
        names.addWidget(label("Thruster Bench", "muted"))
        brand = QHBoxLayout()
        brand.setContentsMargins(6, 0, 0, 0)
        brand.setSpacing(10)
        brand.addWidget(logo)
        brand.addLayout(names, 1)
        return brand

    def _build_status_card(self) -> Card:
        card = Card(margin=12)
        card.body.setSpacing(9)
        self._heartbeat_dot = Dot()
        self._heartbeat_text = label("", "mono")
        self._mock = ToggleSwitch()
        self._mock.setToolTip("Runs the app against a simulated controller")
        self._mock.toggled.connect(self.mock_toggled)
        self._pulse = QTimer(self)
        self._pulse.setSingleShot(True)
        self._pulse.timeout.connect(lambda: self._heartbeat_dot.set_color(HEARTBEAT_REST))

        for name, widgets in (
            ("Protocol", (label(PROTOCOL_VERSION, "mono"),)),
            ("Heartbeat", (self._heartbeat_dot, self._heartbeat_text)),
            ("Mock mode", (self._mock,)),
        ):
            row = QHBoxLayout()
            row.setSpacing(7)
            row.addWidget(label(name, "muted"))
            row.addStretch()
            for widget in widgets:
                row.addWidget(widget)
            card.body.addLayout(row)
        return card

    def select_page(self, index: int) -> None:
        self._buttons.button(index).setChecked(True)

    def _on_heartbeat(self) -> None:
        """The dot lights up briefly with every heartbeat that is sent."""
        self._heartbeat_dot.set_color(theme.OK_TEXT)
        self._pulse.start(180)

    def _refresh(self) -> None:
        """Mock mode cannot be switched on while a real motor is active."""
        controller = self._controller
        self._heartbeat_text.setText("400 ms" if controller.online else "Off")
        if not controller.online:
            self._pulse.stop()
            self._heartbeat_dot.set_color(theme.MUTED)
        mock_on = controller.simulated and controller.link is not Link.OFFLINE
        self._mock.blockSignals(True)
        self._mock.setChecked(mock_on)
        self._mock.blockSignals(False)
        real_motor_active = controller.motor_active and not mock_on
        self._mock.setEnabled(not real_motor_active)
