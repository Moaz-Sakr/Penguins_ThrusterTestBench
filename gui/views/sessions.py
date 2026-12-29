"""Sessions: recorded runs, their curves and a summary that depends on the profile."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from pathlib import Path

import numpy as np
from PySide6.QtCore import QFile, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import theme
from analysis import (
    HOLD_THRUST_KEYS,
    Run,
    RunFormatError,
    compare_holds,
    format_value,
    load_run,
    report_folder,
    save_readings,
    step_thrust_key,
    sweep_steps,
)
from controller import BenchController, Level
from lut import LutError, export_lut, lut_blocker, lut_warnings
from messages import US, message
from protocol import Stage
from views.plots import holds_entry, legend_entry
from views.report import RunCharts, report_steps
from views.run_list import RunList, is_mock, status_tag
from views.tables import RIGHT, FigureTable, make_table
from views.scale import UNITS, format_reading, parse_reading
from views.tags import TagBar
from views.widgets import Card, Segmented, button, confirm, label, set_available

HOLDS = (Stage.HOLD_1, Stage.HOLD_2)
THRUST_COLUMN = 4  # Of the performance table
PERFORMANCE_TAB = 3
METRIC_WIDTH = 200
VALUE_MAX_WIDTH = 150
SPLIT_WIDTHS = (390, 1000)
SPLIT_HEIGHTS = (550, 450)


class SessionsView(QWidget):
    """Runs and scale readings on the left; charts and summary of the selected run on the right."""

    title = "Sessions"

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self._directory = controller.logger.directory
        self._run: Run | None = None
        self._reports: deque[Path] = deque()  # Waiting to be written
        self._report_job: Iterator[None] | None = None
        self._open_after_report: Path | None = None

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)
        left_layout.addWidget(self._build_list_card(), 1)
        left_layout.addWidget(self._build_readings_card())
        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self._build_chart_card())
        right.addWidget(self._build_summary_card())
        right.setSizes(SPLIT_HEIGHTS)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes(SPLIT_WIDTHS)
        split.setStretchFactor(1, 1)
        for splitter in (split, right):
            splitter.setHandleWidth(8)
            splitter.setChildrenCollapsible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(split)

        controller.run_finished.connect(self._on_run_finished)
        self._show_run(None)
        self._list.reload()

    # ---------------------------------------------------------------- Construction
    def _build_list_card(self) -> Card:
        card = Card("Recorded runs")
        self._delete = button("Delete selected", "danger")
        self._delete.clicked.connect(self._delete_selected)
        card.title_row.addWidget(self._delete)
        self._list = RunList(self._controller)
        self._list.selection_changed.connect(self._on_selected)
        self._list.reloaded.connect(self._show_delete)
        refresh = button("Refresh")
        refresh.setToolTip("Reads log folder again")
        refresh.clicked.connect(self._list.reload)
        open_file = button("Open CSV")
        open_file.setToolTip("Shows a run from another folder")
        open_file.clicked.connect(self._open_file)
        folder = button("Log folder")
        folder.setToolTip(str(self._directory))
        folder.clicked.connect(self._open_folder)
        actions = QHBoxLayout()
        for widget in (open_file, folder, refresh):
            actions.addWidget(widget)
        card.body.addWidget(self._list, 1)
        card.body.addLayout(actions)
        return card

    def _build_readings_card(self) -> Card:
        """Only visible for a run with holds that was measured without a load cell."""
        self._readings_card = Card("Scale readings")
        self._unit = Segmented([name for name, _, _ in UNITS], compact=True)
        self._unit.selected.connect(self._on_unit_changed)
        self._readings_card.title_row.addWidget(self._unit, 0, Qt.AlignmentFlag.AlignTop)

        self._entries: dict[Stage, QLineEdit] = {}
        self._sources: dict[Stage, QLabel] = {}
        self._columns: dict[Stage, QWidget] = {}
        fields = QHBoxLayout()
        fields.setSpacing(8)
        for stage, name in zip(HOLDS, ("Hold 1", "Hold 2")):
            entry = QLineEdit()
            entry.setProperty("numeric", True)
            entry.setPlaceholderText("No reading")
            entry.textEdited.connect(self._on_reading_edited)
            entry.returnPressed.connect(self._save_readings)
            source = label("", "muted")
            column = QWidget()
            column_layout = QVBoxLayout(column)
            column_layout.setContentsMargins(0, 0, 0, 0)
            column_layout.setSpacing(2)
            column_layout.addWidget(label(name))
            column_layout.addWidget(entry)
            column_layout.addWidget(source)
            fields.addWidget(column, 1)
            self._entries[stage] = entry
            self._sources[stage] = source
            self._columns[stage] = column
        self._save = button("Save readings", "primary")
        self._save.setToolTip("Writes values to CSV, updates summary and report")
        self._save.clicked.connect(self._save_readings)
        self._readings_card.body.addLayout(fields)
        self._readings_card.body.addWidget(self._save)
        return self._readings_card

    def _build_chart_card(self) -> Card:
        card = Card(margin=10)
        self._heading = label("", "cardTitle")
        self._tags = TagBar()
        self._report = button("Open report")
        self._report.setToolTip("Opens folder with CSV, configuration, summary and graphs")
        self._report.clicked.connect(self._open_report)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        texts.addWidget(self._heading)
        texts.addWidget(self._tags)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addLayout(texts, 1)
        top.addWidget(self._report, 0, Qt.AlignmentFlag.AlignTop)

        self._charts = RunCharts(interactive=True)
        self._stack = QStackedWidget()
        self._legends = QStackedWidget()
        self._legends.setFixedHeight(18)
        for plot in self._charts.all:
            self._stack.addWidget(plot)
            legend = QWidget()
            row = QHBoxLayout(legend)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(12)
            row.addStretch()
            for entry in plot.LEGEND:
                row.addWidget(legend_entry(*entry))
            if plot is not self._charts.performance:
                row.addWidget(holds_entry())
            self._legends.addWidget(legend)
        self._tabs = Segmented(["Thermal", "Electrical", "Power / PWM", "Performance"], compact=True)
        self._tabs.selected.connect(self._show_tab)
        self._stack.setToolTip("Scroll: zoom, drag: pan")
        self._x_title = label("", "muted")
        footer = QHBoxLayout()
        footer.addWidget(self._x_title)
        footer.addWidget(self._legends, 1)

        card.body.setSpacing(6)
        card.body.addLayout(top)
        card.body.addWidget(self._tabs)
        card.body.addWidget(self._stack, 1)
        card.body.addLayout(footer)
        return card

    def _build_summary_card(self) -> Card:
        card = Card(" ", margin=10)
        self._summary_title = card.findChild(QLabel)
        self._headline = label("", "value")
        self._step_unit = Segmented([name for name, _, _ in UNITS], compact=True)
        self._step_unit.selected.connect(self._on_unit_changed)
        self._export = button("Export LUT", "primary")
        self._export.clicked.connect(self._export_lut)
        for widget in (self._headline, self._step_unit, self._export):
            card.title_row.addWidget(widget)

        self._table = FigureTable(("Hold 1", "Hold 2", "Change"), METRIC_WIDTH, VALUE_MAX_WIDTH)
        for column in range(self._table.columnCount()):
            self._table.horizontalHeaderItem(column).setTextAlignment(RIGHT)
        self._steps_table = self._build_steps_table()
        self._empty = label("", "empty")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._summary = QStackedWidget()
        for page in (self._table, self._steps_table, self._empty):
            self._summary.addWidget(page)
        self._note = label("", "muted")
        card.body.addWidget(self._summary, 1)
        card.body.addWidget(self._note)
        card.setMinimumHeight(150)
        return card

    def _build_steps_table(self) -> QTableWidget:
        """Performance table of Profile C. The thrust can be edited when it was read from a scale."""
        table = make_table((f"PWM ({US})", "Voltage (V)", "Current (A)", "Power (W)", "Thrust (g)", "g/W"))
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.SelectedClicked
        )
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column in range(table.columnCount()):
            table.horizontalHeaderItem(column).setTextAlignment(RIGHT)
        table.itemChanged.connect(self._on_step_edited)
        return table

    # ---------------------------------------------------------------- Run list
    def open_run(self, path: Path) -> None:
        """Selects a run from outside, used by "Open run" on the Live Dashboard."""
        self._list.reveal(path)
        self._on_selected()

    def _on_selected(self) -> None:
        """One selected run is shown. Several are only meant for Delete, the shown one stays."""
        self._show_delete()
        paths = self._list.selected_paths()
        if len(paths) == 1:
            self._load(paths[0])

    def _show_delete(self) -> None:
        count = len(self._list.selected_paths())
        self._delete.setText(f"Delete selected ({count})" if count > 1 else "Delete selected")
        set_available(self._delete, "" if count else "No run selected", "Moves CSV and report folder to Recycle Bin")

    def _delete_selected(self) -> None:
        """Moves the selected runs with their report folders to the Recycle Bin, after a question."""
        paths = [path for path in self._list.selected_paths() if path != self._list.active_path]
        if self._controller.motor_active:
            text = message("DELETE BLOCKED", "motor active", "Stop motor first.")  # The question would cover E-STOP
            self._controller.notice.emit(Level.WARNING, text)
            return
        if any(path in self._reports for path in paths):
            text = message("DELETE BLOCKED", "report still being written", "Retry in 2 s.")
            self._controller.notice.emit(Level.WARNING, text)
            return
        if not paths:
            return
        what = paths[0].stem if len(paths) == 1 else f"{len(paths)} runs"
        issue = message("DELETE", what)
        if not confirm(self, "Delete runs", issue, "Move CSV and report folder to Recycle Bin?", "Delete"):
            return
        failed = [path for path in paths if not self._move_to_trash(path)]
        if self._run is not None and self._run.path in paths and self._run.path not in failed:
            self._show_run(None)
        self._list.reload()
        if failed:
            text = message("DELETE FAILED", f"{len(failed)} of {len(paths)} runs in use", "Close Excel or Explorer, retry.")
            self._controller.notice.emit(Level.WARNING, text)

    @staticmethod
    def _move_to_trash(path: Path) -> bool:
        """The folder first: if it is in use, the run stays complete."""
        for target in (report_folder(path), path):
            if target.exists():
                QFile.moveToTrash(str(target))
                if target.exists():
                    return False
        return True

    def _open_file(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self, "Open run", str(self._directory), "CSV files (*.csv)")
        if name:
            self._list.select(set())
            self._on_selected()
            self._load(Path(name))

    def _open_folder(self) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._directory)))

    # ---------------------------------------------------------------- One run
    def _load(self, path: Path) -> None:
        try:
            run = load_run(path)
        except (OSError, RunFormatError) as error:
            self._show_run(None, message("FILE NOT READABLE", f"{path.name}, {error}"))
            return
        self._show_run(run)

    def _show_run(self, run: Run | None, text: str = "Select a run") -> None:
        """Fills the whole page with a run, or empties it and shows a message."""
        self._run = run
        self._report.setEnabled(run is not None)
        self._charts.show(run)
        self._tabs.set_text(2, "Thrust / PWM" if run is not None and run.has_load_cell else "Power / PWM")
        self._tabs.set_option_visible(PERFORMANCE_TAB, run is not None and run.is_sweep)
        self._show_tab(self._tabs.index)
        self._heading.setText(run.path.stem if run else "No run selected")
        self._tags.set_tags(self._header_tags(run) if run else [])
        self._show_readings()
        self._show_summary(run, text)

    @staticmethod
    def _header_tags(run: Run) -> list[tuple[str, str]]:
        """Everything about the run in one line, the longest entry last."""
        meta = run.metadata
        result = meta.get("result", "incomplete")
        status, tone = status_tag(result)
        profile = meta.get("profile", "unknown")
        name = f"{profile[:1]} {profile[2:].strip(' ()')}".strip()
        idle = run.idle_voltage_v
        ceiling = "\u2265" if run.idle_voltage_clipped else ""
        return [
            (status if result == "completed" else f"{status}: {result}", tone),
            ("MOCK" if is_mock(meta) else "", "muted"),
            (f"Profile {name}", ""),
            (meta.get("thruster_id", ""), ""),
            (f"{run.duration_s:.1f} s", ""),
            (f"Idle {ceiling}{idle:.2f} V" if np.isfinite(idle) else "", ""),
            (meta.get("esc", ""), ""),
        ]

    def _show_tab(self, index: int) -> None:
        """The third tab is power for scale runs and thrust for load cell runs."""
        charts = self._charts
        plot = (charts.thermal, charts.electrical, charts.third(self._run), charts.performance)[index]
        self._x_title.setText(f"PWM ({US})" if index == PERFORMANCE_TAB else "Time since START (s)")
        page = self._charts.all.index(plot)
        self._stack.setCurrentIndex(page)
        self._legends.setCurrentIndex(page)

    # ---------------------------------------------------------------- Summary
    def _show_summary(self, run: Run | None, text: str = "") -> None:
        """Endurance values for Profile A, both holds for Profile B, the step table for Profile C."""
        is_sweep = run is not None and run.is_sweep
        self._export.setVisible(is_sweep)
        self._step_unit.setVisible(is_sweep and not run.has_load_cell)
        self._headline.setText("")
        self._note.setText("")
        if is_sweep:
            self._show_steps(run)
        elif run is not None:
            self._show_holds(run)
        else:
            self._show_empty("Summary", text)
        self._note.setVisible(bool(self._note.text()))

    def _show_empty(self, title: str, text: str) -> None:
        self._summary_title.setText(title)
        self._empty.setText(text)
        self._summary.setCurrentWidget(self._empty)

    def _show_holds(self, run: Run) -> None:
        single = run.metadata.get("profile", "").startswith("A") and "endurance_ms" in run.metadata
        title = "Endurance summary" if single else "Hold 1 vs Hold 2"
        comparison = compare_holds(run)
        if comparison is None:
            self._show_empty(title, "Run ended before first hold")
            return
        self._summary_title.setText(title)
        self._summary.setCurrentWidget(self._table)
        only_one = comparison.hold2 is None
        self._table.horizontalHeaderItem(0).setText("Hold" if single else "Hold 1")
        for column in (1, 2):
            self._table.setColumnHidden(column, only_one)
        self._headline.setText(self._holds_headline(run, comparison, single))
        if only_one and not single:
            self._note.setText("Run ended before Hold 2")
        if run.idle_voltage_clipped:
            self._note.setText("Idle voltage at divider limit, real sag is larger")

        first, second = comparison.hold1, comparison.hold2
        rows = [
            ("PWM", f"{first.pwm_us:.0f} {US}", f"{second.pwm_us:.0f} {US}" if second else "", ""),
            ("Hold time", f"{first.duration_s:.1f} s", f"{second.duration_s:.1f} s" if second else "", ""),
        ]
        rows += [(row.metric, row.hold1, row.hold2, row.change) for row in comparison.rows()]
        self._table.set_names([name for name, *_ in rows])
        for index, (_, *cells) in enumerate(rows):
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setFont(theme.mono_font(12))
                item.setTextAlignment(RIGHT)
                self._table.setItem(index, column, item)
        self._table.fit_columns()

    @staticmethod
    def _holds_headline(run: Run, comparison, single: bool) -> str:
        """The most important figure of the run, or that the thrust is missing."""
        if single or comparison.hold2 is None:
            value = comparison.hold1.efficiency_g_per_w
            return "NO THRUST DATA" if np.isnan(value) else f"{value:.2f} g/W"
        drop = comparison.thrust_drop_pct
        return "NO THRUST DATA" if np.isnan(drop) else f"Thrust {-drop + 0.0:+.1f} % in Hold 2"

    # ---------------------------------------------------------------- Performance table
    def _show_steps(self, run: Run) -> None:
        """One row per PWM step, plus the best efficiency and the largest voltage sag."""
        steps = sweep_steps(run)
        blocker = lut_blocker(run)
        set_available(self._export, blocker, "Writes PWM / thrust table as .h and .py to report folder")
        if not steps:
            self._show_empty("Performance sweep", "Run ended before first step")
            return
        self._summary_title.setText("Performance sweep")
        self._summary.setCurrentWidget(self._steps_table)
        rated = [step for step in steps if np.isfinite(step.efficiency_g_per_w)]
        best = max(rated, key=lambda step: step.efficiency_g_per_w, default=None)
        self._headline.setText(f"Best {best.efficiency_g_per_w:.2f} g/W at {best.pwm_us} {US}" if best else "NO THRUST DATA")
        sagging = [step for step in steps if np.isfinite(step.voltage_sag_v)]
        worst = max(sagging, key=lambda step: step.voltage_sag_v, default=None)
        notes = [f"Max voltage sag {worst.voltage_sag_v:.2f} V at {worst.pwm_us} {US}"] if worst else []
        missing = sum(np.isnan(step.thrust_g) for step in steps)
        if missing:
            notes.append(f"{missing} of {len(steps)} steps without thrust")
        if not run.has_load_cell:
            notes.append("Double-click Thrust to edit")
        self._note.setText(" \u00b7 ".join(notes))

        unit = self._unit.index
        editable = not run.has_load_cell and run.path != self._list.active_path
        self._steps_table.blockSignals(True)
        self._steps_table.horizontalHeaderItem(THRUST_COLUMN).setText(f"Thrust ({UNITS[unit][0]})")
        self._steps_table.setRowCount(len(steps))
        for index, step in enumerate(steps):
            thrust = "" if np.isnan(step.thrust_g) else format_reading(step.thrust_g, unit)
            cells = (
                str(step.pwm_us),
                format_value(step.voltage_v, "", 2).strip(),
                format_value(step.current_a, "", 2).strip(),
                format_value(step.power_w, "", 1).strip(),
                thrust or ("" if editable else "n/a"),
                format_value(step.efficiency_g_per_w, "", 2).strip(),
            )
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setFont(theme.mono_font(12))
                item.setTextAlignment(RIGHT)
                item.setData(Qt.ItemDataRole.UserRole, step.pwm_us)
                if column == THRUST_COLUMN and editable:
                    source = "Entered after run" if step.entered else f"{step.readings} recorded"
                    item.setToolTip(f"{source}, double-click to edit, empty = recorded value")
                else:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self._steps_table.setItem(index, column, item)
        self._steps_table.blockSignals(False)

    def _on_step_edited(self, item: QTableWidgetItem) -> None:
        """Stores the thrust of one step. An empty cell goes back to the recorded readings."""
        text = item.text().strip()
        grams = parse_reading(text, self._unit.index) if text else None
        if text and grams is None:
            self._controller.notice.emit(Level.WARNING, message("READING NOT SAVED", f"\"{text}\" is not a number", "Type grams or kgf."))
            QTimer.singleShot(0, lambda: self._show_run(self._run))
            return
        # The table is rebuilt, which must not happen while it still delivers this edit
        changes = {step_thrust_key(item.data(Qt.ItemDataRole.UserRole)): grams}
        QTimer.singleShot(0, lambda: self._store(changes))

    def _export_lut(self) -> None:
        try:
            header, module = export_lut(self._run)
        except (LutError, OSError) as error:
            self._controller.notice.emit(Level.WARNING, message("LUT NOT WRITTEN", str(error)))
            return
        warnings = lut_warnings(self._run)
        text = message("LUT SAVED", f"{header.name}, {module.name} in report folder", "; ".join(warnings))
        self._controller.notice.emit(Level.WARNING if warnings else Level.INFO, text)

    # ---------------------------------------------------------------- Scale readings
    def _on_unit_changed(self, index: int) -> None:
        for switch in (self._unit, self._step_unit):
            switch.select(index)
        self._show_readings()
        if self._run is not None and self._run.is_sweep:
            self._show_steps(self._run)

    def _show_readings(self) -> None:
        """Fills the fields with the values the summary uses, and says where they come from.

        The card is hidden when there is nothing to enter: load cell, performance sweep, no hold reached.
        """
        run = self._run
        reached = [stage for stage in HOLDS if run is not None and run.stage_span(stage) is not None]
        self._readings_card.setVisible(bool(reached) and not run.has_load_cell and not run.is_sweep)
        self._edited = False
        self._save.setEnabled(False)
        for stage, entry in self._entries.items():
            self._columns[stage].setVisible(stage in reached)
            entry.setEnabled(stage in reached and run.path != self._list.active_path)
            theme.restyle(entry, invalid=False)
            if stage not in reached:
                entry.setText("")
                continue
            recorded = run.recorded_thrust(stage)
            entered = run.entered_thrust(stage)
            value = entered if entered is not None else (float(recorded.mean()) if recorded.size else None)
            entry.setText("" if value is None else format_reading(value, self._unit.index))
            if entered is not None:
                text = "Entered after run"
            elif recorded.size:
                text = f"{recorded.size} recorded" + (", average" if recorded.size > 1 else "")
            else:
                text = "Missing"
            self._sources[stage].setText(text)

    def _on_reading_edited(self) -> None:
        self._edited = True
        self._save.setEnabled(True)
        for entry in self._entries.values():
            theme.restyle(entry, invalid=False)

    def _save_readings(self) -> None:
        """Writes the changed readings into the CSV file, then updates the page and the report."""
        if self._run is None or not self._edited:
            return
        changes: dict[str, float | None] = {}
        for stage, entry in self._entries.items():
            if not entry.isEnabled():
                continue
            text = entry.text().strip()
            grams = parse_reading(text, self._unit.index) if text else None
            if text and grams is None:
                theme.restyle(entry, invalid=True)
                self._sources[stage].setText("Not a number")
                return
            recorded = self._run.recorded_thrust(stage)
            is_recorded_value = recorded.size and text == format_reading(float(recorded.mean()), self._unit.index)
            changes[HOLD_THRUST_KEYS[stage]] = None if is_recorded_value else grams  # None: the recorded readings
        self._store(changes)

    def _store(self, changes: dict[str, float | None]) -> None:
        """Writes the readings into the CSV file, then updates the page and the report."""
        path = self._run.path
        try:
            save_readings(path, changes)
        except OSError as error:
            self._show_run(self._run)
            text = message("READING NOT SAVED", str(error), "Close CSV in other programs, retry.")
            self._controller.notice.emit(Level.WARNING, text)
            return
        self._load(path)
        self._queue_report(path)

    # ---------------------------------------------------------------- Report folder
    def _on_run_finished(self, path: Path, result: str) -> None:
        self._queue_report(path)
        self._list.reload()

    def _queue_report(self, path: Path) -> None:
        """The report is written piece by piece from the event loop, see report_steps().

        One that is being written right now is queued again, it may contain an older reading.
        """
        if path not in list(self._reports)[1:]:
            self._reports.append(path)
        if self._report_job is None:
            self._report_job = report_steps(self._reports[0])
            QTimer.singleShot(0, self._write_next_piece)

    def _write_next_piece(self) -> None:
        if self._report_job is None:
            return  # finish_reports() was faster
        path = self._reports[0]
        try:
            next(self._report_job)
        except StopIteration:
            if self._open_after_report == path:
                self._open_after_report = None
                self._show_folder(path)
        except (OSError, RunFormatError) as error:
            self._controller.notice.emit(Level.WARNING, message("REPORT NOT WRITTEN", f"{path.stem}, {error}", "Close files of this report, retry."))
        else:
            QTimer.singleShot(0, self._write_next_piece)
            return
        self._reports.popleft()
        self._report_job = report_steps(self._reports[0]) if self._reports else None
        if self._report_job is not None:
            QTimer.singleShot(0, self._write_next_piece)

    def finish_reports(self) -> None:
        """Writes everything that is still waiting. Called before the app closes."""
        while self._report_job is not None:
            self._write_next_piece()

    def _open_report(self) -> None:
        path = self._run.path
        if path not in self._reports and report_folder(path).is_dir():
            self._show_folder(path)
            return
        self._open_after_report = path
        if path not in self._reports:
            self._queue_report(path)

    @staticmethod
    def _show_folder(path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(report_folder(path))))
