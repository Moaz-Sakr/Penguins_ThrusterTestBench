"""Manual scale entry: takes the thrust the operator reads from the digital scale."""

from __future__ import annotations

import math

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QVBoxLayout

import theme
from controller import BenchController
from views.widgets import Segmented, button, label, set_available

UNITS = (("g", 1.0, 1), ("kgf", 1000.0, 4))  # Name, grams per unit, decimals
MAX_READING_G = 100_000.0


def parse_reading(text: str, unit: int) -> float | None:
    """Text in the selected unit to grams, or None when it is not a plausible number."""
    try:
        grams = float(text) * UNITS[unit][1]
    except ValueError:
        return None
    return grams if math.isfinite(grams) and abs(grams) <= MAX_READING_G else None


def format_reading(grams: float, unit: int) -> str:
    _, factor, decimals = UNITS[unit]
    return f"{grams / factor:.{decimals}f}"


class ScaleEntryCard(QFrame):
    """Same height as the KPI cards. Every instance shows the last reading of the controller."""

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self.setObjectName("card")

        self._unit = Segmented([name for name, _, _ in UNITS], compact=True)
        self._input = QLineEdit()
        self._input.setProperty("numeric", True)
        self._input.setPlaceholderText("Value")
        self._input.setMinimumWidth(80)
        self._input.returnPressed.connect(self._record)
        self._input.textEdited.connect(lambda: theme.restyle(self._input, invalid=False))
        self._button = button("Record Reading", "primary")
        self._button.clicked.connect(self._record)
        self._efficiency = label("", "value")
        self._context = label("", "muted")

        top = QHBoxLayout()
        top.addWidget(label("Manual scale", "muted"))
        top.addStretch()
        top.addWidget(self._unit)
        entry = QHBoxLayout()
        entry.setSpacing(8)
        entry.addWidget(self._input, 1)
        entry.addWidget(self._button)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        bottom.addWidget(self._efficiency)
        bottom.addWidget(self._context, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(5)
        layout.addLayout(top)
        layout.addLayout(entry)
        layout.addLayout(bottom)

        controller.changed.connect(self.refresh)
        controller.telemetry_received.connect(self.refresh)
        controller.scale_recorded.connect(self.refresh)
        self.refresh()

    def focus_input(self) -> None:
        self._input.setFocus()

    def _record(self) -> None:
        """Record Reading or Enter. An invalid entry is marked and not recorded."""
        if not self._button.isEnabled():
            return
        grams = parse_reading(self._input.text(), self._unit.index)
        theme.restyle(self._input, invalid=grams is None)
        if grams is None:
            self._context.setText("Enter a number, for example 1760")
            return
        self._input.clear()  # An old value must not be recorded twice by accident
        self._controller.record_scale(grams)

    def refresh(self, *_) -> None:
        """Shows the last efficiency, and where the next reading will be stored."""
        controller = self._controller
        blocker = controller.scale_blocker()
        set_available(self._button, blocker, "Timestamps the value and attaches it to the active stage (Enter)")
        if self._input.property("invalid"):
            return
        reading = controller.last_reading
        self._efficiency.setText("-- g/W" if reading is None or math.isnan(reading.efficiency) else f"{reading.efficiency:.2f} g/W")
        if blocker:
            self._context.setText(blocker)
        elif reading is not None and reading.step == controller.step_name:
            self._context.setText(f"{reading.grams:.1f} g in {reading.step}" if reading.logged else f"{reading.grams:.1f} g, not logged")
        elif controller.logger.active:
            self._context.setText(f"Next: {controller.step_name}")
        else:
            self._context.setText("Not logged, no run active")
