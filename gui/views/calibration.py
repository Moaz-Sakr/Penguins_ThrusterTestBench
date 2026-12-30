"""Calibrate Load Cell: zero point, known weight, check. The controller stores the scale factor in its EEPROM."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

import theme
from controller import BenchController
from messages import message
from protocol import REFERENCE_MAX_G
from views.widgets import NO_VALUE, Card, StatusPill, ToggleSwitch, button, fixed, label, set_available

WIDTH = 520
DEFAULT_REFERENCE_G = 500.0
VERIFY_WINDOW = 0.2  # Further away from the reference the weight is not on the load cell, no deviation is shown


class StepCard(Card):
    """One step: title and state on top, instruction, then its controls."""

    def __init__(self, number: int, title: str, instruction: str) -> None:
        super().__init__(f"{number}   {title}", instruction)
        self._pill = StatusPill()
        self._pill.setFixedWidth(104)
        self.title_row.addWidget(self._pill, 0, Qt.AlignmentFlag.AlignTop)

    def set_state(self, text: str, tone: str = "") -> None:
        self._pill.set(text, tone)


class CalibrationDialog(QDialog):
    """The three steps are visible at once, a step unlocks when the one before it is done.

    The dialog only sends commands. All rules are checked again by the controller, which refuses a
    calibration that is not possible, for example while the bench is armed.
    """

    def __init__(self, controller: BenchController, parent: QWidget) -> None:
        super().__init__(parent)
        self._controller = controller
        self._running = ""  # Command that waits for its result
        self._reference_g: float | None = None  # Weight of the last successful calibration
        self.setWindowTitle("Calibrate Load Cell")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        layout.addWidget(self._build_zero())
        layout.addWidget(self._build_weight())
        layout.addWidget(self._build_verify())
        if controller.simulated:
            layout.addWidget(self._build_simulation())
        self._message = label("", "status", wrap=True)
        self._message.setMinimumHeight(36)  # Two lines, so the dialog does not jump
        layout.addWidget(self._message)
        close = button("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(close)
        layout.addLayout(footer)
        self.setFixedWidth(WIDTH)

        controller.calibration_result.connect(self._on_result)
        controller.changed.connect(self._refresh)
        controller.telemetry_received.connect(self._show_live)
        self._refresh()
        self._show_live()

    # ---------------------------------------------------------------- Construction
    def _build_zero(self) -> StepCard:
        self._zero_card = StepCard(1, "Zero", "Remove all weight from the load cell.")
        self._zero = button("Tare / Zero", "primary")
        self._zero.setAutoDefault(False)
        self._zero.clicked.connect(lambda: self._run("CAL_ZERO"))
        self._raw = label(NO_VALUE, "value")
        self._add_row(self._zero_card, self._zero, "Raw at 0 g", self._raw)
        return self._zero_card

    def _build_weight(self) -> StepCard:
        self._weight_card = StepCard(2, "Reference weight", "Place a known weight, enter its mass.")
        self._grams = QLineEdit(f"{DEFAULT_REFERENCE_G:.1f}")
        self._grams.setProperty("numeric", True)
        self._grams.setFixedWidth(90)
        validator = QDoubleValidator(-REFERENCE_MAX_G, REFERENCE_MAX_G, 3, self)
        validator.setNotation(QDoubleValidator.Notation.StandardNotation)
        self._grams.setValidator(validator)
        self._grams.textChanged.connect(self._on_weight_edited)
        self._save = button("Calibrate && Save", "primary")
        self._save.setAutoDefault(False)
        self._save.clicked.connect(lambda: self._run("CAL_WEIGHT"))
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self._grams)
        row.addWidget(label("g", "muted"))
        row.addWidget(self._save)
        self._weight_error = label("", "muted")
        row.addWidget(self._weight_error, 1)
        self._weight_card.body.addLayout(row)
        return self._weight_card

    def _build_verify(self) -> StepCard:
        self._verify_card = StepCard(3, "Verify", "Reading must match the weight, and 0 g without it.")
        self._live = label(NO_VALUE, "kpi")
        self._deviation = label("", "mono")
        self._factor = label(NO_VALUE, "value")
        self._reset = button("Reset Default", "danger")
        self._reset.setAutoDefault(False)
        self._reset.clicked.connect(lambda: self._run("CAL_RESET"))
        live = QHBoxLayout()
        live.setSpacing(8)
        live.addWidget(self._live)
        live.addWidget(label("g", "muted"), 0, Qt.AlignmentFlag.AlignBottom)
        live.addStretch()
        live.addWidget(self._deviation, 0, Qt.AlignmentFlag.AlignBottom)
        self._verify_card.body.addLayout(live)
        self._add_row(self._verify_card, self._reset, "Scale factor, counts/g", self._factor)
        return self._verify_card

    def _build_simulation(self) -> Card:
        """Mock mode has no weight to place by hand."""
        card = Card("Mock load cell", "Puts the weight entered in step 2 on the simulated cell.")
        self._placed = ToggleSwitch()
        self._placed.toggled.connect(self._place_weight)
        card.title_row.addWidget(label("Weight placed", "muted"))
        card.title_row.addWidget(self._placed)
        return card

    @staticmethod
    def _add_row(card: StepCard, action: QWidget, caption: str, value: QWidget) -> None:
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(action)
        row.addStretch()
        row.addWidget(label(caption, "muted"))
        row.addWidget(value)
        card.body.addLayout(row)

    # ---------------------------------------------------------------- Actions
    def _weight(self) -> float | None:
        """The entered weight, or None when it cannot be used."""
        try:
            grams = float(self._grams.text())
        except ValueError:
            return None
        return grams if 0 < grams <= REFERENCE_MAX_G else None

    def _run(self, command: str) -> None:
        controller = self._controller
        self._running = command
        if command != "CAL_RESET":
            self._say(message("SAMPLING", "25 readings, 2.5 s", "Do not touch the load cell."))
        if command == "CAL_ZERO":
            controller.calibrate_zero()
        elif command == "CAL_WEIGHT":
            controller.calibrate_weight(self._weight())
        else:
            controller.reset_calibration()
        self._refresh()

    def _on_result(self, command: str, accepted: bool, text: str) -> None:
        self._running = ""
        if accepted and command == "CAL_WEIGHT":
            self._reference_g = self._weight()
        elif accepted:
            self._reference_g = None  # The factor on display was not made with this weight
        self._say(text, "ok" if accepted else "danger")
        self._refresh()

    def _on_weight_edited(self) -> None:
        if self._controller.simulated:
            self._place_weight(self._placed.isChecked())
        self._refresh()

    def _place_weight(self, placed: bool) -> None:
        self._controller.place_simulated_weight(self._weight() or 0.0 if placed else 0.0)

    def closeEvent(self, event) -> None:
        self._controller.place_simulated_weight(0.0)
        super().closeEvent(event)

    def reject(self) -> None:
        """Esc closes like the button does."""
        self.close()

    # ---------------------------------------------------------------- Display
    def _say(self, text: str, tone: str = "") -> None:
        self._message.setText(text)
        theme.restyle(self._message, tone=tone)

    def _refresh(self) -> None:
        controller = self._controller
        blocker = controller.calibration_blocker()
        zero_done = controller.zero_raw is not None
        saved = self._reference_g is not None

        weight_ok = self._weight() is not None
        self._weight_error.setText("" if weight_ok else f"Above 0, max {REFERENCE_MAX_G:.0f} g")
        theme.restyle(self._weight_error, tone="" if weight_ok else "danger")
        theme.restyle(self._grams, invalid=not weight_ok)
        set_available(self._zero, blocker, "Averages 25 raw readings")
        weight_blocker = blocker or ("" if zero_done else "Do step 1 first.") or ("" if weight_ok else "Correct the weight.")
        set_available(self._save, weight_blocker, "Computes scale factor, saves it in EEPROM")
        set_available(self._reset, blocker, "Deletes saved calibration, uses firmware default")
        self._grams.setEnabled(self._running != "CAL_WEIGHT")

        self._raw.setText(str(controller.zero_raw) if zero_done else NO_VALUE)
        self._factor.setText(fixed(controller.scale_factor, 4))
        self._show_step(self._zero_card, "CAL_ZERO", zero_done, True)
        self._show_step(self._weight_card, "CAL_WEIGHT", saved, zero_done)
        self._verify_card.set_state("CHECK" if saved else "WAITING", "warn" if saved else "")
        if blocker and not self._running:
            self._say(str(blocker), "warn")
        elif self._message.property("tone") == "warn":
            self._say("")  # The reason is gone

    def _show_step(self, card: StepCard, command: str, done: bool, unlocked: bool) -> None:
        if self._running == command:
            card.set_state("SAMPLING", "warn")
        elif done:
            card.set_state("DONE", "ok")
        else:
            card.set_state("READY" if unlocked else "WAITING")

    def _show_live(self, *_) -> None:
        """Live thrust, and its difference to the reference weight while that is on the load cell."""
        controller = self._controller
        sample = None if controller.telemetry_stale else controller.telemetry
        grams = sample.thrust_g if sample else None
        self._live.setText(fixed(grams, 1))
        reference = self._reference_g
        near = reference is not None and grams is not None and abs(grams - reference) <= VERIFY_WINDOW * reference
        if near:
            difference = round(grams - reference, 1) + 0.0  # Avoids "-0.0"
            self._deviation.setText(f"{difference:+.1f} g ({difference / reference * 100:+.2f} %) to {reference:g} g")
        else:
            self._deviation.setText("" if reference is None else f"Reference {reference:g} g")
