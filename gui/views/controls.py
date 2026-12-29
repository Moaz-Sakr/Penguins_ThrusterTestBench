"""Controls that are needed on more than one page: ARM / DISARM, the Thruster ID and the reason of a blocked button."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

import theme
from controller import BenchController
from messages import Blocker
from protocol import SystemState
from views.widgets import ElidedLabel, set_available


class ArmButton(QPushButton):
    """ARM while the bench is disarmed, DISARM from then on. DISARM is never blocked."""

    def __init__(self, controller: BenchController) -> None:
        super().__init__("ARM")
        self._controller = controller
        self.setProperty("prominent", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedWidth(108)  # The same for ARM and DISARM, so nothing next to it moves
        self.clicked.connect(self._on_click)
        controller.changed.connect(self.refresh)
        self.refresh()

    @property
    def _can_disarm(self) -> bool:
        return self._controller.armed or self._controller.state is SystemState.ARMING

    def _on_click(self) -> None:
        if self._can_disarm:
            self._controller.disarm()
        else:
            self._controller.arm()

    def refresh(self) -> None:
        if self._can_disarm:
            self.setText("DISARM")
            theme.restyle(self, variant="armed")
            set_available(self, "", "Neutral at once, locks motor until next ARM")
        else:
            self.setText("ARM")
            theme.restyle(self, variant="arm")
            blockers = self._controller.arm_blockers()
            set_available(self, "\n".join(map(str, blockers)), "Runs ESC arming sequence (6.5 s), bench stays armed")


class ThrusterIdEdit(QLineEdit):
    """Thruster ID of the next run. All instances show the same value."""

    def __init__(self, controller: BenchController) -> None:
        super().__init__(controller.identity.thruster_id)
        self._controller = controller
        self.setPlaceholderText("e.g. T-03")
        self.setToolTip("Saved with every run. Required on the real bench")
        self.textChanged.connect(lambda text: controller.set_identity(thruster_id=text.strip()))
        controller.identity_changed.connect(self._show)

    def _show(self) -> None:
        thruster_id = self._controller.identity.thruster_id
        if self.text().strip() != thruster_id:
            self.setText(thruster_id)


class StatusLines(QWidget):
    """Two lines next to START or RAMP TO TARGET: what blocks the button, or what to do now."""

    def __init__(self) -> None:
        super().__init__()
        self.main = ElidedLabel("status")
        self.more = ElidedLabel("muted")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        layout.addStretch()
        layout.addWidget(self.main)
        layout.addWidget(self.more)
        layout.addStretch()

    def show_blockers(self, blockers: list[Blocker], hint: str = "", hint_tone: str = "") -> None:
        """The most urgent reason in full, all others in the second line. One reason leaves room for the hint."""
        others = " \u00b7 ".join(blocker.short for blocker in blockers[1:])
        self.show_text(str(blockers[0]), "warn", f"Also: {others}" if others else hint, "" if others else hint_tone)
        self.setToolTip("\n".join(map(str, blockers)))

    def show_text(self, text: str, tone: str = "", hint: str = "", hint_tone: str = "") -> None:
        self.setToolTip("")
        for widget, value, color in ((self.main, text, tone), (self.more, hint, hint_tone)):
            theme.restyle(widget, tone=color)
            widget.setText(value)
            widget.setVisible(bool(value))


def field_label(text: str) -> QLabel:
    """Small caption in front of an input."""
    caption = QLabel(text)
    caption.setProperty("role", "muted")
    return caption
