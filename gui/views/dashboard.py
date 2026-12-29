"""Live Dashboard: readings, test execution and live charts."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from controller import BenchController
from messages import US, message
from protocol import Profile, Stage, SystemState, Telemetry
from views.controls import ArmButton, StatusLines, ThrusterIdEdit, field_label
from views.kpis import KpiRow
from views.plots import LiveCharts
from views.widgets import Card, Segmented, StageProgress, button, clock, label, separator, set_available

HOLDS = (Stage.HOLD_1, Stage.HOLD_2)
READING_STAGES = (*HOLDS, Stage.SWEEP_HOLD)  # The operator reads the scale here


class ExecutionCard(Card):
    """Profile selection, stage progress, then ARM and START with the reason of a blocked start next to them.

    Routine buttons are kept away from these two, on the right side.
    """

    show_run = Signal(object)  # Path

    def __init__(self, controller: BenchController) -> None:
        super().__init__(margin=12)
        self._controller = controller
        self._step_key: tuple | None = None
        self._step_started_ms = 0
        self._last_run = None
        self._last_result = ""
        self._last_profile = Profile.A
        self._last_steps: list[int] = []
        self._last_elapsed_s = 0.0

        self._profile = Segmented(["Profile A", "Profile B", "Profile C"])
        self._profile.selected.connect(self._select_profile)
        self._profile_title = label("", "muted")
        self._start = button("START", "primary")
        self._start.setProperty("prominent", True)
        self._start.setFixedWidth(108)
        self._start.clicked.connect(lambda: controller.start_test(controller.profile))
        self._tare = button("TARE")
        self._tare.clicked.connect(controller.tare)
        self._arm = ArmButton(controller)
        self._thruster_id = ThrusterIdEdit(controller)
        self._thruster_id.setFixedWidth(120)
        self._elapsed = label("", "value")
        self._elapsed.setToolTip("Elapsed / planned time")

        controls = QHBoxLayout()
        controls.setSpacing(8)
        controls.addWidget(self._profile)
        controls.addWidget(self._profile_title)
        controls.addStretch()
        controls.addWidget(field_label("Thruster ID"))
        controls.addWidget(self._thruster_id)
        controls.addSpacing(10)
        controls.addWidget(self._elapsed)

        self._progress = StageProgress()
        self._status = StatusLines()
        self._open_run = button("Open run")
        self._open_run.setToolTip("Shows the last run in Sessions")
        self._open_run.clicked.connect(lambda: self.show_run.emit(self._last_run))
        self._open_run.hide()
        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addWidget(self._arm)
        footer.addWidget(self._start)
        footer.addSpacing(6)
        footer.addWidget(self._status, 1)
        footer.addWidget(self._open_run)
        footer.addWidget(separator())
        footer.addWidget(self._tare)

        self.body.addLayout(controls)
        self.body.addWidget(self._progress)
        self.body.addLayout(footer)

        controller.changed.connect(self.refresh)
        controller.run_started.connect(self._on_run_started)
        controller.run_finished.connect(self._on_run_finished)
        controller.scale_recorded.connect(self.refresh)
        self._select_profile(0)
        self.refresh()

    def _select_profile(self, index: int) -> None:
        self._controller.select_profile(Profile(index))  # Emits changed, which refreshes this card

    def _on_run_started(self, path) -> None:
        self._last_run = None
        self._last_profile = self._controller.profile
        self._last_steps = self._controller.config.sweep_steps()
        self._progress.reset()
        self._step_key = None
        self._open_run.hide()
        self.refresh()

    def _on_run_finished(self, path, result: str) -> None:
        self._last_run = path
        self._last_result = result
        self._open_run.show()
        if result != "completed":
            self._progress.mark_failed()
        self.refresh()

    def _show_status(self) -> None:
        """What blocks START, or what to do now while a test runs."""
        controller = self._controller
        if controller.state is SystemState.RUNNING:
            self._status.show_text(*self._running_text())
            return
        hint, tone = self._hint_text()
        if blockers := controller.start_blockers():
            self._status.show_blockers(blockers, hint, tone)
        else:
            ready = message("READY", f"armed, Profile {controller.profile.name}", "Click START, motor ramps up at once.")
            self._status.show_text(ready, "ok", hint, tone)

    def _running_text(self) -> tuple[str, str]:
        controller = self._controller
        sample = controller.telemetry
        if not controller.logger.active:
            return message("NOT LOGGED", "log file not open", "Press E-STOP, check log folder."), "danger"
        if controller.uses_scale:
            if sample.stage in HOLDS and sample.stage not in controller.read_stages:
                return message(sample.stage.name, "reading missing", "Type scale value, press Enter."), "warn"
            if sample.stage is Stage.SWEEP_HOLD:
                steps = controller.config.sweep_steps()
                place = f", step {steps.index(sample.pwm_us) + 1} of {len(steps)}" if sample.pwm_us in steps else ""
                title = f"{sample.pwm_us} {US}{place}"
                if sample.pwm_us not in controller.read_steps:
                    return message(title, "reading missing", "Type scale value, press Enter."), "warn"
                return message(title, "reading saved"), "ok"
        return message("LOGGING", controller.logger.path.name), ""

    def _hint_text(self) -> tuple[str, str]:
        """The second line: the last run, or what the operator should know before the next one."""
        controller = self._controller
        if controller.load_cell_missing:
            return message("NO LOAD CELL", "firmware sends no thrust", "Select Manual scale in Test Config."), "warn"
        if controller.needs_tare:
            return message("NOT TARED", "", "Click TARE before START."), "warn"
        if self._last_run is not None:
            text = f"Last run: {self._last_result}, {self._last_run.stem}"
            missing = self._missing_readings() if self._last_result == "completed" else ""
            return (message(text, f"no reading for {missing}", "Enter in Sessions."), "warn") if missing else (text, "")
        if controller.load_cell_unused:
            return message("LOAD CELL FOUND", "not in use", "Select Load cell in Test Config."), ""
        return "", ""

    def _missing_readings(self) -> str:
        """Holds or steps of the last run without a scale reading, as text."""
        controller = self._controller
        if not controller.uses_scale:
            return ""
        if self._last_profile is Profile.C:
            missing = [step for step in self._last_steps if step not in controller.read_steps]
            return f"{len(missing)} of {len(self._last_steps)} steps" if missing else ""
        expected = (Stage.HOLD_1,) if self._last_profile is Profile.A else HOLDS
        return " and ".join(stage.name for stage in expected if stage not in controller.read_stages)

    def refresh(self, *_) -> None:
        controller = self._controller
        self._profile.select(controller.profile)
        self._profile_title.setText(controller.profile.title)
        blockers = controller.start_blockers()
        set_available(self._start, "\n".join(map(str, blockers)), f"Runs Profile {controller.profile.name}")
        set_available(self._tare, controller.tare_blocker(), "Zeroes current sensor and load cell, motor stopped")
        self._profile.setEnabled(controller.state is not SystemState.RUNNING)
        self._progress.set_config(controller.config, controller.profile)

        self._show_status()
        self._show_elapsed()

    def show_sample(self, sample: Telemetry) -> None:
        if sample.fault_mask:
            self._show_status()  # Names the live value
        if sample.state in (SystemState.ARMING, SystemState.RUNNING, SystemState.COMPLETED):
            if sample.step_key != self._step_key:
                self._step_key = sample.step_key
                self._step_started_ms = sample.timestamp_ms
            self._progress.show_step(sample, (sample.timestamp_ms - self._step_started_ms) / 1000)
            if sample.state is SystemState.RUNNING:
                self._show_elapsed()
        elif self._step_key and self._step_key[0] is SystemState.ARMING:
            self.reset_progress()  # Armed, or arming was cancelled

    def reset_progress(self) -> None:
        self._step_key = None
        self._progress.reset()

    def _show_elapsed(self) -> None:
        """Elapsed / planned time. The last value stays visible after the run."""
        elapsed = self._controller.run_elapsed_s
        if elapsed is not None:
            self._last_elapsed_s = elapsed
        planned = clock(self._controller.config.total_time_s(self._controller.profile))
        self._elapsed.setText(f"{clock(self._last_elapsed_s)} / {planned}")


class DashboardView(QWidget):
    """Readings on top, test execution in the middle, live charts below."""

    title = "Live Dashboard"

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self._kpis = KpiRow(controller)
        self.execution = ExecutionCard(controller)
        self._charts = LiveCharts()
        self._charts.setMinimumHeight(330)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self._kpis, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.execution)
        layout.addWidget(self._charts, 1)

        controller.telemetry_received.connect(self._on_telemetry)
        controller.changed.connect(self._on_changed)
        controller.scale_recorded.connect(lambda reading: self._charts.attach_thrust(reading.grams))
        self._was_online = False
        self._step_key: tuple | None = None

    def _on_telemetry(self, sample: Telemetry) -> None:
        self._kpis.show_sample(sample, self._controller.config)
        self.execution.show_sample(sample)
        self._charts.append(sample)
        if sample.step_key != self._step_key:
            self._step_key = sample.step_key
            self.execution.refresh()
            if sample.stage in READING_STAGES and self._controller.uses_scale and self.isVisible():
                self._kpis.scale.focus_input()  # Ready to type, a hold can be short

    def _on_changed(self) -> None:
        controller = self._controller
        self._charts.set_config(controller.config)
        if controller.online and not self._was_online:
            self._charts.clear()
            self.execution.reset_progress()
        self._was_online = controller.online
        live = None if controller.telemetry_stale else controller.telemetry
        self._kpis.show_sample(live, controller.config)
