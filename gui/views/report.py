"""Charts of one recorded run, and the report folder that is written after every run."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import numpy as np

from analysis import Run, load_run, report_folder, sweep_steps, write_report_files
from lut import refresh_lut
from views.plots import (
    CHANNELS,
    ElectricalPlot,
    PerformancePlot,
    PowerPlot,
    ThermalPlot,
    ThrustPlot,
    TimePlot,
    chart_card,
    holds_entry,
)

GRAPH_SIZE = (1400, 560)  # Size of the PNG files, before screen scaling


class RunCharts:
    """The plots of a run with its limits and shaded holds. Used on screen and for the PNG files."""

    def __init__(self, interactive: bool = False) -> None:
        self.thermal = ThermalPlot(interactive)
        self.electrical = ElectricalPlot(interactive)
        self.power = PowerPlot(interactive)
        self.thrust = ThrustPlot(interactive)
        self.performance = PerformancePlot(interactive)
        self._over_time: tuple[TimePlot, ...] = (self.thermal, self.electrical, self.power, self.thrust)
        self.all: tuple[TimePlot, ...] = (*self._over_time, self.performance)
        self._regions: dict[TimePlot, list] = {plot: [] for plot in self._over_time}

    def third(self, run: Run | None) -> TimePlot:
        """Thrust is a curve only with a load cell; scale readings are markers on the power curve."""
        return self.thrust if run is not None and run.has_load_cell else self.power

    def show(self, run: Run | None) -> None:
        """None empties the plots."""
        if run is None:
            x, data = np.empty(0), {name: np.empty(0) for name in CHANNELS}
        else:
            x, data = run.time_s, run.columns

        def limit(name: str) -> float | None:
            return run.number(name) if run else None

        self.thermal.set_limits(limit("max_mosfet_c"), limit("max_heatsink_c"))
        self.electrical.set_limits(limit("max_current_a"))
        end = float(x[-1]) if x.size and x[-1] > 0 else 60.0
        spans = run.hold_spans() if run else []
        for plot, regions in self._regions.items():
            plot.setXRange(0, end, padding=0.01)
            plot.show_data(x, data)
            while len(regions) < len(spans):
                regions.append(plot.add_region())
            for index, region in enumerate(regions):
                region.setVisible(index < len(spans))
                if index < len(spans):
                    region.setRegion(spans[index])
        is_sweep = run is not None and run.is_sweep
        self.performance.show_steps(sweep_steps(run) if is_sweep else [], run.neutral_us if is_sweep else 1500)


def create_report(path: Path) -> Path:
    """Writes the report folder of a run at once. Raises OSError or RunFormatError."""
    for _ in report_steps(path):
        pass
    return report_folder(path)


def report_steps(path: Path) -> Iterator[None]:
    """Writes data.csv, config.json, summary.txt and the graphs, one piece per step.

    The whole report takes about a second. Between the steps the window can send heartbeats and react
    to E-STOP: the bench is still armed when a test ends, and a silent app would disarm it.
    Calling it again updates the existing folder.
    """
    run = load_run(path)
    folder = write_report_files(run)
    refresh_lut(run)
    yield
    charts = RunCharts()
    yield
    charts.show(run)
    yield
    third = charts.third(run)
    graphs = [
        ("thermal", "Thermal (\u00b0C)", charts.thermal),
        ("electrical", "Electrical", charts.electrical),
        ("thrust_pwm", "Thrust and PWM", third) if run.has_load_cell else ("power_pwm", "Power and PWM", third),
    ]
    if run.is_sweep:
        graphs.append(("performance", "Thrust and efficiency over PWM", charts.performance))
    for name, title, plot in graphs:
        card = chart_card(f"{title}, {run.path.stem}", plot)
        if plot is not charts.performance:
            card.legend_row.addWidget(holds_entry())
        card.resize(*GRAPH_SIZE)
        if not card.grab().save(str(folder / f"{name}.png")):
            raise OSError(f"{name}.png could not be written")
        card.deleteLater()
        yield
    used = [plot for _, _, plot in graphs]
    for plot in charts.all:
        if plot not in used:
            plot.deleteLater()
