"""Compare Runs: two or more recorded runs side by side, for example different thrusters."""

from __future__ import annotations

from html import escape
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QModelIndex, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QHBoxLayout,
    QSplitter,
    QStackedWidget,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import theme
from analysis import Run, RunFormatError, load_run
from compare import aligned_time_s, comparison_notes, comparison_rows, load_points
from controller import BenchController, Level
from messages import US, message
from views.plots import TimePlot, set_marked_curve, value_span
from views.run_list import RunList, started_text, status_tag
from views.tables import FigureTable, RunHeader
from views.widgets import Card, ElidedLabel, Segmented, button, label

MAX_RUNS = len(theme.RUN_COLORS)
SPLIT_WIDTHS = (420, 1000)
SPLIT_HEIGHTS = (580, 420)
METRIC_WIDTH = 142
VALUE_MAX_WIDTH = 260

# Title, unit, decimals, lowest and highest value of an empty axis, and where the values come from
TIME_CHARTS = (
    ("Power", "W", 1, 0.0, 100.0, "power_w"),
    ("Current", "A", 2, 0.0, 10.0, "current_a"),
    ("Voltage", "V", 2, 11.0, 12.5, "voltage_v"),
    ("MOSFET", "\u00b0C", 1, 15.0, 60.0, "mosfet_c"),
)
PWM_CHARTS = (
    ("Thrust / PWM", "g", 1, 0.0, 500.0, "thrust_g"),
    ("Efficiency / PWM", "g/W", 2, 0.0, 10.0, "efficiency_g_per_w"),
)
CHARTS = TIME_CHARTS + PWM_CHARTS


def run_name(run: Run) -> str:
    """Short name of a run: thruster and start time."""
    return f"{run.metadata.get('thruster_id') or 'No ID'}, {started_text(run.path, run.metadata)}"


class DeltaDelegate(QStyledItemDelegate):
    """Number on the left, difference to the reference run in its own column on the right."""

    ROLE = Qt.ItemDataRole.UserRole + 2
    MARGIN = 6

    def _delta_width(self) -> int:
        return QFontMetrics(theme.mono_font(12)).horizontalAdvance("+100.0 %") + 7

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        super().paint(painter, option, index)  # Line below the row, the item itself has no text
        text, delta, tone = index.data(self.ROLE) or ("", "", "")
        colors = {"ok": theme.OK_TEXT, "warn": theme.WARN_TEXT, "danger": theme.DANGER_TEXT, "muted": theme.MUTED}
        cell = option.rect.adjusted(self.MARGIN, 0, -self.MARGIN, 0)
        split = cell.right() - self._delta_width()
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        painter.save()
        painter.setFont(theme.mono_font(12))
        painter.setPen(QColor(colors.get(tone, theme.TEXT)))
        painter.drawText(QRect(cell.left(), cell.top(), split - cell.left(), cell.height()), right, text)
        painter.setPen(QColor(theme.SERIES_A))
        painter.drawText(QRect(split, cell.top(), cell.right() - split, cell.height()), right, delta)
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        text = (index.data(self.ROLE) or ("",))[0]
        width = QFontMetrics(theme.mono_font(12)).horizontalAdvance(text) + self._delta_width() + 2 * self.MARGIN + 2
        return QSize(width, option.rect.height())


class HoverPlot(TimePlot):
    """Plot with a crosshair and a box that lists the value of every curve under the cursor."""

    def __init__(self) -> None:
        super().__init__(interactive=True)
        self._series: list[tuple[str, str, np.ndarray, np.ndarray]] = []  # Name, color, x, values
        self._x_unit = ""
        self._unit = ""
        self._decimals = 1
        pen = pg.mkPen(theme.MUTED, width=1, style=Qt.PenStyle.DashLine)
        self._cross = (pg.InfiniteLine(angle=90, pen=pen), pg.InfiniteLine(angle=0, pen=pen))
        for line in self._cross:
            line.setZValue(30)
            line.hide()
            self.addItem(line, ignoreBounds=True)
        self._readout = label("", "readout")
        self._readout.setParent(self)
        self._readout.setTextFormat(Qt.TextFormat.RichText)
        self._readout.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._readout.hide()
        self._moves = pg.SignalProxy(self.scene().sigMouseMoved, rateLimit=30, slot=self._on_move)

    def set_series(self, series, x_unit: str, unit: str, decimals: int) -> None:
        self._series, self._x_unit, self._unit, self._decimals = series, x_unit, unit, decimals
        self._hide_cross()

    def readout_text(self) -> str:
        return self._readout.text() if self._readout.isVisible() else ""

    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.Type.Leave:
            self._hide_cross()
        return super().viewportEvent(event)

    def _hide_cross(self) -> None:
        self._readout.hide()
        for line in self._cross:
            line.hide()

    def _on_move(self, arguments) -> None:
        self.show_at(arguments[0])

    def show_at(self, position) -> None:
        """Position in scene coordinates."""
        view = self.getPlotItem().getViewBox()
        if not self._series or not view.sceneBoundingRect().contains(position):
            self._hide_cross()
            return
        point = view.mapSceneToView(position)
        rows, x = [], point.x()
        for name, color, times, values in self._series:
            shown = "--"
            if times.size:
                nearest = int(np.argmin(np.abs(times - x)))
                inside = times[0] - 0.5 <= x <= times[-1] + 0.5
                if inside and np.isfinite(values[nearest]):
                    shown = f"{values[nearest]:.{self._decimals}f} {self._unit}"
            rows.append(
                f'<tr><td><span style="color:{color}">{escape(name)}</span></td>'
                f'<td align="right">&nbsp;&nbsp;{escape(shown)}</td></tr>'
            )
        head = f"{x:.0f} {self._x_unit}" if self._x_unit == US else f"{x:.1f} {self._x_unit}"
        self._readout.setText(f"{head}<table>{''.join(rows)}</table>")
        self._readout.adjustSize()
        self._cross[0].setPos(x)
        self._cross[1].setPos(point.y())
        for line in self._cross:
            line.show()
        place = self.mapFromScene(position) + QPoint(14, 14)
        if place.x() + self._readout.width() > self.width() - 6:
            place.setX(place.x() - self._readout.width() - 28)
        place.setY(max(4, min(place.y(), self.height() - self._readout.height() - 6)))
        self._readout.move(place)
        self._readout.show()
        self._readout.raise_()


class CompareView(QWidget):
    """The selection is made here and does not change the run shown in Sessions."""

    title = "Compare Runs"

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self._runs: dict[Path, Run] = {}  # Ticked runs in the order they were ticked

        self._right = QSplitter(Qt.Orientation.Vertical)
        self._right.addWidget(self._build_chart_card())
        self._table_card = self._build_table_card()
        self._right.addWidget(self._table_card)
        self._right.setSizes(SPLIT_HEIGHTS)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self._build_list_card())
        split.addWidget(self._right)
        split.setSizes(SPLIT_WIDTHS)
        split.setStretchFactor(1, 1)
        for splitter in (split, self._right):
            splitter.setHandleWidth(8)
            splitter.setChildrenCollapsible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(split)

        controller.run_finished.connect(lambda path, result: self._reload_if_visible())
        self._refresh()

    # ---------------------------------------------------------------- Construction
    def _build_list_card(self) -> Card:
        card = Card("Runs to compare", f"Tick 2\u2013{MAX_RUNS} runs, first tick = reference")
        clear = button("Clear ticks")
        clear.clicked.connect(self._clear)
        card.title_row.addWidget(clear, 0, Qt.AlignmentFlag.AlignTop)
        self._list = RunList(self._controller, tickable=True)
        self._list.ticked.connect(self._on_ticked)
        card.body.addWidget(self._list, 1)
        return card

    def _build_chart_card(self) -> Card:
        card = Card(margin=10)
        self._charts = Segmented([title for title, *_ in CHARTS], compact=True)
        self._charts.selected.connect(lambda index: self._draw())
        self._plot = HoverPlot()
        self._curves = [self._plot.add_curve(color) for color in theme.RUN_COLORS]
        self._axis_title = ElidedLabel("muted")
        self._axis_title.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._legend = label("", "muted", wrap=True)
        self._legend.setTextFormat(Qt.TextFormat.RichText)
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(self._charts)
        top.addWidget(self._axis_title, 1)
        chart = QWidget()
        chart_layout = QVBoxLayout(chart)
        chart_layout.setContentsMargins(0, 0, 0, 0)
        chart_layout.setSpacing(6)
        chart_layout.addLayout(top)
        chart_layout.addWidget(self._plot, 1)
        chart_layout.addWidget(self._legend)

        self._empty = label("", "empty")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._stack = QStackedWidget()
        self._stack.addWidget(chart)
        self._stack.addWidget(self._empty)
        card.body.addWidget(self._stack, 1)
        card.setMinimumHeight(200)
        return card

    def _build_table_card(self) -> Card:
        card = Card("Key figures", margin=10)
        self._notes = ElidedLabel("muted")
        self._notes.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        card.title_row.addWidget(self._notes, 4)
        self._table = FigureTable((), METRIC_WIDTH, VALUE_MAX_WIDTH)
        self._header = RunHeader()
        self._header.setDefaultAlignment(self._table.horizontalHeader().defaultAlignment())
        self._table.setHorizontalHeader(self._header)
        self._table.setItemDelegate(DeltaDelegate(self._table))
        card.body.addWidget(self._table, 1)
        card.setMinimumHeight(140)
        return card

    # ---------------------------------------------------------------- Run list
    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.reload()

    def _reload_if_visible(self) -> None:
        if self.isVisible():
            self.reload()

    def reload(self) -> None:
        """Reads the log folder again. Ticked runs are loaded again, their readings may have changed."""
        files = self._list.files()
        self._runs = {path: run for path in self._runs if path in files and (run := self._load(path)) is not None}
        self._list.set_colors(self._colors())
        self._list.reload()
        self._refresh()

    def _load(self, path: Path) -> Run | None:
        try:
            return load_run(path)
        except (OSError, RunFormatError) as error:
            self._controller.notice.emit(Level.WARNING, message("FILE NOT READABLE", f"{path.name}, {error}"))
            return None

    def _colors(self) -> dict[Path, str]:
        return dict(zip(self._runs, theme.RUN_COLORS))

    def _on_ticked(self, path: Path, checked: bool) -> None:
        if not checked:
            self._runs.pop(path, None)
        elif path not in self._runs:
            if len(self._runs) >= MAX_RUNS:
                text = message("LIMIT REACHED", f"{MAX_RUNS} runs ticked", "Untick one first.")
                self._controller.notice.emit(Level.WARNING, text)
            elif run := self._load(path):
                self._runs[path] = run
        self._list.set_colors(self._colors())
        self._refresh()

    def _clear(self) -> None:
        self._runs = {}
        self.reload()

    # ---------------------------------------------------------------- Charts and table
    def _refresh(self) -> None:
        ready = len(self._runs) >= 2
        self._stack.setCurrentIndex(0 if ready else 1)
        self._table_card.setVisible(ready)
        if not ready:
            self._empty.setText(message(f"{len(self._runs)} of 2 runs ticked", "", "Tick at least 2 runs to compare."))
            return
        self._draw()
        self._show_legend()
        self._show_table()

    def _draw(self) -> None:
        index = self._charts.index
        title, unit, decimals, low, high, column = CHARTS[index]
        over_time = index < len(TIME_CHARTS)
        quantity = title.partition(" /")[0]
        self._axis_title.setText(f"{quantity} ({unit}) over {'time since first ramp (s)' if over_time else f'PWM ({US})'}")
        runs = list(self._runs.values())
        series = []
        for number, curve in enumerate(self._curves):
            if number >= len(runs):
                curve.setData([], [])
                continue
            run, color = runs[number], theme.RUN_COLORS[number]
            if over_time:
                time_s = aligned_time_s(run)
                moving = time_s >= 0
                x, values = time_s[moving], run.columns[column][moving]
                curve.setData(x, values, symbol=None)
            else:
                # The first point at each PWM, so Hold 2 of Profile B does not hide Hold 1
                points = {point.pwm_us: getattr(point, column) for point in reversed(load_points(run))}
                points = {pwm: value for pwm, value in points.items() if np.isfinite(value)}
                if min(points, default=0) < run.neutral_us < max(points, default=0):
                    points[float(run.neutral_us)] = np.nan  # Nothing was measured there
                x = np.array(sorted(points), dtype=float)
                values = np.array([points[pwm] for pwm in x], dtype=float)
                set_marked_curve(curve, x, values, color)
            series.append((run_name(run), color, x, values))
        self._plot.set_series(series, "s" if over_time else US, unit, decimals)
        x = np.concatenate([entry[2] for entry in series]) if series else np.empty(0)
        if not x.size:
            x = np.array((0.0, 60.0) if over_time else (1500.0, 1900.0))
        self._plot.setXRange(float(x.min()), max(float(x.max()), float(x.min()) + 1.0), padding=0.02)
        values = np.concatenate([entry[3] for entry in series]) if series else np.empty(0)
        self._plot.set_left_range(*value_span(values, low, high, (high - low) * 0.06))

    def _show_legend(self) -> None:
        """Wraps between the entries when the window is narrow, never inside one."""
        entries = []
        for run, color in zip(self._runs.values(), theme.RUN_COLORS):
            name = escape(run_name(run)).replace(" ", "&nbsp;")
            entries.append(f'<span style="color:{color}; font-size:17px">\u25cf</span>&nbsp;{name}')
        self._legend.setText(" &nbsp;&nbsp; ".join(entries))

    def _show_table(self) -> None:
        runs = list(self._runs.values())
        rows = comparison_rows(runs)
        status = []
        for run in runs:
            text, tone = status_tag(run.metadata.get("result", "incomplete"))
            status.append((text, "" if status else "REF", tone))
        cells = [("Status", status)] + [(metric, [(cell.text, cell.delta, "") for cell in row]) for metric, row in rows]

        self._table.setColumnCount(len(runs))
        heads = {}
        for column, (run, color) in enumerate(zip(runs, theme.RUN_COLORS)):
            heads[column] = (run_name(run), color)
            head = QTableWidgetItem("")
            head.setToolTip(run.path.name)
            self._table.setHorizontalHeaderItem(column, head)
        self._header.set_runs(heads)
        self._table.set_names([metric for metric, _ in cells])
        for index, (_, values) in enumerate(cells):
            for column, value in enumerate(values):
                item = QTableWidgetItem()
                item.setData(DeltaDelegate.ROLE, value)
                self._table.setItem(index, column, item)
        self._table.fit_columns()
        notes = comparison_notes(runs)
        self._notes.setText(" \u00b7 ".join([f"Change vs {run_name(runs[0])} (REF)", *notes]))
