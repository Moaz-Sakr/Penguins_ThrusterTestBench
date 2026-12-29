"""PyQtGraph charts in the app style, and the live chart panel."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

import theme
from analysis import SweepStep
from protocol import Telemetry, TestConfig, ThrustMode
from views.widgets import Card, Dot, Segmented, label

AXIS_WIDTH = 46  # Fixed, so the plot does not move when the labels get longer
REGION_ALPHA = 34
CHANNELS = ("voltage_v", "current_a", "power_w", "mosfet_c", "heatsink_c", "thrust_g", "pwm_us")


class TimePlot(pg.PlotWidget):
    """Time on x, one value axis on the left and optionally a second one on the right."""

    def __init__(self, right_axis: bool = False, interactive: bool = False) -> None:
        super().__init__(background=theme.SURFACE)
        self.setFrameShape(self.Shape.NoFrame)
        self.setMinimumHeight(110)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        plot = self.getPlotItem()
        plot.setMenuEnabled(False)
        plot.hideButtons()
        plot.setMouseEnabled(x=interactive, y=False)
        plot.getViewBox().setDefaultPadding(0)
        plot.showGrid(x=True, y=True, alpha=1.0)

        self._right_view: pg.ViewBox | None = None
        names = ["left", "bottom"]
        if right_axis:
            names.append("right")
            plot.showAxis("right")
            self._right_view = pg.ViewBox(enableMenu=False)
            self._right_view.setDefaultPadding(0)
            self._right_view.setMouseEnabled(x=interactive, y=False)
            plot.scene().addItem(self._right_view)
            plot.getAxis("right").linkToView(self._right_view)
            self._right_view.setXLink(plot.getViewBox())
            plot.getViewBox().sigResized.connect(self._align_right_view)
        for name in names:
            axis = plot.getAxis(name)
            axis.setTickFont(theme.mono_font(11))
            axis.setTextPen(theme.MUTED)
            axis.setPen(theme.BORDER)
            axis.setTickPen(pg.mkPen(theme.BORDER, width=1))
            axis.enableAutoSIPrefix(False)
            axis.setStyle(maxTickLevel=0, hideOverlappingLabels=True)
            axis.setZValue(-10)  # The grid belongs behind the curves and limit lines
            if name != "bottom":
                axis.setWidth(AXIS_WIDTH)
        if right_axis:
            plot.getAxis("right").setGrid(False)

    def sizeHint(self) -> QSize:
        return QSize(320, 180)  # PyQtGraph asks for 640 x 480, too much for the small cards

    def add_curve(self, color: str, right: bool = False) -> pg.PlotDataItem:
        curve = pg.PlotDataItem(
            pen=pg.mkPen(color, width=1.6, cosmetic=True),
            antialias=True,
            connect="finite",
            autoDownsample=True,
            downsampleMethod="peak",
        )
        curve.setZValue(10)
        if right:
            self._right_view.addItem(curve)
        else:
            self.addItem(curve)
        return curve

    def add_limit(self, color: str) -> pg.InfiniteLine:
        """Dashed horizontal line with a label. Its value is set later."""
        line = pg.InfiniteLine(
            angle=0,
            pen=pg.mkPen(color, width=1, style=Qt.PenStyle.DashLine),
            label="",
            labelOpts={"position": 0.01, "anchors": [(0, 1), (0, 1)], "color": color},
        )
        line.label.setFont(theme.ui_font(11))
        line.setZValue(5)
        self.addItem(line, ignoreBounds=True)
        return line

    def add_region(self) -> pg.LinearRegionItem:
        """Shaded time span, used for the holds."""
        color = QColor(theme.REGION)
        color.setAlpha(REGION_ALPHA)
        region = pg.LinearRegionItem(movable=False, brush=color, pen=pg.mkPen(None))
        region.setZValue(-20)
        self.addItem(region, ignoreBounds=True)
        return region

    def set_left_range(self, low: float, high: float) -> None:
        self.getPlotItem().getViewBox().setYRange(low, high, padding=0)

    def set_right_range(self, low: float, high: float) -> None:
        self._right_view.setYRange(low, high, padding=0)

    def _align_right_view(self) -> None:
        """PyQtGraph has no second value axis: the right one is a separate view kept on top of the plot."""
        main = self.getPlotItem().getViewBox()
        self._right_view.setGeometry(main.sceneBoundingRect())
        self._right_view.linkedViewChanged(main, self._right_view.XAxis)


def legend_entry(text: str, color: str, is_marker: bool = False) -> QWidget:
    entry = QWidget()
    if is_marker:
        symbol = Dot(color, 8)
    else:
        symbol = QWidget()
        symbol.setFixedSize(14, 3)
        symbol.setStyleSheet(f"background: {color}; border-radius: 1px;")
    layout = QHBoxLayout(entry)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addWidget(symbol)
    layout.addWidget(label(text, "muted"))
    return entry


def holds_entry() -> QWidget:
    """Legend of the shaded time spans."""
    entry = legend_entry("Hold", theme.REGION)
    swatch = entry.layout().itemAt(0).widget()
    swatch.setFixedSize(14, 10)
    color = QColor(theme.REGION)
    swatch.setStyleSheet(f"background: rgba({color.red()}, {color.green()}, {color.blue()}, 90);")
    return entry


def value_span(values: np.ndarray, low: float, high: float, margin: float) -> tuple[float, float]:
    """The default span, widened when the data leaves it."""
    finite = values[np.isfinite(values)]
    if finite.size:
        low = min(low, float(finite.min()) - margin)
        high = max(high, float(finite.max()) + margin)
    return low, high


class ThermalPlot(TimePlot):
    """MOSFET and heatsink temperature with their shutdown limits."""

    LEGEND = (("MOSFET", theme.SERIES_A), ("Heatsink", theme.SERIES_B))

    def __init__(self, interactive: bool = False) -> None:
        super().__init__(interactive=interactive)
        self._mosfet = self.add_curve(theme.SERIES_A)
        self._heatsink = self.add_curve(theme.SERIES_B)
        self._mosfet_limit = self.add_limit(theme.DANGER_TEXT)
        self._heatsink_limit = self.add_limit(theme.WARN_TEXT)
        self._ceiling = 0.0

    def set_limits(self, mosfet_c: float | None, heatsink_c: float | None) -> None:
        for line, name, limit in (
            (self._mosfet_limit, "MOSFET", mosfet_c),
            (self._heatsink_limit, "Heatsink", heatsink_c),
        ):
            line.setVisible(limit is not None)
            if limit is not None:
                line.setValue(limit)
                line.label.setFormat(f"{name} max {limit:.1f} \u00b0C")
        self._ceiling = max(mosfet_c or 60.0, heatsink_c or 0.0) + 10.0

    def show_data(self, x: np.ndarray, data: dict[str, np.ndarray]) -> None:
        self._mosfet.setData(x, data["mosfet_c"])
        self._heatsink.setData(x, data["heatsink_c"])
        both = np.concatenate((data["mosfet_c"], data["heatsink_c"]))
        self.set_left_range(*value_span(both, 15.0, self._ceiling, 4.0))


class ElectricalPlot(TimePlot):
    """Current on the left axis, voltage on the right one."""

    LEGEND = (("Current (A)", theme.SERIES_A), ("Voltage (V)", theme.SERIES_B))

    def __init__(self, interactive: bool = False) -> None:
        super().__init__(right_axis=True, interactive=interactive)
        self._current = self.add_curve(theme.SERIES_A)
        self._voltage = self.add_curve(theme.SERIES_B, right=True)
        self._limit = self.add_limit(theme.DANGER_TEXT)
        self._ceiling = 10.0

    def set_limits(self, current_a: float | None) -> None:
        self._limit.setVisible(current_a is not None)
        if current_a is not None:
            self._limit.setValue(current_a)
            self._limit.label.setFormat(f"Current max {current_a:.1f} A")
        self._ceiling = (current_a or 10.0) * 1.25

    def show_data(self, x: np.ndarray, data: dict[str, np.ndarray]) -> None:
        self._current.setData(x, data["current_a"])
        self._voltage.setData(x, data["voltage_v"])
        self.set_left_range(*value_span(data["current_a"], 0.0, self._ceiling, 1.0))
        volts = data["voltage_v"][np.isfinite(data["voltage_v"])]
        center = float(np.median(volts)) if volts.size else 12.0
        self.set_right_range(*value_span(volts, center - 1.5, center + 1.5, 0.3))


class ThrustPlot(TimePlot):
    """Thrust of the load cell and PWM. Only used in HX711 mode."""

    LEGEND = (("Thrust (g)", theme.SERIES_A), ("PWM (\u00b5s)", theme.SERIES_B))

    def __init__(self, interactive: bool = False) -> None:
        super().__init__(right_axis=True, interactive=interactive)
        self._thrust = self.add_curve(theme.SERIES_A)
        self._pwm = self.add_curve(theme.SERIES_B, right=True)

    def show_data(self, x: np.ndarray, data: dict[str, np.ndarray]) -> None:
        self._thrust.setData(x, data["thrust_g"])
        self._pwm.setData(x, data["pwm_us"])
        self.set_left_range(*value_span(data["thrust_g"], 0.0, 500.0, 60.0))
        self.set_right_range(*value_span(data["pwm_us"], 1000.0, 2000.0, 20.0))


class PowerPlot(TimePlot):
    """Power and PWM. Scale readings are marked on the power curve with their value."""

    LEGEND = (("Power (W)", theme.SERIES_A), ("PWM (\u00b5s)", theme.SERIES_B), ("Scale reading", theme.TEXT, True))
    MAX_LABELS = 40

    def __init__(self, interactive: bool = False) -> None:
        super().__init__(right_axis=True, interactive=interactive)
        self._power = self.add_curve(theme.SERIES_A)
        self._pwm = self.add_curve(theme.SERIES_B, right=True)
        self._readings = pg.ScatterPlotItem(
            size=10, symbol="o", brush=pg.mkBrush(theme.TEXT), pen=pg.mkPen(theme.SURFACE, width=2)
        )
        self._readings.setZValue(20)
        self.addItem(self._readings)
        self._labels: list[pg.TextItem] = []

    def show_data(self, x: np.ndarray, data: dict[str, np.ndarray]) -> None:
        power = data["power_w"]
        self._power.setData(x, power)
        self._pwm.setData(x, data["pwm_us"])
        self.set_left_range(*value_span(power, 0.0, 100.0, 25.0))
        self.set_right_range(*value_span(data["pwm_us"], 1000.0, 2000.0, 20.0))

        marked = np.flatnonzero(np.isfinite(data["thrust_g"]))[-self.MAX_LABELS :]
        heights = np.nan_to_num(power[marked])
        self._readings.setData(x[marked], heights)
        while len(self._labels) < marked.size:
            text = pg.TextItem(color=theme.TEXT)
            text.setFont(theme.mono_font(11))
            text.setZValue(20)
            self.addItem(text, ignoreBounds=True)
            self._labels.append(text)
        left, right = self.getPlotItem().getViewBox().viewRange()[0]
        for index, text in enumerate(self._labels):
            text.setVisible(index < marked.size)
            if index < marked.size:
                # Below the marker, where the PWM curve does not run, and inside the plot at its ends
                place = (x[marked[index]] - left) / (right - left)
                text.setAnchor((0.0 if place < 0.05 else 1.0 if place > 0.95 else 0.5, -0.35))
                text.setText(f"{data['thrust_g'][marked[index]]:.0f} g")
                text.setPos(x[marked[index]], heights[index])


class PerformancePlot(TimePlot):
    """Thrust and efficiency of a performance sweep, over the PWM instead of the time."""

    LEGEND = (("Thrust (g)", theme.SERIES_A), ("Efficiency (g/W)", theme.SERIES_B))

    def __init__(self, interactive: bool = False) -> None:
        super().__init__(right_axis=True, interactive=interactive)
        self._thrust = self.add_curve(theme.SERIES_A)
        self._efficiency = self.add_curve(theme.SERIES_B, right=True)

    def show_steps(self, steps: Sequence[SweepStep], neutral_us: int) -> None:
        """Steps without a reading are skipped. The curves stop at neutral, nothing was measured there."""
        ordered = sorted((step for step in steps if np.isfinite(step.thrust_g)), key=lambda step: step.pwm_us)
        split = sum(step.pwm_us < neutral_us for step in ordered)
        x = np.insert(np.array([float(step.pwm_us) for step in ordered]), split, neutral_us)
        thrust = np.insert(np.array([step.thrust_g for step in ordered], dtype=float), split, np.nan)
        gain = np.insert(np.array([step.efficiency_g_per_w for step in ordered], dtype=float), split, np.nan)
        for curve, values, color in ((self._thrust, thrust, theme.SERIES_A), (self._efficiency, gain, theme.SERIES_B)):
            set_marked_curve(curve, x, values, color)
        if ordered:
            self.setXRange(float(x.min()), float(x.max()), padding=0.04)
        self.set_left_range(*value_span(thrust, 0.0, 500.0, 60.0))
        self.set_right_range(*value_span(gain, 0.0, 10.0, 1.0))


def set_marked_curve(curve: pg.PlotDataItem, x: np.ndarray, values: np.ndarray, color: str) -> None:
    """Curve with a dot at every value. Values that are NaN are left out."""
    known = np.isfinite(values)
    curve.setData(x, values, symbol="o" if known.any() else None, symbolSize=7, symbolBrush=color, symbolPen=None)


def chart_card(title: str, plot: TimePlot) -> Card:
    """Card with title, legend and plot."""
    card = Card(margin=10)
    header = QHBoxLayout()
    header.setSpacing(12)
    header.addWidget(label(title, "cardTitle"))
    header.addStretch()
    for entry in plot.LEGEND:
        header.addWidget(legend_entry(*entry))
    card.legend_row = header
    card.body.setSpacing(4)
    card.body.addLayout(header)
    card.body.addWidget(plot, 1)
    return card


class History:
    """Telemetry of this connection in fixed-size arrays; the oldest half is dropped when full."""

    CAPACITY = 36000  # One hour at 10 Hz

    def __init__(self) -> None:
        self._time = np.empty(self.CAPACITY)
        self._data = {name: np.empty(self.CAPACITY) for name in CHANNELS}
        self._size = 0

    def clear(self) -> None:
        self._size = 0

    def append(self, sample: Telemetry) -> None:
        now = sample.timestamp_ms / 1000
        if self._size and now < self._time[self._size - 1]:
            self.clear()  # The controller restarted, its clock is back at zero
        if self._size == self.CAPACITY:
            half = self.CAPACITY // 2
            for array in (self._time, *self._data.values()):
                array[:half] = array[half:]
            self._size = half
        self._time[self._size] = now
        for name, array in self._data.items():
            value = getattr(sample, name)
            array[self._size] = np.nan if value is None else value
        self._size += 1

    def attach_thrust(self, grams: float) -> None:
        """Adds a scale reading to the newest sample."""
        if self._size:
            self._data["thrust_g"][self._size - 1] = grams

    def window(self, seconds: float) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """Samples of the last seconds; x is relative to the newest one (0 = now)."""
        if not self._size:
            return np.empty(0), {name: np.empty(0) for name in CHANNELS}
        time_s = self._time[: self._size]
        start = int(np.searchsorted(time_s, time_s[-1] - seconds))
        return (
            time_s[start:] - time_s[-1],
            {name: array[start : self._size] for name, array in self._data.items()},
        )


class LiveCharts(QWidget):
    """The three live charts. The third one depends on how thrust is measured."""

    WINDOWS = ((60, "1 min"), (300, "5 min"), (900, "15 min"))

    def __init__(self) -> None:
        super().__init__()
        self._history = History()
        self._thermal = ThermalPlot()
        self._electrical = ElectricalPlot()
        self._power = PowerPlot()
        self._thrust = ThrustPlot()
        self._plots = (self._thermal, self._electrical, self._power, self._thrust)
        self._third = QStackedWidget()
        self._third.addWidget(chart_card("Power and PWM", self._power))
        self._third.addWidget(chart_card("Thrust and PWM", self._thrust))

        self._window = Segmented([text for _, text in self.WINDOWS], compact=True)
        self._window.selected.connect(self._refresh)
        top = QHBoxLayout()
        top.addWidget(label("Live charts", "cardTitle"))
        top.addWidget(label("Time axis: s before now", "muted"))
        top.addStretch()
        top.addWidget(self._window)

        grid = QGridLayout()
        grid.setSpacing(8)
        grid.addWidget(chart_card("Thermal (\u00b0C)", self._thermal), 0, 0, 2, 1)
        grid.addWidget(chart_card("Electrical", self._electrical), 0, 1)
        grid.addWidget(self._third, 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addLayout(top)
        layout.addLayout(grid, 1)
        self.set_config(TestConfig())
        self._refresh()

    def set_config(self, config: TestConfig) -> None:
        self._thermal.set_limits(config.max_mosfet_c, config.max_heatsink_c)
        self._electrical.set_limits(config.max_current_a)
        index = 1 if config.thrust_mode is ThrustMode.HX711 else 0
        if index != self._third.currentIndex():
            self._third.setCurrentIndex(index)
            self._refresh()

    def attach_thrust(self, grams: float) -> None:
        self._history.attach_thrust(grams)
        self._refresh()

    def clear(self) -> None:
        self._history.clear()
        self._refresh()

    def append(self, sample: Telemetry) -> None:
        self._history.append(sample)
        if self.isVisible():
            self._refresh()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh()

    def _refresh(self) -> None:
        seconds = self.WINDOWS[self._window.index][0]
        x, data = self._history.window(seconds)
        for plot in self._plots:
            if plot.isVisible():
                plot.setXRange(-seconds, 0, padding=0)
                plot.show_data(x, data)
