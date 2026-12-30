"""The row of live readings on the Dashboard and Manual pages."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QWidget

from controller import BenchController
from protocol import VOLTAGE_CEILING_V, VOLTAGE_MIN_V, Telemetry, TestConfig, ThrustMode
from views.scale import ScaleEntryCard
from views.widgets import NO_VALUE, KpiCard, fixed, limit_tone


class KpiRow(QWidget):
    """Five readings, and as the sixth either the scale entry or the thrust of the load cell."""

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._pwm = KpiCard("PWM", "\u00b5s")
        self._voltage = KpiCard("Bus voltage", "V")
        self._current = KpiCard("Current", "A")
        self._mosfet = KpiCard("MOSFET", "\u00b0C")
        self._heatsink = KpiCard("Heatsink", "\u00b0C")
        self._thrust = KpiCard("Thrust", "g")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for card in (self._pwm, self._voltage, self._current, self._mosfet, self._heatsink, self._thrust):
            layout.addWidget(card, 1)
        self.scale = ScaleEntryCard(controller)
        layout.addWidget(self.scale, 2)
        self.show_sample(None, controller.config)

    def show_sample(self, sample: Telemetry | None, config: TestConfig) -> None:
        def read(name: str) -> float | None:
            return getattr(sample, name) if sample else None

        self._pwm.set_value(str(sample.pwm_us) if sample else NO_VALUE)
        self._pwm.set_context(f"Neutral {config.neutral_us}")

        voltage = read("voltage_v")
        too_low = voltage is not None and voltage < VOLTAGE_MIN_V
        at_ceiling = voltage is not None and voltage >= VOLTAGE_CEILING_V - 0.02  # The real voltage may be higher
        self._voltage.set_value(fixed(voltage, 2), "danger" if too_low else "")
        self._voltage.set_context("Or higher, divider limit" if at_ceiling else f"Min {VOLTAGE_MIN_V:.1f} V")

        current = read("current_a")
        power = sample.power_w if sample else None
        self._current.set_value(fixed(current, 2), limit_tone(current, config.max_current_a))
        self._current.set_context(f"{fixed(power, 1)} W, max {config.max_current_a:.1f} A")

        for card, name, limit in (
            (self._mosfet, "mosfet_c", config.max_mosfet_c),
            (self._heatsink, "heatsink_c", config.max_heatsink_c),
        ):
            value = read(name)
            card.set_value(fixed(value, 1), limit_tone(value, limit))
            missing = sample is not None and value is None
            card.set_context("No sensor" if missing else f"Max {limit:.1f} \u00b0C")

        uses_scale = config.thrust_mode is ThrustMode.DIGITAL_SCALE
        self.scale.setVisible(uses_scale)
        self._thrust.setVisible(not uses_scale)
        thrust = read("thrust_g")
        self._thrust.set_value(fixed(thrust, 1))
        if config.thrust_mode is ThrustMode.NONE:
            self._thrust.set_context("Not measured")
        else:
            self._thrust.set_context(f"{fixed(None if thrust is None else thrust / 1000, 3)} kgf")
