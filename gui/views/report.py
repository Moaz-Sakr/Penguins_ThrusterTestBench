"""Charts of one recorded run, and the report folder that is written after every run."""

from __future__ import annotations

from pathlib import Path

import numpy as np

import theme
from analysis import Run, load_run, write_report_files
from protocol import Stage
from views.plots import CHANNELS, ElectricalPlot, PowerPlot, ThermalPlot, ThrustPlot, TimePlot, chart_card, legend_entry

GRAPH_SIZE = (1400, 560)  # Size of the PNG files, before screen scaling


class RunCharts:
    """The plots of a run with its limits and shaded holds. Used on screen and for the PNG files."""

    def __init__(self, interactive: bool = False) -> None:
        self.thermal = ThermalPlot(interactive)
        self.electrical = ElectricalPlot(interactive)
        self.power = PowerPlot(interactive)
        self.thrust = ThrustPlot(interactive)
        self.all: tuple[TimePlot, ...] = (self.thermal, self.electrical, self.power, self.thrust)
        self._regions = [(plot.add_region(), plot.add_region()) for plot in self.all]

    def third(self, run: Run | None) -> TimePlot:
        """Thrust is a curve only with a load cell; scale readings are markers on the power curve."""
        return self.thrust if run is not None and run.has_load_cell else self.power

    def show(self, run: Run | None) -> None:
        """None empties the plots."""
        if run is None:
            x, data, limits = np.empty(0), {name: np.empty(0) for name in CHANNELS}, {}
        else:
            x, data, limits = run.time_s, run.columns, run.metadata

        def limit(name: str) -> float | None:
            try:
                return float(limits[name])
            except (KeyError, ValueError):
                return None

        self.thermal.set_limits(limit("max_mosfet_c"), limit("max_heatsink_c"))
        self.electrical.set_limits(limit("max_current_a"))
        end = float(x[-1]) if x.size and x[-1] > 0 else 60.0
        spans = [run.stage_span(stage) if run else None for stage in (Stage.HOLD_1, Stage.HOLD_2)]
        for plot, regions in zip(self.all, self._regions):
            plot.setXRange(0, end, padding=0.01)
            plot.show_data(x, data)
            for region, span in zip(regions, spans):
                region.setVisible(span is not None)
                if span is not None:
                    region.setRegion(span)


def create_report(path: Path) -> Path:
    """Writes the report folder of a run: data.csv, config.json, summary.txt and three graphs.

    Raises OSError or RunFormatError. Calling it again updates the existing folder.
    """
    run = load_run(path)
    folder = write_report_files(run)
    charts = RunCharts()
    charts.show(run)
    third_name = "thrust_pwm" if run.has_load_cell else "power_pwm"
    for name, title, plot in (
        ("thermal", "Thermal (\u00b0C)", charts.thermal),
        ("electrical", "Electrical", charts.electrical),
        (third_name, "Thrust and PWM" if run.has_load_cell else "Power and PWM", charts.third(run)),
    ):
        card = chart_card(f"{title}, {run.path.stem}", plot)
        card.legend_row.addWidget(legend_entry("Holds", theme.PRIMARY))
        card.resize(*GRAPH_SIZE)
        if not card.grab().save(str(folder / f"{name}.png")):
            raise OSError(f"{name}.png could not be written")
        card.deleteLater()
    unused = charts.power if run.has_load_cell else charts.thrust
    unused.deleteLater()
    return folder
