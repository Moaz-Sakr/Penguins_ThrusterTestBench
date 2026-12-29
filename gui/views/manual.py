"""Manual Control: choose a target, then ramp to it."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QSlider, QSpinBox, QStackedWidget, QVBoxLayout, QWidget

from controller import BenchController
from messages import NOT_IN_MANUAL, US, message
from protocol import SystemState, Telemetry, ThrustMode
from views.controls import ArmButton, StatusLines
from views.kpis import KpiRow
from views.plots import History, PowerPlot, ThrustPlot, chart_card
from views.widgets import Card, button, label, separator, set_available

PRESETS = (-100, -50, -25, 0, 25, 50, 75, 100)  # Percent of the configured span
CHART_WINDOW_S = 60


class ManualView(QWidget):
    """The motor only moves with RAMP TO TARGET. The slider and the presets just choose the target."""

    title = "Manual Control"

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self._kpis = KpiRow(controller)
        self._history = History()
        self._was_online = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self._kpis)
        layout.addWidget(self._build_control_card())
        self._charts = (PowerPlot(), ThrustPlot())
        self._chart_stack = QStackedWidget()
        for title, plot in zip(("Power and PWM, last 60 s", "Thrust and PWM, last 60 s"), self._charts):
            self._chart_stack.addWidget(chart_card(title, plot))
        layout.addWidget(self._chart_stack, 1)

        controller.changed.connect(self._refresh)
        controller.telemetry_received.connect(self._on_telemetry)
        controller.scale_recorded.connect(self._on_scale_recorded)
        self._apply_range()
        self._refresh()

    def _build_control_card(self) -> Card:
        card = Card(
            "PWM target",
            "Slider and presets only set the target. RAMP TO TARGET moves the motor.",
        )
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setPageStep(25)
        self._spin = QSpinBox()
        self._spin.setSuffix(" \u00b5s")
        self._spin.setSingleStep(5)
        self._spin.setFixedWidth(110)
        self._slider.valueChanged.connect(self._spin.setValue)
        self._spin.valueChanged.connect(self._slider.setValue)
        self._spin.valueChanged.connect(self._show_target)

        slider_row = QHBoxLayout()
        slider_row.setSpacing(14)
        self._low = label("", "mono")
        self._high = label("", "mono")
        slider_row.addWidget(self._low)
        slider_row.addWidget(self._slider, 1)
        slider_row.addWidget(self._high)
        slider_row.addWidget(self._spin)

        presets = QGridLayout()
        presets.setHorizontalSpacing(8)
        for column, percent in enumerate(PRESETS):
            text = "Neutral" if percent == 0 else f"{'Rev' if percent < 0 else 'Fwd'} {abs(percent)} %"
            preset = button(text)
            preset.clicked.connect(lambda checked=False, value=percent: self._spin.setValue(self._pulse_for(value)))
            presets.addWidget(preset, 0, column)

        self._ramp = button("RAMP TO TARGET", "primary")
        self._ramp.setProperty("prominent", True)
        self._ramp.setFixedWidth(158)
        self._ramp.clicked.connect(lambda: self._controller.set_manual(self._spin.value()))
        self._exit = button("EXIT")
        self._exit.setProperty("prominent", True)
        self._exit.clicked.connect(self._controller.exit_manual)
        self._tare = button("TARE")
        self._tare.clicked.connect(self._controller.tare)
        self._arm = ArmButton(self._controller)
        self._status = StatusLines()
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self._arm)
        actions.addWidget(self._ramp)
        actions.addWidget(self._exit)
        actions.addSpacing(6)
        actions.addWidget(self._status, 1)
        actions.addWidget(separator())
        actions.addWidget(self._tare)

        card.body.setSpacing(10)
        card.body.addLayout(slider_row)
        card.body.addLayout(presets)
        card.body.addLayout(actions)
        return card

    def _pulse_for(self, percent: int) -> int:
        """Percent of full forward (positive) or full reverse (negative) as a pulse width."""
        config = self._controller.config
        span = config.max_us - config.neutral_us if percent > 0 else config.neutral_us - config.min_us
        return config.neutral_us + round(span * percent / 100)

    def _apply_range(self) -> None:
        """Limits the controls to the active configuration and puts them back to neutral."""
        config = self._controller.config
        if (self._spin.minimum(), self._spin.maximum()) == (config.min_us, config.max_us):
            return
        for control in (self._slider, self._spin):
            control.blockSignals(True)
            control.setRange(config.min_us, config.max_us)
            control.setValue(config.neutral_us)
            control.blockSignals(False)
        self._low.setText(str(config.min_us))
        self._high.setText(str(config.max_us))

    def _refresh(self) -> None:
        controller = self._controller
        self._apply_range()
        if controller.online and not self._was_online:
            self._history.clear()
        self._was_online = controller.online
        self._chart_stack.setCurrentIndex(1 if controller.config.thrust_mode is ThrustMode.HX711 else 0)
        blockers = controller.manual_blockers()
        set_available(self._ramp, "\n".join(map(str, blockers)), "Ramps output to target at configured rate")
        set_available(self._tare, controller.tare_blocker(), "Zeroes current sensor and load cell, motor stopped")
        in_manual = controller.online and controller.state is SystemState.MANUAL
        exit_tip = "Neutral at once, bench stays armed"
        set_available(self._exit, None if in_manual else NOT_IN_MANUAL, exit_tip)
        self._kpis.show_sample(None if controller.telemetry_stale else controller.telemetry, controller.config)
        self._show_target()

    def _show_target(self) -> None:
        controller = self._controller
        if blockers := controller.manual_blockers():
            self._status.show_blockers(blockers)
            return
        current, target = controller.telemetry.pwm_us, self._spin.value()
        if current == target:
            self._status.show_text(message("AT TARGET", f"output {current} {US}"), "ok")
            return
        seconds = abs(target - current) / controller.config.ramp_us_per_s
        ramp = f"{current} \u2192 {target} {US} in {seconds:.1f} s"
        self._status.show_text(message("READY", ramp, "Click RAMP TO TARGET."), "ok")

    def _on_telemetry(self, sample: Telemetry) -> None:
        self._history.append(sample)
        if not self.isVisible():
            return
        self._kpis.show_sample(sample, self._controller.config)
        self._show_target()
        self._draw()

    def _on_scale_recorded(self, reading) -> None:
        self._history.attach_thrust(reading.grams)
        self._draw()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._draw()

    def _draw(self) -> None:
        chart = self._charts[self._chart_stack.currentIndex()]
        chart.setXRange(-CHART_WINDOW_S, 0, padding=0)
        chart.show_data(*self._history.window(CHART_WINDOW_S))
