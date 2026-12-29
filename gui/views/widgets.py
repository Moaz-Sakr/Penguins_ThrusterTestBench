"""Small building blocks shared by the views."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import theme
from protocol import ARMING_TIME_S, Profile, Stage, SystemState, TestConfig

NO_VALUE = "--"


def label(text: str = "", role: str = "", wrap: bool = False) -> QLabel:
    """QLabel whose look comes from a role in theme.py, for example "muted" or "kpi"."""
    widget = QLabel(text)
    if role:
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    return widget


def button(text: str, variant: str = "") -> QPushButton:
    """QPushButton whose look comes from a variant in theme.py, for example "primary"."""
    widget = QPushButton(text)
    if variant:
        widget.setProperty("variant", variant)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


def scrollable(content: QWidget) -> QScrollArea:
    """Lets a page scroll when the banner or the console leaves too little height for it."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(content)
    return area


def set_available(widget: QPushButton, blocker: str, tip: str = "") -> None:
    """Enables a button, or disables it and explains why in the tooltip."""
    widget.setEnabled(not blocker)
    widget.setToolTip(blocker or tip)


class Card(QFrame):
    """Rounded panel. Add content to body; title_row takes controls next to the title."""

    def __init__(self, title: str = "", subtitle: str = "", margin: int = 18) -> None:
        super().__init__()
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(margin, margin - 2, margin, margin - 2)
        self.body.setSpacing(10)
        self.title_row = QHBoxLayout()
        if title:
            heading = QVBoxLayout()
            heading.setSpacing(2)
            heading.addWidget(label(title, "cardTitle"))
            if subtitle:
                heading.addWidget(label(subtitle, "muted", wrap=True))
            self.title_row.addLayout(heading, 1)
            self.body.addLayout(self.title_row)


class Dot(QWidget):
    """Small colored circle."""

    def __init__(self, color: str = theme.MUTED, diameter: int = 7) -> None:
        super().__init__()
        self._color = QColor(color)
        self.setFixedSize(diameter, diameter)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(self.rect())


class StatusPill(QFrame):
    """Dot and text on a colored background. The tone is "", "ok", "warn" or "danger"."""

    _DOT = {"ok": theme.OK_TEXT, "warn": theme.WARN_TEXT, "danger": theme.DANGER_TEXT}

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self.setObjectName("pill")
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._dot = Dot()
        self._label = QLabel(text)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(11, 0, 13, 0)
        layout.setSpacing(7)
        layout.addStretch()
        layout.addWidget(self._dot)
        layout.addWidget(self._label)
        layout.addStretch()

    def set(self, text: str, tone: str = "") -> None:
        self._label.setText(text)
        self._dot.set_color(self._DOT.get(tone, theme.MUTED))
        theme.restyle(self, tone=tone)
        theme.restyle(self._label, tone=tone)


# Color of the state pill
STATE_TONES = {
    SystemState.IDLE: "",
    SystemState.ARMING: "warn",
    SystemState.RUNNING: "ok",
    SystemState.MANUAL: "warn",
    SystemState.COMPLETED: "ok",
    SystemState.FAULT: "danger",
}


class KpiCard(QFrame):
    """Title and unit on top, a fixed-decimal number, one line of context below."""

    def __init__(self, title: str, unit: str, highlighted: bool = False) -> None:
        super().__init__()
        self.setObjectName("card")
        self.setProperty("highlighted", highlighted)
        self._value = label(NO_VALUE, "kpi")
        self._context = label(" ", "muted")
        top = QHBoxLayout()
        top.addWidget(label(title, "muted"))
        top.addStretch()
        top.addWidget(label(unit, "muted"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(3)
        layout.addLayout(top)
        layout.addWidget(self._value)
        layout.addWidget(self._context)

    def set_value(self, text: str, tone: str = "") -> None:
        self._value.setText(text)
        theme.restyle(self._value, tone=tone)

    def set_context(self, text: str) -> None:
        self._context.setText(text or " ")


def fixed(value: float | None, decimals: int) -> str:
    """Fixed number of decimals, "--" for a missing value."""
    return NO_VALUE if value is None else f"{value:.{decimals}f}"


def limit_tone(value: float | None, limit: float) -> str:
    """Amber from 90 % of the limit, red at the limit."""
    if value is None or limit <= 0:
        return ""
    if abs(value) >= limit:
        return "danger"
    return "warn" if abs(value) >= 0.9 * limit else ""


class Segmented(QFrame):
    """Row of buttons of which exactly one is selected."""

    selected = Signal(int)

    def __init__(self, options: Sequence[str], compact: bool = False) -> None:
        super().__init__()
        self.setObjectName("segmented")
        self.setProperty("compact", compact)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self._group = QButtonGroup(self)
        for index, text in enumerate(options):
            option = button(text)
            option.setCheckable(True)
            self._group.addButton(option, index)
            layout.addWidget(option)
        self._group.button(0).setChecked(True)
        self._group.idClicked.connect(self.selected)

    @property
    def index(self) -> int:
        return self._group.checkedId()

    def select(self, index: int) -> None:
        self._group.button(index).setChecked(True)

    def set_text(self, index: int, text: str) -> None:
        self._group.button(index).setText(text)


class ToggleSwitch(QAbstractButton):
    """On/off switch."""

    def __init__(self) -> None:
        super().__init__()
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.sizeHint())

    def sizeHint(self) -> QSize:
        return QSize(34, 20)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.PRIMARY_HOVER if self.isChecked() else theme.BORDER))
        painter.drawRoundedRect(self.rect(), 10, 10)
        painter.setBrush(QColor(theme.TEXT if self.isEnabled() else theme.MUTED))
        left = self.width() - 17 if self.isChecked() else 3
        painter.drawEllipse(left, 3, 14, 14)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(theme.MUTED))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)


class StageProgress(QWidget):
    """One segment per step: arming plus the active profile stages."""

    STEPS_A = ("ARMING", "RAMP_UP_1", "HOLD_1", "RAMP_DOWN_1")
    STEPS_B = ("ARMING", *(stage.name for stage in Stage if stage is not Stage.NONE))

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._steps = self.STEPS_B
        self._durations = [0.0] * len(self._steps)
        self._current = -1  # -1 = not started, len(self._steps) = completed
        self._fraction = 0.0
        self._failed = False
        self.set_config(TestConfig(), Profile.A)

    def set_config(self, config: TestConfig, profile: Profile = Profile.B) -> None:
        self._steps = self.STEPS_A if profile is Profile.A else self.STEPS_B
        self._durations = [ARMING_TIME_S, *config.stage_durations_s(profile).values()]
        self.update()

    def reset(self) -> None:
        self._current, self._fraction, self._failed = -1, 0.0, False
        self.update()

    def show_step(self, state: SystemState, stage: Stage, elapsed_in_step_s: float) -> None:
        """Marks the active step and how much of its planned time has passed."""
        if state is SystemState.COMPLETED:
            self._current, self._fraction = len(self._steps), 0.0
        else:
            self._current = 0 if state is SystemState.ARMING else min(int(stage), len(self._steps) - 1)
            duration = self._durations[self._current]
            self._fraction = min(1.0, elapsed_in_step_s / duration) if duration > 0 else 1.0
        self._failed = False
        self.update()

    def mark_failed(self) -> None:
        """Shows the active step in red after a fault or an abort."""
        self._failed = 0 <= self._current < len(self._steps)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(760, 46)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gap = 6
        width = (self.width() - gap * (len(self._steps) - 1)) / len(self._steps)
        active_color = theme.DANGER_TEXT if self._failed else theme.SERIES_A

        for index, name in enumerate(self._steps):
            left = index * (width + gap)
            bar = QRectF(left, 2, width, 6)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.PRIMARY_HOVER if index < self._current else theme.BORDER))
            painter.drawRoundedRect(bar, 3, 3)
            is_current = index == self._current
            if is_current:
                painter.setBrush(QColor(active_color))
                painter.drawRoundedRect(QRectF(left, 2, max(6.0, width * self._fraction), 6), 3, 3)

            painter.setPen(QColor(theme.TEXT if is_current else theme.MUTED))
            painter.setFont(theme.mono_font(11, bold=is_current))
            painter.drawText(QRectF(left, 13, width, 15), Qt.AlignmentFlag.AlignLeft, name)
            painter.setPen(QColor(theme.MUTED))
            painter.setFont(theme.mono_font(11))
            painter.drawText(
                QRectF(left, 29, width, 15), Qt.AlignmentFlag.AlignLeft, f"{self._durations[index]:.1f} s"
            )


def clock(seconds: float) -> str:
    """Seconds as mm:ss.t"""
    minutes, rest = divmod(round(max(0.0, seconds), 1), 60)
    return f"{int(minutes):02d}:{rest:04.1f}"
