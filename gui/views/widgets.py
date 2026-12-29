"""Small building blocks shared by the views."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QDialog,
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
from protocol import ARMING_TIME_S, Profile, Stage, SystemState, Telemetry, TestConfig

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


def set_available(widget: QPushButton, blocker: object, tip: str = "") -> None:
    """Enables a button, or disables it and explains why in the tooltip. blocker is a text, a Blocker or empty."""
    widget.setEnabled(not blocker)
    widget.setToolTip(str(blocker) if blocker else tip)


def confirm(parent: QWidget, title: str, issue: str, question: str, action: str) -> bool:
    """Asks before something that cannot be undone here. Cancel is the default, also for Esc."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    proceed = button(action, "danger")
    proceed.setAutoDefault(False)
    proceed.clicked.connect(dialog.accept)
    cancel = button("Cancel")
    cancel.setDefault(True)
    cancel.clicked.connect(dialog.reject)
    buttons = QHBoxLayout()
    buttons.setSpacing(8)
    buttons.addStretch()
    buttons.addWidget(proceed)
    buttons.addWidget(cancel)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(4)
    layout.addWidget(label(issue, "cardTitle"))
    layout.addWidget(label(question))
    layout.addStrut(340)  # Smallest width
    layout.addSpacing(12)
    layout.addLayout(buttons)
    layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetFixedSize)
    cancel.setFocus()
    return dialog.exec() == QDialog.DialogCode.Accepted


def separator() -> QFrame:
    """Vertical line between groups of controls."""
    line = QFrame()
    line.setObjectName("separator")
    line.setFixedWidth(1)
    return line


class ElidedLabel(QLabel):
    """Label that shortens its text with an ellipsis instead of claiming more width. The tooltip has all of it."""

    def __init__(self, role: str = "") -> None:
        super().__init__()
        self._full = ""
        if role:
            self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text: str) -> None:
        self._full = text
        self._elide()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        room = self.contentsRect().width()
        shown = QFontMetrics(self.font()).elidedText(self._full, Qt.TextElideMode.ElideRight, room)
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")


class Card(QFrame):
    """Bordered panel. Add content to body; title_row takes controls next to the title."""

    def __init__(self, title: str = "", subtitle: str = "", margin: int = 12) -> None:
        super().__init__()
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(margin, margin - 2, margin, margin - 2)
        self.body.setSpacing(8)
        self.title_row = QHBoxLayout()
        self.title_row.setSpacing(8)
        if title:
            heading = QVBoxLayout()
            heading.setSpacing(1)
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
        self.setFixedHeight(28)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._dot = Dot()
        self._label = QLabel(text)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 0, 10, 0)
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
    SystemState.DISARMED: "",
    SystemState.IDLE: "warn",
    SystemState.ARMING: "warn",
    SystemState.RUNNING: "ok",
    SystemState.MANUAL: "warn",
    SystemState.COMPLETED: "ok",
    SystemState.FAULT: "danger",
}

# Text of the state pill where it differs from the name in the protocol
STATE_NAMES = {SystemState.IDLE: "ARMED", SystemState.COMPLETED: "DONE, ARMED"}


class KpiCard(QFrame):
    """Title and unit on top, a fixed-decimal number, one line of context below."""

    def __init__(self, title: str, unit: str) -> None:
        super().__init__()
        self.setObjectName("card")
        self._value = label(NO_VALUE, "kpi")
        self._context = label(" ", "muted")
        top = QHBoxLayout()
        top.addWidget(label(title, "muted"))
        top.addStretch()
        top.addWidget(label(unit, "muted"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 7, 12, 8)
        layout.setSpacing(1)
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
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(1)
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

    def set_option_visible(self, index: int, visible: bool) -> None:
        """Hides an option that does not apply. The first one is selected if it was active."""
        self._group.button(index).setVisible(visible)
        if not visible and self.index == index:
            self.select(0)


class ToggleSwitch(QAbstractButton):
    """On/off switch, squared like the rest of the controls."""

    def __init__(self) -> None:
        super().__init__()
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.sizeHint())

    def sizeHint(self) -> QSize:
        return QSize(32, 16)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.ACCENT_FILL if self.isChecked() else theme.BORDER_STRONG))
        painter.drawRoundedRect(self.rect(), 3, 3)
        painter.setBrush(QColor(theme.TEXT if self.isEnabled() else theme.DISABLED))
        left = self.width() - 14 if self.isChecked() else 2
        painter.drawRoundedRect(left, 2, 12, 12, 2, 2)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(theme.TEXT))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)


class StageProgress(QWidget):
    """One segment per stage of the selected profile, or per PWM step of Profile C.

    While the ESC is being armed a single segment shows that instead.
    """

    MIN_TEXT_WIDTH = 40  # Narrower segments only name the active one

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._steps: tuple[str, ...] = ()
        self._durations: list[float] = []
        self._current = -1  # -1 = not started, len(self._steps) = completed
        self._held = 0  # Profile C: steps whose hold has begun
        self._fraction = 0.0
        self._failed = False
        self._arming: float | None = None  # Fraction of the arming sequence
        self.set_config(TestConfig(), Profile.A)

    def set_config(self, config: TestConfig, profile: Profile) -> None:
        if profile is Profile.C:
            steps = [str(pwm) for pwm in config.sweep_steps()]
            durations = [config.sweep_hold_ms / 1000] * len(steps)
        else:
            planned = config.stage_durations_s(profile)
            steps = [stage.name for stage in planned]
            durations = [max(0.0, seconds) for seconds in planned.values()]
        if tuple(steps) != self._steps:
            self._steps = tuple(steps)
            self.reset()
        self._durations = durations
        self.update()

    def reset(self) -> None:
        self._current, self._held, self._fraction = -1, 0, 0.0
        self._failed, self._arming = False, None
        self.update()

    def show_step(self, sample: Telemetry, elapsed_in_step_s: float) -> None:
        """Marks the active step and how much of its planned time has passed."""
        if sample.state is SystemState.ARMING:
            self.reset()
            self._arming = min(1.0, elapsed_in_step_s / ARMING_TIME_S)
            return
        self._arming, self._failed = None, False
        if sample.state is SystemState.COMPLETED:
            self._current = len(self._steps)
        elif sample.stage is Stage.SWEEP_HOLD:
            name = str(sample.pwm_us)
            self._current = self._steps.index(name) if name in self._steps else self._current
            self._held = self._current + 1
        elif sample.stage in (Stage.SWEEP_RAMP, Stage.SWEEP_PAUSE):
            self._current = min(self._held, len(self._steps) - 1)
        else:
            self._current = min(int(sample.stage), len(self._steps)) - 1

        moving = sample.stage in (Stage.SWEEP_RAMP, Stage.SWEEP_PAUSE)
        if moving or not 0 <= self._current < len(self._steps):
            self._fraction = 0.0
        else:
            duration = self._durations[self._current]
            self._fraction = min(1.0, elapsed_in_step_s / duration) if duration > 0 else 1.0
        self.update()

    def mark_failed(self) -> None:
        """Shows the active step in red after a fault or an abort."""
        self._failed = 0 <= self._current < len(self._steps)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(760, 40)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._arming is not None:
            steps, durations, current, fraction = ("ARMING ESC",), [ARMING_TIME_S], 0, self._arming
            active_color = theme.WARN_TEXT
        else:
            steps, durations, current, fraction = self._steps, self._durations, self._current, self._fraction
            active_color = theme.DANGER_TEXT if self._failed else theme.SERIES_A
        if not steps:
            return
        gap = 4 if len(steps) <= 20 else 2
        width = (self.width() - gap * (len(steps) - 1)) / len(steps)

        for index, name in enumerate(steps):
            left = index * (width + gap)
            bar = QRectF(left, 0, width, 5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.ACCENT_FILL if index < current else theme.BORDER))
            painter.drawRect(bar)
            is_current = index == current
            if is_current:
                painter.setBrush(QColor(active_color))
                painter.drawRect(QRectF(left, 0, min(width, max(3.0, width * fraction)), 5))
            if width < self.MIN_TEXT_WIDTH and not is_current:
                continue

            text_width = max(width, 60.0)
            left = min(left, self.width() - text_width)
            painter.setPen(QColor(theme.TEXT if is_current else theme.MUTED))
            painter.setFont(theme.mono_font(11, bold=is_current))
            painter.drawText(QRectF(left, 9, text_width, 15), Qt.AlignmentFlag.AlignLeft, name)
            painter.setPen(QColor(theme.MUTED))
            painter.setFont(theme.mono_font(11))
            painter.drawText(QRectF(left, 24, text_width, 15), Qt.AlignmentFlag.AlignLeft, f"{durations[index]:.1f} s")


def clock(seconds: float) -> str:
    """Seconds as mm:ss.t"""
    minutes, rest = divmod(round(max(0.0, seconds), 1), 60)
    return f"{int(minutes):02d}:{rest:04.1f}"
