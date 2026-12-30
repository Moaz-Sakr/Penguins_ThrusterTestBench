"""Test Config: every CFG value, checked against the firmware ceilings before it is sent."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

import theme
from controller import BenchController
from messages import message
from protocol import (
    CURRENT_MAX_A,
    HEATSINK_MAX_C,
    MOSFET_MAX_C,
    PROFILE_FIELDS,
    PWM_MAX_US,
    PWM_MIN_US,
    RAMP_MAX_US_PER_S,
    SWEEP_STEP_US,
    THRUST_MODE_LABELS,
    Profile,
    TestConfig,
    ThrustMode,
)
from views.calibration import CalibrationDialog
from views.controls import ThrusterIdEdit
from views.plots import TimePlot, legend_entry
from views.widgets import (
    Card,
    ElidedLabel,
    StatusPill,
    ToggleSwitch,
    button,
    clock,
    label,
    scrollable,
    set_available,
)


@dataclass(frozen=True)
class FieldSpec:
    """Describes one number field of the form."""

    name: str  # TestConfig attribute
    title: str
    unit: str
    hint: str
    decimals: int = 0
    factor: int = 1  # Protocol units per displayed unit


COMMON_FIELDS = (
    FieldSpec("min_us", "Minimum", "\u00b5s", f"{PWM_MIN_US}\u2013{PWM_MAX_US}, below Neutral"),
    FieldSpec("neutral_us", "Neutral", "\u00b5s", "Motor stop, 1500 for this ESC"),
    FieldSpec("max_us", "Maximum", "\u00b5s", f"{PWM_MIN_US}\u2013{PWM_MAX_US}, above Neutral"),
    FieldSpec("ramp_us_per_s", "Ramp rate", "\u00b5s/s", f"1\u2013{RAMP_MAX_US_PER_S}"),
)
LIMIT_FIELDS = (
    FieldSpec("max_mosfet_c", "MOSFET temperature", "\u00b0C", f"Max {MOSFET_MAX_C:.0f}", 1),
    FieldSpec("max_heatsink_c", "Heatsink temperature", "\u00b0C", f"Max {HEATSINK_MAX_C:.0f}", 1),
    FieldSpec("max_current_a", "Current", "A", f"Max {CURRENT_MAX_A:.0f}, both directions", 1),
)
PROFILE_SPECS = {
    Profile.A: (
        FieldSpec("endurance_us", "Hold PWM", "\u00b5s", "Above Neutral, up to Maximum"),
        FieldSpec("endurance_ms", "Hold time", "s", "", 1, 1000),
    ),
    Profile.B: (
        FieldSpec("hold1_ms", "Hold 1 time", "s", "At Maximum", 1, 1000),
        FieldSpec("hold2_ms", "Hold 2 time", "s", "At Maximum", 1, 1000),
        FieldSpec("recovery_us", "Recovery PWM", "\u00b5s", "Neutral = motor stop"),
        FieldSpec("recovery_ms", "Recovery time", "s", "Between holds", 1, 1000),
    ),
    Profile.C: (
        FieldSpec("sweep_start_us", "First step", "\u00b5s", "Above Neutral"),
        FieldSpec("sweep_end_us", "Last step", "\u00b5s", "Up to Maximum"),
        FieldSpec("sweep_step_us", "Step size", "\u00b5s", f"{SWEEP_STEP_US[0]}\u2013{SWEEP_STEP_US[1]}"),
        FieldSpec("sweep_hold_ms", "Time per step", "s", "10 s for scale, 5 s for load cell", 1, 1000),
    ),
}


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
        unit.setFixedWidth(32)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self._edit, 1)
        row.addWidget(unit)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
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

    def show_error(self, message: str, blocking: bool = True) -> None:
        """Red for a value that blocks APPLY, amber for one of a profile that is not selected."""
        self._message.setText(message or self.spec.hint or " ")
        theme.restyle(self._message, tone=("danger" if blocking else "warn") if message else "")
        theme.restyle(self._edit, invalid=bool(message) and blocking)


class ConfigView(QWidget):
    """The form is independent of the active configuration until APPLY is confirmed.

    Only the common values and those of the selected profile have to be valid. A wrong value of
    another profile is marked, but the last applied one stays in use, so it never blocks a test.
    """

    title = "Test Config"

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self._shown = controller.config
        self._fields = [
            NumberField(spec, self._on_edited)
            for spec in (*COMMON_FIELDS, *LIMIT_FIELDS, *(spec for specs in PROFILE_SPECS.values() for spec in specs))
        ]
        by_name = {field.spec.name: field for field in self._fields}

        self._reverse = ToggleSwitch()
        self._reverse.toggled.connect(self._on_edited)
        self._checked_profile = controller.profile

        self._sync = StatusPill()
        self._scope = label("", "muted")
        self._scope.setToolTip("Profile selected on Live Dashboard. Values of other profiles do not block")
        self._command = label("", "mono")
        self._apply = button("APPLY", "primary")
        self._apply.setFixedWidth(96)
        self._apply.clicked.connect(self._on_apply)
        self._revert = button("Revert")
        self._revert.setToolTip("Back to applied values")
        self._revert.clicked.connect(lambda: self._load(self._controller.config))
        defaults = button("Defaults")
        defaults.setToolTip("Loads firmware defaults, APPLY sends them")
        defaults.clicked.connect(lambda: self._load(TestConfig()))
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self._sync)
        actions.addWidget(self._scope)
        actions.addStretch()
        actions.addWidget(defaults)
        actions.addWidget(self._revert)
        actions.addWidget(self._apply)
        action_card = Card(margin=10)
        action_card.body.addLayout(actions)
        action_card.body.addWidget(self._command)

        grid = QGridLayout()
        grid.setSpacing(8)
        profile_cards = {
            profile: self._group(f"Profile {profile.name}: {profile.title}", subtitle, by_name, PROFILE_SPECS[profile])
            for profile, subtitle in (
                (Profile.A, "One hold at fixed PWM"),
                (Profile.B, "Two holds at Maximum, recovery in between"),
                (Profile.C, "One hold per PWM step, source of the lookup table"),
            )
        }
        self._add_reverse_switch(profile_cards[Profile.C])
        grid.addWidget(self._group("PWM", "All profiles", by_name, COMMON_FIELDS), 0, 0)
        grid.addWidget(self._bench_card(), 0, 1)
        grid.addWidget(profile_cards[Profile.A], 1, 0)
        grid.addWidget(profile_cards[Profile.B], 1, 1)
        grid.addWidget(profile_cards[Profile.C], 2, 0)
        limits_text = "Neutral and disarm when reached"
        grid.addWidget(self._group("Shutdown limits", limits_text, by_name, LIMIT_FIELDS), 2, 1)
        grid.addWidget(self._preview_card(), 3, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 6, 0)
        content_layout.addLayout(grid)
        content_layout.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(action_card)
        layout.addWidget(scrollable(content), 1)

        controller.changed.connect(self._on_controller_changed)
        self._load(controller.config)

    # ---------------------------------------------------------------- Construction
    @staticmethod
    def _group(title: str, subtitle: str, fields: dict[str, NumberField], specs) -> Card:
        card = Card(title, subtitle)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        for index, spec in enumerate(specs):
            grid.addWidget(fields[spec.name], index // 2, index % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        card.body.addStretch()
        return card

    def _add_reverse_switch(self, card: Card) -> None:
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._reverse)
        row.addWidget(label("Reverse sweep"))
        self._steps = label("", "muted")
        row.addWidget(self._steps, 1)
        card.body.insertLayout(card.body.count() - 1, row)

    def _bench_card(self) -> Card:
        card = Card("Bench", "Saved with every run")
        self._thrust_mode = QComboBox()
        self._thrust_mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for mode, text in THRUST_MODE_LABELS.items():
            self._thrust_mode.addItem(text, mode)
        self._thrust_mode.activated.connect(self._on_edited)

        identity = self._controller.identity
        self._thruster_id = ThrusterIdEdit(self._controller)
        self._esc = QLineEdit(identity.esc)
        self._esc.textChanged.connect(lambda text: self._controller.set_identity(esc=text.strip()))
        self._notes = QLineEdit(identity.notes)
        self._notes.setPlaceholderText("Propeller, water or air")
        self._notes.textChanged.connect(lambda text: self._controller.set_identity(notes=text.strip()))

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(2)
        for index, (text, widget) in enumerate(
            (
                ("Thrust measurement", self._thrust_mode),
                ("Thruster ID (required)", self._thruster_id),
                ("ESC", self._esc),
                ("Notes", self._notes),
            )
        ):
            row, column = (index // 2) * 3, index % 2
            grid.addWidget(label(text), row, column)
            grid.addWidget(widget, row + 1, column)
            grid.setRowMinimumHeight(row + 2, 8)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        card.body.addWidget(self._build_calibration_row())
        card.body.addStretch()
        return card

    def _build_calibration_row(self) -> QWidget:
        """Only visible while the load cell is selected as thrust measurement."""
        self._calibrate = button("Calibrate Load Cell")
        self._calibrate.clicked.connect(self._open_calibration)
        self._calibrate_hint = ElidedLabel("muted")
        self._calibration: CalibrationDialog | None = None
        self._calibration_row = QWidget()
        row = QHBoxLayout(self._calibration_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(self._calibrate)
        row.addWidget(self._calibrate_hint, 1)
        return self._calibration_row

    def _open_calibration(self) -> None:
        self._calibration = CalibrationDialog(self._controller, self.window())
        self._calibration.open()  # Blocks the main window: nothing can be armed meanwhile

    def _refresh_calibration(self) -> None:
        selected = self._thrust_mode.currentData() is ThrustMode.HX711
        self._calibration_row.setVisible(selected)
        blocker = self._controller.calibration_blocker() if selected else None
        set_available(self._calibrate, blocker, "Zero, reference weight, check")
        self._calibrate_hint.setText(str(blocker) if blocker else "Result is saved in controller EEPROM")
        theme.restyle(self._calibrate_hint, tone="warn" if blocker else "")

    def _preview_card(self) -> Card:
        card = Card("Planned PWM", "")
        card.title_row.addWidget(legend_entry("Profile A", theme.SERIES_A))
        card.title_row.addSpacing(8)
        card.title_row.addWidget(legend_entry("Profile B", theme.SERIES_B))
        card.title_row.addSpacing(8)
        card.title_row.addWidget(legend_entry("Profile C", theme.SERIES_C))
        card.title_row.addSpacing(16)
        self._total = label("", "value")
        card.title_row.addWidget(self._total)
        self._preview = TimePlot()
        self._preview.setFixedHeight(150)
        self._curves = {
            Profile.A: self._preview.add_curve(theme.SERIES_A),
            Profile.B: self._preview.add_curve(theme.SERIES_B),
            Profile.C: self._preview.add_curve(theme.SERIES_C),
        }
        card.body.addWidget(self._preview)
        return card

    # ---------------------------------------------------------------- Behavior
    def _load(self, config: TestConfig) -> None:
        for field in self._fields:
            field.show_value(config)
        self._reverse.blockSignals(True)
        self._reverse.setChecked(config.sweep_reverse)
        self._reverse.blockSignals(False)
        self._thrust_mode.setCurrentIndex(self._thrust_mode.findData(config.thrust_mode))
        self._on_edited()

    def _read_form(self) -> TestConfig | None:
        """The configuration in the form, or None while a value that matters now is wrong."""
        applied, selected = self._controller.config, self._controller.profile
        values = {field.spec.name: field.value() for field in self._fields}
        missing = {
            field.spec.name: "Not a number" if field.spec.decimals else "Not a whole number"
            for field in self._fields
            if values[field.spec.name] is None
        }
        config = replace(
            applied,
            **{name: value for name, value in values.items() if value is not None},
            thrust_mode=self._thrust_mode.currentData(),
            sweep_reverse=self._reverse.isChecked(),
        )
        blocking = config.errors() | config.profile_errors(selected)
        unused: dict[str, str] = {}
        for profile in Profile:
            if profile is not selected:
                unused |= config.profile_errors(profile)
                unused |= {name: text for name, text in missing.items() if name in PROFILE_FIELDS[profile]}
        blocking |= {name: text for name, text in missing.items() if name not in unused}
        for field in self._fields:
            name = field.spec.name
            if name in unused:
                field.show_error(f"{unused[name]}, not used by Profile {selected.name}", blocking=False)
            else:
                field.show_error(blocking.get(name, ""))
        if blocking:
            return None
        return replace(config, **{name: getattr(applied, name) for name in unused})

    def _on_edited(self) -> None:
        self._checked_profile = self._controller.profile
        self._form = self._read_form()
        if self._form is not None:
            self._draw_preview(self._form)
        self._refresh()

    def _on_controller_changed(self) -> None:
        """Reloads the form only for a new configuration, so unsaved edits are kept."""
        if self._controller.config != self._shown:
            self._shown = self._controller.config
            self._load(self._shown)
        elif self._controller.profile is not self._checked_profile:
            self._on_edited()  # Other fields matter now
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
            self._sync.set("INVALID", "danger")
            blocker = message("INVALID VALUES", "", "Correct marked fields.")
        else:
            blocker = controller.config_blocker() if controller.online else None
            if edited:
                self._sync.set("NOT APPLIED", "warn")
            elif controller.config_synced:
                self._sync.set("APPLIED", "ok")
                blocker = blocker or "No changes"
            else:
                self._sync.set("SENT ON CONNECT" if not controller.online else "NOT CONFIRMED", "")
                if not controller.online:
                    blocker = "Values are sent on connect"
        self._scope.setText(f"Validated for Profile {controller.profile.name}")
        lines = f"{self._form.to_command()}\n{self._form.to_sweep_command()}" if self._form else " \n "
        self._command.setText(lines)  # Two lines even when empty, so the page does not jump
        self._revert.setEnabled(edited)
        set_available(self._apply, blocker, "Sends CFG and SWEEP to controller")
        self._refresh_calibration()

    def _draw_preview(self, config: TestConfig) -> None:
        """The planned PWM of every profile whose settings are valid."""
        low, high = config.neutral_us, config.max_us
        levels = {
            Profile.A: (low, config.endurance_us, config.endurance_us, low),
            Profile.B: (low, high, high, config.recovery_us, config.recovery_us, high, high, low),
        }
        totals, end_s, lowest = [], 1.0, low
        for profile, curve in self._curves.items():
            if config.profile_errors(profile):
                curve.setData([], [])
                totals.append(f"{profile.name} --")
                continue
            if profile is Profile.C:
                times, pulses = zip(*config.sweep_path())
            else:
                times = np.concatenate(([0.0], np.cumsum(list(config.stage_durations_s(profile).values()))))
                pulses = levels[profile]
            curve.setData(np.array(times, dtype=float), np.array(pulses, dtype=float))
            totals.append(f"{profile.name} {clock(config.total_time_s(profile))}")
            end_s, lowest = max(end_s, float(times[-1])), min(lowest, *pulses)
        margin = max(20.0, (high - lowest) * 0.12)
        self._preview.set_left_range(lowest - margin, high + margin)
        self._preview.setXRange(0, end_s, padding=0.01)
        self._total.setText("  ".join(totals))
        steps = config.sweep_steps()
        self._steps.setText(f"{len(steps)} steps, {steps[0]} \u2192 {steps[-1]} \u00b5s" if steps else "")
