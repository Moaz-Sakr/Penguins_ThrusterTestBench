"""Attention banner above every page: latched faults, blocked commands and limit warnings."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel

import theme
from controller import BenchController, Level
from messages import DASH, DEG, message
from protocol import ACTIVE_STATES, Telemetry
from views import icons
from views.widgets import button

LIMIT_WARNING = 0.9  # Warn from 90 % of a shutdown limit


class AttentionBanner(QFrame):
    """Shows the most serious condition only: fault, silent link, blocked command, near limit, notice."""

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self.setObjectName("banner")
        self._controller = controller
        self._blocked: tuple[str, int] | None = None
        self._notice: tuple[Level, str] | None = None
        self._shown: tuple | None = None

        self._icon = QLabel()
        self._text = QLabel()
        self._text.setTextFormat(Qt.TextFormat.RichText)
        self._text.setWordWrap(True)
        self._dismiss = button("Dismiss", "ghost")
        self._dismiss.clicked.connect(self._on_dismiss)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 8, 6)
        row.setSpacing(9)
        row.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self._text, 1)
        row.addWidget(self._dismiss, 0, Qt.AlignmentFlag.AlignTop)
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
        tone, lines, dismissable = content
        color = theme.DANGER_TEXT if tone == "danger" else theme.WARN_TEXT
        self._icon.setPixmap(icons.pixmap("warning", color, 17))
        self._text.setText("<br>".join(self._formatted(line) for line in lines))
        self._dismiss.setVisible(dismissable)
        theme.restyle(self, tone=tone)

    @staticmethod
    def _formatted(line: str) -> str:
        """The issue in bold, the action behind the dash in normal weight."""
        issue, dash, action = line.partition(f" {DASH} ")
        return f"<b>{escape(issue)}</b>{f' {DASH} {escape(action)}' if dash else ''}"

    def _content(self) -> tuple[str, list[str], bool] | None:
        """Tone, lines and whether it can be dismissed. None hides the banner."""
        controller = self._controller
        if controller.fault_mask:
            refused = self._blocked is not None and self._blocked[0] == "RESET"
            title = "RESET REFUSED" if refused else "FAULT"
            return "danger", self._fault_lines(title, controller.fault_mask), False
        if controller.telemetry_stale:
            return "danger", [message("NO DATA", "no telemetry for 1 s, readings outdated", "Check USB cable.")], False
        if self._blocked:
            command, mask = self._blocked
            return "warn", self._fault_lines(f"{command} BLOCKED", mask), True
        if self._notice and self._notice[0] is Level.DANGER:
            return "danger", [self._notice[1]], True
        if warnings := self._limit_warnings(controller.telemetry):
            return "warn", warnings, False
        if self._notice:
            return "warn", [self._notice[1]], True
        return None

    def _fault_lines(self, title: str, mask: int) -> list[str]:
        return [message(title, fault.detail, fault.action) for fault in self._controller.fault_blockers(mask)]

    def _limit_warnings(self, sample: Telemetry | None) -> list[str]:
        """Names the limits only, without live values, so the text does not change every sample."""
        if sample is None or sample.state not in ACTIVE_STATES:
            return []
        config = self._controller.config
        return [
            message("NEAR LIMIT", f"{name} above {LIMIT_WARNING * limit:.1f} {unit} (max {limit:.1f} {unit})", "Prepare to stop.")
            for name, value, limit, unit in (
                ("MOSFET", sample.mosfet_c, config.max_mosfet_c, DEG),
                ("Heatsink", sample.heatsink_c, config.max_heatsink_c, DEG),
                ("Current", sample.current_a, config.max_current_a, "A"),
            )
            if value is not None and abs(value) >= LIMIT_WARNING * limit
        ]
