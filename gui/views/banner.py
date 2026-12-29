"""Attention banner above every page: latched faults, blocked commands and limit warnings."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout

import theme
from controller import BenchController, Level
from protocol import ACTIVE_STATES, Telemetry, decode_faults
from views import icons
from views.widgets import Card, button, label

LIMIT_WARNING = 0.9  # Warn from 90 % of a shutdown limit


class AttentionBanner(Card):
    """Shows the most serious condition only: fault, silent link, blocked command, near limit, notice."""

    def __init__(self, controller: BenchController) -> None:
        super().__init__(margin=14)
        self._controller = controller
        self._blocked: tuple[str, int] | None = None
        self._notice: tuple[Level, str] | None = None
        self._shown: tuple | None = None

        self._icon = QLabel()
        self._title = label("", "cardTitle", wrap=True)
        self._text = label("", wrap=True)
        self._dismiss = button("Dismiss", "ghost")
        self._dismiss.clicked.connect(self._on_dismiss)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        texts.addWidget(self._title)
        texts.addWidget(self._text)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(texts, 1)
        row.addWidget(self._dismiss, 0, Qt.AlignmentFlag.AlignTop)
        self.body.addLayout(row)
        self.hide()

        controller.changed.connect(self._refresh)
        controller.telemetry_received.connect(self._refresh)
        controller.start_blocked.connect(self._on_blocked)
        controller.block_cleared.connect(self._on_block_cleared)
        controller.notice.connect(self._on_notice)

    def _on_blocked(self, command: str, mask: int) -> None:
        self._blocked = (command, mask)
        self._refresh()

    def _on_block_cleared(self) -> None:
        self._blocked = None
        self._notice = None
        self._refresh()

    def _on_notice(self, level: Level, text: str) -> None:
        self._notice = None if level is Level.INFO else (level, text)
        self._refresh()

    def _on_dismiss(self) -> None:
        self._blocked = None
        self._notice = None
        self._refresh()

    def _refresh(self) -> None:
        """Redraws only when the content has changed."""
        content = self._content()
        if content == self._shown:
            return
        self._shown = content
        self.setVisible(content is not None)
        if content is None:
            return
        tone, title, text, dismissable = content
        color = theme.DANGER_TEXT if tone == "danger" else theme.WARN_TEXT
        self._icon.setPixmap(icons.pixmap("warning", color, 20))
        self._title.setText(title)
        theme.restyle(self._title, tone=tone)
        self._text.setText(text)
        self._text.setVisible(bool(text))
        self._dismiss.setVisible(dismissable)
        theme.restyle(self, tone=tone)

    def _content(self) -> tuple[str, str, str, bool] | None:
        """Tone, title, text and whether it can be dismissed. None hides the banner."""
        controller = self._controller
        if controller.fault_mask:
            reasons = "\n".join(f"{fault.text}  ({fault.name})" for fault in decode_faults(controller.fault_mask))
            if any(fault.name.startswith("SENSOR_") for fault in decode_faults(controller.fault_mask)):
                reasons += "\nSensor not installed? Switch it off in TestBenchConfig.h and flash the firmware."
            title = "Fault latched, output at neutral"
            if self._blocked and self._blocked[0] == "RESET":
                title = "RESET refused, the cause is still present"
            return "danger", title, f"{reasons}\nFix the cause, then press RESET.", False
        if controller.telemetry_stale:
            return "danger", "No telemetry from the controller", "The readings are not current. Check the USB cable.", False
        if self._blocked:
            command, mask = self._blocked
            reasons = "\n".join(f"{fault.text}  ({fault.name})" for fault in decode_faults(mask))
            return "warn", f"{command} blocked by the pre-test check", reasons, True
        if self._notice and self._notice[0] is Level.DANGER:
            return "danger", *self._notice_texts(), True
        if warning := self._limit_warning(controller.telemetry):
            return "warn", "Close to a shutdown limit", warning, False
        if self._notice:
            return "warn", *self._notice_texts(), True
        return None

    def _notice_texts(self) -> tuple[str, str]:
        """First sentence of the notice as the title, the rest below it."""
        title, separator, text = self._notice[1].partition(". ")
        return title + separator.strip(), text

    def _limit_warning(self, sample: Telemetry | None) -> str:
        """Names the limits only, without live values, so the text does not change every sample."""
        if sample is None or sample.state not in ACTIVE_STATES:
            return ""
        config = self._controller.config
        close = [
            f"{name} above {LIMIT_WARNING:.0%} of its {limit:.1f} {unit} limit"
            for name, value, limit, unit in (
                ("MOSFET", sample.mosfet_c, config.max_mosfet_c, "\u00b0C"),
                ("Heatsink", sample.heatsink_c, config.max_heatsink_c, "\u00b0C"),
                ("Current", sample.current_a, config.max_current_a, "A"),
            )
            if value is not None and abs(value) >= LIMIT_WARNING * limit
        ]
        return "\n".join(close)
