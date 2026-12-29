"""Test Config: every CFG value, checked against the firmware ceilings before it is sent."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

import theme
from controller import BenchController
from protocol import (
    CURRENT_MAX_A,
    HEATSINK_MAX_C,
    MOSFET_MAX_C,
    PWM_MAX_US,
    PWM_MIN_US,
    RAMP_MAX_US_PER_S,
    THRUST_MODE_LABELS,
    Profile,
    TestConfig,
)
from views.plots import TimePlot, legend_entry
from views.widgets import Card, StatusPill, button, clock, label, scrollable, set_available


@dataclass(frozen=True)
class FieldSpec:
    """Describes one number field of the form."""

    name: str  # TestConfig attribute
    title: str
    unit: str
    hint: str
    decimals: int = 0
    factor: int = 1  # Protocol units per displayed unit


PWM_FIELDS = (
    FieldSpec("min_us", "Minimum", "\u00b5s", f"{PWM_MIN_US} to {PWM_MAX_US}, below neutral"),
    FieldSpec("neutral_us", "Neutral", "\u00b5s", "1500 for this bidirectional ESC"),
    FieldSpec("max_us", "Maximum", "\u00b5s", f"{PWM_MIN_US} to {PWM_MAX_US}, above neutral"),
    FieldSpec("ramp_us_per_s", "Ramp rate", "\u00b5s/s", f"1 to {RAMP_MAX_US_PER_S}"),
    FieldSpec("endurance_us", "Profile A hold", "\u00b5s", "Above neutral, up to maximum"),
    FieldSpec("recovery_us", "Profile B recovery", "\u00b5s", "Neutral stops the motor"),
)
TIME_FIELDS = (
    FieldSpec("endurance_ms", "Profile A hold", "s", "One long hold", 1, 1000),
    FieldSpec("hold1_ms", "Profile B hold 1", "s", "First full-power stage", 1, 1000),
    FieldSpec("recovery_ms", "Profile B recovery", "s", "Between the holds", 1, 1000),
    FieldSpec("hold2_ms", "Profile B hold 2", "s", "Second full-power stage", 1, 1000),
)
LIMIT_FIELDS = (
    FieldSpec("max_mosfet_c", "MOSFET temperature", "\u00b0C", f"Up to {MOSFET_MAX_C:.0f}", 1),
    FieldSpec("max_heatsink_c", "Heatsink temperature", "\u00b0C", f"Up to {HEATSINK_MAX_C:.0f}", 1),
    FieldSpec("max_current_a", "Current, either direction", "A", f"Up to {CURRENT_MAX_A:.0f}", 1),
)


class NumberField(QWidget):
    """Title, input, unit, and a line for the hint or the error."""

    def __init__(self, spec: FieldSpec, on_change) -> None:
        super().__init__()
        self.spec = spec
        self._edit = QLineEdit()
        self._edit.setProperty("numeric", True)
        self._edit.textEdited.connect(on_change)
        self._message = label(spec.hint, "muted")
        unit = label(spec.unit, "muted")
        unit.setFixedWidth(34)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self._edit, 1)
        row.addWidget(unit)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(label(spec.title))
        layout.addLayout(row)
        layout.addWidget(self._message)

    def show_value(self, config: TestConfig) -> None:
        value = getattr(config, self.spec.name) / self.spec.factor
        self._edit.setText(f"{value:.{self.spec.decimals}f}")

    def value(self) -> int | float | None:
        """The value in protocol units, or None when the text is not a number."""
        try:
            number = float(self._edit.text())
        except ValueError:
            return None
        if not np.isfinite(number):
            return None
        if self.spec.factor > 1:
            return round(number * self.spec.factor)
        if self.spec.decimals:
            return round(number, self.spec.decimals)
        return int(number) if number.is_integer() else None

    def show_error(self, message: str) -> None:
        self._message.setText(message or self.spec.hint)
        theme.restyle(self._message, tone="danger" if message else "")
        theme.restyle(self._edit, invalid=bool(message))


class ConfigView(QWidget):
    """The form is independent of the active configuration until APPLY is confirmed."""

    title = "Test Config"

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self._shown = controller.config
        self._fields = [
            NumberField(spec, self._on_edited) for spec in (*PWM_FIELDS, *TIME_FIELDS, *LIMIT_FIELDS)
        ]
        by_name = {field.spec.name: field for field in self._fields}

        self._sync = StatusPill()
        self._command = label("", "mono")
        self._apply = button("APPLY (CFG)", "primary")
        self._apply.clicked.connect(self._on_apply)
        self._revert = button("Revert")
        self._revert.clicked.connect(lambda: self._load(self._controller.config))
        defaults = button("Firmware defaults")
        defaults.clicked.connect(lambda: self._load(TestConfig()))
        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addWidget(self._sync)
        actions.addStretch()
        actions.addWidget(defaults)
        actions.addWidget(self._revert)
        actions.addWidget(self._apply)
        action_card = Card(margin=14)
        action_card.body.addLayout(actions)
        action_card.body.addWidget(self._command)

        grid = QGridLayout()
        grid.setSpacing(12)
        grid.addWidget(self._group("PWM", "Pulse range and ramp", by_name, PWM_FIELDS), 0, 0)
        grid.addWidget(self._group("Timing", "The ramps follow from the PWM values", by_name, TIME_FIELDS), 0, 1)
        grid.addWidget(self._group("Shutdown limits", "The controller goes to neutral when one is reached", by_name, LIMIT_FIELDS), 1, 0)
        grid.addWidget(self._bench_card(), 1, 1)
        grid.addWidget(self._preview_card(), 2, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 6, 0)
        content_layout.addLayout(grid)
        content_layout.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(action_card)
        layout.addWidget(scrollable(content), 1)

        controller.changed.connect(self._on_controller_changed)
        self._load(controller.config)

    # ---------------------------------------------------------------- Construction
    @staticmethod
    def _group(title: str, subtitle: str, fields: dict[str, NumberField], specs) -> Card:
        card = Card(title, subtitle)
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(12)
        for index, spec in enumerate(specs):
            grid.addWidget(fields[spec.name], index // 2, index % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        card.body.addStretch()
        return card

    def _bench_card(self) -> Card:
        card = Card("Bench", "The thrust method is part of CFG. The other entries go into the log file.")
        self._thrust_mode = QComboBox()
        self._thrust_mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for mode, text in THRUST_MODE_LABELS.items():
            self._thrust_mode.addItem(text, mode)
        self._thrust_mode.activated.connect(self._on_edited)

        identity = self._controller.identity
        self._thruster_id = QLineEdit(identity.thruster_id)
        self._thruster_id.setPlaceholderText("For example T-03")
        self._esc = QLineEdit(identity.esc)
        self._notes = QLineEdit(identity.notes)
        self._notes.setPlaceholderText("Propeller, battery, water or air")
        for edit in (self._thruster_id, self._esc, self._notes):
            edit.textChanged.connect(self._store_identity)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(4)
        for index, (text, widget) in enumerate(
            (
                ("Thrust measurement", self._thrust_mode),
                ("Thruster ID", self._thruster_id),
                ("ESC", self._esc),
                ("Notes", self._notes),
            )
        ):
            row, column = (index // 2) * 3, index % 2
            grid.addWidget(label(text), row, column)
            grid.addWidget(widget, row + 1, column)
            grid.setRowMinimumHeight(row + 2, 12)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        card.body.addStretch()
        return card

    def _preview_card(self) -> Card:
        card = Card("Planned PWM", "")
        card.title_row.addWidget(legend_entry("Profile A", theme.SERIES_A))
        card.title_row.addSpacing(8)
        card.title_row.addWidget(legend_entry("Profile B", theme.SERIES_B))
        card.title_row.addSpacing(16)
        self._total = label("", "value")
        card.title_row.addWidget(self._total)
        self._preview = TimePlot()
        self._preview.setFixedHeight(170)
        self._curve_a = self._preview.add_curve(theme.SERIES_A)
        self._curve_b = self._preview.add_curve(theme.SERIES_B)
        card.body.addWidget(self._preview)
        return card

    # ---------------------------------------------------------------- Behavior
    def _store_identity(self) -> None:
        """These entries are not sent, they only go into the next log file."""
        identity = self._controller.identity
        identity.thruster_id = self._thruster_id.text().strip()
        identity.esc = self._esc.text().strip()
        identity.notes = self._notes.text().strip()

    def _load(self, config: TestConfig) -> None:
        for field in self._fields:
            field.show_value(config)
        self._thrust_mode.setCurrentIndex(self._thrust_mode.findData(config.thrust_mode))
        self._on_edited()

    def _read_form(self) -> TestConfig | None:
        """The configuration in the form, or None while it contains errors."""
        values = {field.spec.name: field.value() for field in self._fields}
        numeric = {name: value for name, value in values.items() if value is not None}
        config = replace(TestConfig(), **numeric, thrust_mode=self._thrust_mode.currentData())
        errors = config.errors()
        for field in self._fields:
            name = field.spec.name
            if values[name] is None:
                errors[name] = "Enter a whole number" if not field.spec.decimals else "Enter a number"
            field.show_error(errors.get(name, ""))
        return None if errors else config

    def _on_edited(self) -> None:
        self._form = self._read_form()
        if self._form is not None:
            self._draw_preview(self._form)
        self._refresh()

    def _on_controller_changed(self) -> None:
        """Reloads the form only for a new configuration, so unsaved edits are kept."""
        if self._controller.config != self._shown:
            self._shown = self._controller.config
            self._load(self._shown)
        else:
            self._refresh()

    def _on_apply(self) -> None:
        if self._form is not None:
            self._controller.apply_config(self._form)

    def _refresh(self) -> None:
        """Status pill, command preview and buttons."""
        controller = self._controller
        edited = self._form != controller.config
        if self._form is None:
            self._sync.set("Invalid values", "danger")
            blocker = "Correct the marked values first"
        else:
            blocker = controller.config_blocker() if controller.online else ""
            if edited:
                self._sync.set("Not applied", "warn")
            elif controller.config_synced:
                self._sync.set("Confirmed by controller", "ok")
                blocker = blocker or "The controller already uses these values"
            else:
                self._sync.set("Sent on connect" if not controller.online else "Not confirmed", "")
                if not controller.online:
                    blocker = "Connect first, the values are then sent automatically"
        self._command.setText(self._form.to_command() if self._form else " ")  # Blank keeps the height
        self._revert.setEnabled(edited)
        set_available(self._apply, blocker, "Sends CFG and waits for ACK,CFG")

    def _draw_preview(self, config: TestConfig) -> None:
        low, high = config.neutral_us, config.max_us
        end_us, rec_us = config.endurance_us, config.recovery_us
        dur_a = list(config.stage_durations_s(Profile.A).values())
        dur_b = list(config.stage_durations_s(Profile.B).values())
        times_a = np.concatenate(([0.0], np.cumsum(dur_a)))
        times_b = np.concatenate(([0.0], np.cumsum(dur_b)))
        self._curve_a.setData(times_a, np.array((low, end_us, end_us, low), dtype=float))
        self._curve_b.setData(times_b, np.array((low, high, high, rec_us, rec_us, high, high, low), dtype=float))
        peak = max(high, end_us)
        margin = max(20.0, (peak - low) * 0.12)
        self._preview.set_left_range(low - margin, peak + margin)
        end_x = max(float(times_a[-1]), float(times_b[-1])) or 1.0
        self._preview.setXRange(0, end_x, padding=0.01)
        self._total.setText(
            f"A {clock(config.total_time_s(Profile.A))}  B {clock(config.total_time_s(Profile.B))}  incl. arming"
        )
