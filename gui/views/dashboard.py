"""Live Dashboard: readings, test execution and live charts."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

import theme
from controller import BenchController
from protocol import TEST_STATES, Profile, Stage, SystemState, Telemetry
from views.kpis import KpiRow
from views.plots import LiveCharts
from views.widgets import Card, Segmented, StageProgress, button, clock, label, set_available

HOLDS = (Stage.HOLD_1, Stage.HOLD_2)


class ExecutionCard(Card):
    """Profile selection, START and TARE, the stage progress and one line of guidance."""

    show_run = Signal(object)  # Path

    def __init__(self, controller: BenchController) -> None:
        super().__init__(margin=16)
        self._controller = controller
        self._step_key: tuple | None = None
        self._step_started_ms = 0
        self._last_run = None
        self._last_result = ""
        self._last_elapsed_s = 0.0

        self._profile = Segmented(["Profile A", "Profile B"])
        self._profile.selected.connect(self._select_profile)
        self._profile_title = label("", "muted")
        self._start = button("START", "primary")
        self._start.setMinimumWidth(110)
        self._start.clicked.connect(lambda: controller.start_test(controller.profile))
        self._tare = button("TARE")
        self._tare.clicked.connect(controller.tare)
        self._elapsed = label("", "value")
        self._elapsed.setToolTip("Elapsed / planned time")

        controls = QHBoxLayout()
        controls.setSpacing(10)
        controls.addWidget(self._profile)
        controls.addWidget(self._profile_title)
        controls.addStretch()
        controls.addWidget(self._elapsed)
        controls.addSpacing(8)
        controls.addWidget(self._tare)
        controls.addWidget(self._start)

        self._progress = StageProgress()
        self._hint = label("", "muted")
        self._open_run = button("Open in Sessions", "ghost")
        self._open_run.clicked.connect(lambda: self.show_run.emit(self._last_run))
        self._open_run.hide()
        footer = QHBoxLayout()
        footer.addStrut(34)  # Same height with and without the button
        footer.addWidget(self._hint, 1)
        footer.addWidget(self._open_run)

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
        self._controller.profile = Profile(index)
        self._profile_title.setText(self._controller.profile.title)
        self.refresh()

    def _on_run_started(self, path) -> None:
        self._last_run = None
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

    def _hint_text(self, start_blocker: str) -> tuple[str, str]:
        """One line under the progress bar: what matters most right now, and its tone."""
        controller = self._controller
        expected_holds = (Stage.HOLD_1,) if controller.profile is Profile.A else HOLDS
        unread = [stage for stage in expected_holds if stage not in controller.read_stages]
        if controller.state in TEST_STATES:
            if not controller.logger.active:
                return "This run is not being logged", "danger"
            if controller.uses_scale and controller.telemetry.stage in unread:
                return f"{controller.telemetry.stage.name}: read the scale and record the value now.", "warn"
            return f"Logging to {controller.logger.path.name}", ""
        if controller.load_cell_missing:
            return "Load cell selected, but the firmware sends no thrust. Choose Manual scale in Test Config.", "warn"
        if controller.needs_tare and not start_blocker:
            return "Load cell not tared since the controller started. Press TARE before START.", "warn"
        if self._last_run is not None:
            text = f"Last run: {self._last_result}. Report saved in {self._last_run.stem}."
            if controller.uses_scale and self._last_result == "completed" and unread:
                names = " and ".join(stage.name for stage in unread)
                return f"{text} No scale reading for {names}, you can enter it in Sessions.", "warn"
            return text, ""
        if not controller.online:
            return "Connect a controller, or switch on mock mode in the sidebar.", ""
        return f"{start_blocker}." if start_blocker else "", ""

    def refresh(self, *_) -> None:
        controller = self._controller
        blocker = controller.start_blocker()
        set_available(self._start, blocker, f"Runs Profile {controller.profile.name}")
        set_available(self._tare, controller.tare_blocker(), "Zeroes the current sensor, and the load cell if there is one")
        self._profile.setEnabled(controller.state not in TEST_STATES)
        self._progress.set_config(controller.config, controller.profile)

        hint, tone = self._hint_text(blocker)
        self._hint.setText(hint)
        theme.restyle(self._hint, tone=tone)
        self._show_elapsed()

    def show_sample(self, sample: Telemetry) -> None:
        if sample.state in TEST_STATES or sample.state is SystemState.COMPLETED:
            key = (sample.state, sample.stage)
            if key != self._step_key:
                self._step_key = key
                self._step_started_ms = sample.timestamp_ms
            self._progress.show_step(
                sample.state, sample.stage, (sample.timestamp_ms - self._step_started_ms) / 1000
            )
            if sample.state in TEST_STATES:
                self._show_elapsed()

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
        self._charts.setMinimumHeight(320)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(self._kpis, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.execution)
        layout.addWidget(self._charts, 1)

        controller.telemetry_received.connect(self._on_telemetry)
        controller.changed.connect(self._on_changed)
        controller.scale_recorded.connect(lambda reading: self._charts.attach_thrust(reading.grams))
        self._was_online = False
        self._stage = Stage.NONE

    def _on_telemetry(self, sample: Telemetry) -> None:
        self._kpis.show_sample(sample, self._controller.config)
        self.execution.show_sample(sample)
        self._charts.append(sample)
        if sample.stage is not self._stage:
            self._stage = sample.stage
            self.execution.refresh()
            if sample.stage in HOLDS and self._controller.uses_scale and self.isVisible():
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
