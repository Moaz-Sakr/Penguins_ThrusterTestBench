"""Sessions & Compare: recorded runs, their curves and the Hold 1 / Hold 2 comparison."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import theme
from analysis import Run, RunFormatError, compare_holds, load_run, read_metadata, report_folder, save_hold_readings
from controller import BenchController, Level
from protocol import Stage
from views.plots import legend_entry
from views.report import RunCharts, create_report
from views.scale import UNITS, format_reading, parse_reading
from views.widgets import Card, Segmented, button, label

ROW_HEIGHT = 28
HOLDS = (Stage.HOLD_1, Stage.HOLD_2)


LEFT_WIDTH = 374


def make_table(headers: tuple[str, ...]) -> QTableWidget:
    """Read-only table in the app style."""
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
    table.setShowGrid(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    table.horizontalHeader().setHighlightSections(False)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return table


def _started_text(path: Path, metadata: dict[str, str]) -> str:
    """Start time from the metadata, or from the file name of an incomplete file."""
    try:
        if "started" in metadata:
            started = datetime.fromisoformat(metadata["started"])
        else:
            started = datetime.strptime(path.stem[4:19], "%Y%m%d_%H%M%S")
    except ValueError:
        return path.stem[4:]
    return f"{started:%d %b  %H:%M}"  # The full name with the year is in the tooltip


class SessionsView(QWidget):
    """List of runs and scale readings on the left, charts and comparison of the selected run on the right."""

    title = "Sessions & Compare"

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self._directory = controller.logger.directory
        self._run: Run | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(12)
        left.addWidget(self._build_list_card(), 1)
        left.addWidget(self._build_readings_card())
        layout.addLayout(left)
        right = QVBoxLayout()
        right.setSpacing(12)
        right.addWidget(self._build_chart_card(), 1)
        right.addWidget(self._build_compare_card())
        layout.addLayout(right, 1)

        controller.run_finished.connect(self._on_run_finished)
        self._show_run(None)
        self.reload()

    # ---------------------------------------------------------------- Construction
    def _build_list_card(self) -> Card:
        card = Card("Recorded runs", "One CSV file per START")
        card.setFixedWidth(LEFT_WIDTH)
        self._list = make_table(("Started", "Profile", "Thruster", "Result"))
        self._list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._list.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        header = self._list.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._list.itemSelectionChanged.connect(self._on_selected)

        self._empty = label("No runs yet. Start a test from the Live Dashboard.", "muted", wrap=True)
        refresh = button("Refresh")
        refresh.clicked.connect(self.reload)
        open_file = button("Open CSV")
        open_file.clicked.connect(self._open_file)
        folder = button("Open folder")
        folder.clicked.connect(self._open_folder)
        actions = QHBoxLayout()
        for widget in (open_file, folder, refresh):
            actions.addWidget(widget)
        card.body.addWidget(self._empty)
        card.body.addWidget(self._list, 1)
        card.body.addLayout(actions)
        return card

    def _build_readings_card(self) -> Card:
        self._readings_card = Card("Scale readings", "For runs without a load cell", margin=16)
        self._readings_card.setFixedWidth(LEFT_WIDTH)
        self._unit = Segmented([name for name, _, _ in UNITS], compact=True)
        self._unit.selected.connect(lambda index: self._show_readings())
        self._readings_card.title_row.addWidget(self._unit, 0, Qt.AlignmentFlag.AlignTop)

        self._entries: dict[Stage, QLineEdit] = {}
        self._sources: dict[Stage, QLabel] = {}
        fields = QHBoxLayout()
        fields.setSpacing(12)
        for stage, name in zip(HOLDS, ("Hold 1", "Hold 2")):
            entry = QLineEdit()
            entry.setProperty("numeric", True)
            entry.setPlaceholderText("No reading")
            entry.textEdited.connect(self._on_reading_edited)
            entry.returnPressed.connect(self._save_readings)
            source = label("", "muted")
            column = QVBoxLayout()
            column.setSpacing(4)
            column.addWidget(label(name))
            column.addWidget(entry)
            column.addWidget(source)
            fields.addLayout(column, 1)
            self._entries[stage] = entry
            self._sources[stage] = source
        self._save = button("Save readings", "primary")
        self._save.setToolTip("Stores the values in the CSV file and updates the comparison and the report folder")
        self._save.clicked.connect(self._save_readings)
        self._readings_card.body.addLayout(fields)
        self._readings_card.body.addWidget(self._save)
        return self._readings_card

    def _build_chart_card(self) -> Card:
        card = Card(margin=16)
        self._heading = label("", "cardTitle")
        self._details = label("", "muted", wrap=True)
        self._report = button("Open report")
        self._report.setToolTip("Opens the folder with the raw data, configuration, summary and graphs of this run")
        self._report.clicked.connect(self._open_report)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(self._heading)
        texts.addWidget(self._details)
        top = QHBoxLayout()
        top.addLayout(texts, 1)
        top.addWidget(self._report, 0, Qt.AlignmentFlag.AlignTop)

        self._charts = RunCharts(interactive=True)
        self._stack = QStackedWidget()
        self._legends = QStackedWidget()
        self._legends.setFixedHeight(22)
        for plot in self._charts.all:
            self._stack.addWidget(plot)
            legend = QWidget()
            row = QHBoxLayout(legend)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(14)
            row.addStretch()
            for entry in plot.LEGEND:
                row.addWidget(legend_entry(*entry))
            row.addWidget(legend_entry("Holds", theme.PRIMARY))
            self._legends.addWidget(legend)
        self._tabs = Segmented(["Thermal", "Electrical", "Power and PWM"])
        self._tabs.selected.connect(self._show_tab)
        self._stack.setToolTip("Scroll to zoom, drag to pan")
        footer = QHBoxLayout()
        footer.addWidget(label("Seconds since START", "muted"))
        footer.addWidget(self._legends, 1)

        card.body.addLayout(top)
        card.body.addWidget(self._tabs)
        card.body.addWidget(self._stack, 1)
        card.body.addLayout(footer)
        return card

    def _build_compare_card(self) -> Card:
        card = Card(" ")
        self._compare_title = card.findChild(QLabel)
        self._headline = QLabel()
        self._headline.setProperty("role", "value")
        card.title_row.addWidget(self._headline)
        self._table = make_table(("Metric", "Hold 1", "Hold 2", "Change"))
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self._table.setColumnWidth(column, 120)
            self._table.horizontalHeaderItem(column).setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
        self._no_comparison = label("", "muted", wrap=True)
        card.body.addWidget(self._table)
        card.body.addWidget(self._no_comparison)
        return card

    # ---------------------------------------------------------------- Run list
    def reload(self) -> None:
        """Reads the log folder again and keeps the selection."""
        selected = self._run.path if self._run else None
        files = sorted(self._directory.glob("run_*.csv"), reverse=True)
        self._list.blockSignals(True)
        self._list.setRowCount(len(files))
        for row, path in enumerate(files):
            try:
                metadata = read_metadata(path)
            except OSError:
                metadata = {}
            result = metadata.get("result", "recording" if path == self._active_path() else "incomplete")
            cells = (_started_text(path, metadata), metadata.get("profile", "?")[:1], metadata.get("thruster_id") or "-", result)
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, path)
                item.setToolTip(f"{path.name}\nSource: {metadata.get('source', 'unknown')}\nResult: {result}")
                self._list.setItem(row, column, item)
        self._list.blockSignals(False)
        self._empty.setVisible(not files)
        self._list.setVisible(bool(files))
        if selected in files:
            self._select(selected)

    def _active_path(self) -> Path | None:
        """The file that is being recorded right now. It must not be edited."""
        logger = self._controller.logger
        return logger.path if logger.active else None

    def _select(self, path: Path) -> None:
        for row in range(self._list.rowCount()):
            if self._list.item(row, 0).data(Qt.ItemDataRole.UserRole) == path:
                self._list.selectRow(row)
                return

    def open_run(self, path: Path) -> None:
        """Selects a run from outside, used by "Open in Sessions"."""
        self.reload()
        self._list.clearSelection()
        self._select(path)

    def _on_selected(self) -> None:
        items = self._list.selectedItems()
        if items:
            self._load(items[0].data(Qt.ItemDataRole.UserRole))

    def _open_file(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self, "Open run", str(self._directory), "CSV files (*.csv)")
        if name:
            self._list.clearSelection()
            self._load(Path(name))

    def _open_folder(self) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._directory)))

    # ---------------------------------------------------------------- One run
    def _load(self, path: Path) -> None:
        try:
            run = load_run(path)
        except (OSError, RunFormatError) as error:
            self._show_run(None, f"{path.name} could not be opened. {error}")
            return
        self._show_run(run)

    def _show_run(self, run: Run | None, message: str = "Select a run on the left, or open a CSV file.") -> None:
        """Fills the whole page with a run, or empties it and shows a message."""
        self._run = run
        self._report.setEnabled(run is not None)
        self._charts.show(run)
        self._tabs.set_text(2, "Thrust and PWM" if run is not None and run.has_load_cell else "Power and PWM")
        self._show_tab(self._tabs.index)
        self._show_readings()
        self._show_comparison(run)
        if run is None:
            self._heading.setText("No run selected")
            self._details.setText(message)
            return

        meta = run.metadata
        self._heading.setText(run.path.stem)
        parts = [f"Profile {meta['profile']}" if "profile" in meta else "", meta.get("thruster_id", ""), meta.get("esc", "")]
        parts += [f"{run.duration_s:.1f} s", f"Result: {meta.get('result', 'incomplete')}"]
        if meta.get("source") == "simulator":
            parts.append("SIMULATED DATA")
        self._details.setText(" \u00b7 ".join(part for part in parts if part))

    def _show_tab(self, index: int) -> None:
        """The third tab is power for scale runs and thrust for load cell runs."""
        plot = (self._charts.thermal, self._charts.electrical, self._charts.third(self._run))[index]
        page = self._charts.all.index(plot)
        self._stack.setCurrentIndex(page)
        self._legends.setCurrentIndex(page)

    def _show_comparison(self, run: Run | None) -> None:
        comparison = compare_holds(run) if run else None
        self._table.setVisible(comparison is not None)
        self._no_comparison.setVisible(comparison is None)
        single = comparison is not None and comparison.hold2 is None
        self._compare_title.setText("Hold results" if single else "Hold 1 vs Hold 2")
        if comparison is None:
            self._headline.setText("")
            self._no_comparison.setText("This run ended before full power was reached." if run else "Select a run.")
            return

        self._table.setHorizontalHeaderLabels(("Metric", "Hold" if single else "Hold 1", "Hold 2", "Change"))
        for column in (2, 3):
            self._table.setColumnHidden(column, single)
        drop = comparison.thrust_drop_pct
        if single:
            value = comparison.hold1.efficiency_g_per_w
            self._headline.setText("Enter the scale reading for g/W" if np.isnan(value) else f"{value:.2f} g/W")
        elif np.isnan(drop):
            self._headline.setText("Enter both readings for the thrust drop" if not run.has_load_cell else "Thrust not measured")
        else:
            self._headline.setText(f"Avg thrust {abs(drop):.1f} % {'lower' if drop >= 0 else 'higher'} in Hold 2")
        rows = comparison.rows()
        self._table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for column, text in enumerate((row.metric, row.hold1, row.hold2, row.change)):
                item = QTableWidgetItem(text)
                if column:
                    item.setFont(theme.mono_font(13))
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self._table.setItem(index, column, item)
        header_height = self._table.horizontalHeader().sizeHint().height()
        self._table.setFixedHeight(header_height + ROW_HEIGHT * len(rows) + 4)

    # ---------------------------------------------------------------- Scale readings
    def _show_readings(self) -> None:
        """Fills the fields with the values the comparison uses, and says where they come from."""
        run = self._run
        self._readings_card.setVisible(run is None or not run.has_load_cell)
        editable = run is not None and run.path != self._active_path()
        for stage, entry in self._entries.items():
            recorded = run.recorded_thrust(stage) if run else np.empty(0)
            entered = run.entered_thrust(stage) if run else None
            has_hold = run is not None and run.stage_span(stage) is not None
            value = entered if entered is not None else (float(recorded.mean()) if recorded.size else None)
            entry.setText("" if value is None else format_reading(value, self._unit.index))
            entry.setEnabled(editable and has_hold)
            theme.restyle(entry, invalid=False)
            if run is not None and not has_hold:
                single_hold = stage is Stage.HOLD_2 and "endurance_ms" in run.metadata and run.metadata.get("profile", "").startswith("A")
                text = "Not in Profile A" if single_hold else "Hold not reached"
            elif entered is not None:
                text = "Entered after the run"
            elif recorded.size:
                text = f"{recorded.size} recorded" + (", average" if recorded.size > 1 else "")
            else:
                text = " "
            self._sources[stage].setText(text)
        self._edited = False
        self._save.setEnabled(False)

    def _on_reading_edited(self) -> None:
        self._edited = True
        self._save.setEnabled(True)
        for entry in self._entries.values():
            theme.restyle(entry, invalid=False)

    def _save_readings(self) -> None:
        """Writes the changed readings into the CSV file, then updates the page and the report."""
        if self._run is None or not self._edited:
            return
        changes: dict[Stage, float | None] = {}
        for stage, entry in self._entries.items():
            if not entry.isEnabled():
                continue
            text = entry.text().strip()
            grams = parse_reading(text, self._unit.index) if text else None
            if text and grams is None:
                theme.restyle(entry, invalid=True)
                self._sources[stage].setText("Enter a number")
                return
            recorded = self._run.recorded_thrust(stage)
            is_recorded_value = recorded.size and text == format_reading(float(recorded.mean()), self._unit.index)
            changes[stage] = None if is_recorded_value else grams  # None goes back to the recorded readings
        try:
            save_hold_readings(self._run.path, changes)
        except OSError as error:
            self._details.setText(f"The readings could not be saved. Close the CSV file in other programs. ({error})")
            return
        path = self._run.path
        self._load(path)
        self._write_report(path)

    # ---------------------------------------------------------------- Report folder
    def _on_run_finished(self, path: Path, result: str) -> None:
        self._write_report(path)
        self.reload()

    def _write_report(self, path: Path) -> bool:
        """False if it failed. The operator is told why."""
        try:
            create_report(path)
        except (OSError, RunFormatError) as error:
            self._controller.notice.emit(Level.WARNING, f"The report of {path.stem} could not be written: {error}")
            return False
        return True

    def _open_report(self) -> None:
        folder = report_folder(self._run.path)
        if folder.is_dir() or self._write_report(self._run.path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
