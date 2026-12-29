"""Compares two or more recorded runs, for example different thrusters. No Qt here."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from analysis import Run, compare_holds, format_value, sweep_steps
from protocol import Stage


@dataclass(frozen=True)
class LoadPoint:
    """One hold or one sweep step, whatever the profile was."""

    name: str
    pwm_us: float
    thrust_g: float
    efficiency_g_per_w: float
    power_w: float
    current_a: float
    voltage_v: float
    voltage_sag_v: float


def load_points(run: Run) -> list[LoadPoint]:
    """All holds of Profile A and B, or all steps of Profile C."""
    if run.is_sweep:
        return [
            LoadPoint(
                "step",
                step.pwm_us,
                step.thrust_g,
                step.efficiency_g_per_w,
                step.power_w,
                step.current_a,
                step.voltage_v,
                step.voltage_sag_v,
            )
            for step in sweep_steps(run)
        ]
    comparison = compare_holds(run)
    if comparison is None:
        return []
    holds = [(name, hold) for name, hold in (("Hold 1", comparison.hold1), ("Hold 2", comparison.hold2)) if hold]
    return [
        LoadPoint(
            name if len(holds) > 1 else "hold",
            hold.pwm_us,
            hold.avg_thrust_g,
            hold.efficiency_g_per_w,
            hold.avg_power_w,
            hold.avg_current_a,
            hold.avg_voltage_v,
            hold.voltage_sag_v,
        )
        for name, hold in holds
    ]


def reference_pwm(runs: list[Run]) -> float | None:
    """The highest PWM that every run has a load point for. None if they have no point in common."""
    common = set.intersection(*({point.pwm_us for point in load_points(run)} for run in runs)) if runs else set()
    return max(common) if common else None


def _point_at(run: Run, pwm_us: float | None) -> LoadPoint | None:
    """The first load point at this PWM. Without a common PWM the highest one of the run."""
    points = load_points(run)
    if not points:
        return None
    if pwm_us is None:
        return max(points, key=lambda point: point.pwm_us)
    return next(point for point in points if point.pwm_us == pwm_us)


@dataclass(frozen=True)
class Cell:
    """Value of one run, and its difference to the reference run where that makes sense."""

    text: str
    delta: str = ""


def comparison_rows(runs: list[Run]) -> list[tuple[str, list[Cell]]]:
    """Table rows: metric, then one cell per run. The first run is the reference."""
    pwm = reference_pwm(runs)
    points = [_point_at(run, pwm) for run in runs]
    rows = [
        ("Profile", [Cell(run.metadata.get("profile", "?")[:1]) for run in runs]),
        ("Compared at", [Cell(f"{point.pwm_us:.0f} \u00b5s" if point else "no hold") for point in points]),
    ]

    def add(metric: str, values: list[float], unit: str, decimals: int, percent: bool = True) -> None:
        """percent=False shows the difference in the unit itself, for voltages and temperatures."""
        cells = []
        for index, value in enumerate(values):
            base, delta = values[0], ""
            if index and np.isfinite(value) and np.isfinite(base):
                if not percent:
                    delta = f"{round(value - base, decimals) + 0.0:+.{decimals}f} {unit}"  # + 0.0 avoids "-0.0"
                elif abs(base) > 1e-6:
                    delta = f"{round((abs(value) - abs(base)) / abs(base) * 100, 1) + 0.0:+.1f} %"
            cells.append(Cell(format_value(value, unit, decimals), delta))
        rows.append((metric, cells))

    def at_point(name: str) -> list[float]:
        return [getattr(point, name) if point else float("nan") for point in points]

    add("Thrust", at_point("thrust_g"), "g", 1)
    add("Efficiency", at_point("efficiency_g_per_w"), "g/W", 2)
    add("Power", at_point("power_w"), "W", 1)
    add("Current", at_point("current_a"), "A", 2)
    add("Voltage", at_point("voltage_v"), "V", 2, percent=False)
    add("Voltage sag from idle", at_point("voltage_sag_v"), "V", 2, percent=False)

    tops = []
    for run in runs:
        rated = [point for point in load_points(run) if np.isfinite(point.efficiency_g_per_w)]
        tops.append(max(rated, key=lambda point: point.efficiency_g_per_w, default=None))
    add("Best efficiency", [top.efficiency_g_per_w if top else float("nan") for top in tops], "g/W", 2)
    rows.append(("Best efficiency at", [Cell(f"{top.pwm_us:.0f} \u00b5s" if top else "n/a") for top in tops]))
    add("Peak current", [_peak(np.abs(run.columns["current_a"])) for run in runs], "A", 2)
    add("Max MOSFET temp", [_peak(run.columns["mosfet_c"]) for run in runs], "\u00b0C", 1, percent=False)
    add("Max heatsink temp", [_peak(run.columns["heatsink_c"]) for run in runs], "\u00b0C", 1, percent=False)
    return rows


def _peak(values: np.ndarray) -> float:
    values = values[~np.isnan(values)]
    return float(values.max()) if values.size else float("nan")


def comparison_notes(runs: list[Run]) -> list[str]:
    """Differences between the runs that make the numbers hard to compare."""
    found = []
    if reference_pwm(runs) is None:
        found.append("no common PWM, each run at its highest")
    if len({run.has_load_cell for run in runs}) > 1:
        found.append("different thrust sources")
    idle = [run.idle_voltage_v for run in runs if np.isfinite(run.idle_voltage_v)]
    if idle and max(idle) - min(idle) > 0.3:
        found.append(f"idle voltage {min(idle):.2f}\u2013{max(idle):.2f} V")
    if any(run.idle_voltage_clipped for run in runs):
        found.append("idle voltage at divider limit, real sag is larger")
    if len({run.metadata.get("source") == "simulator" for run in runs}) > 1:
        found.append("mock and real runs mixed")
    if any(not run.is_completed for run in runs):
        found.append("incomplete run included")
    return found


def aligned_time_s(run: Run) -> np.ndarray:
    """Seconds since the first ramp. Logs up to v1.2 start with the arming sequence, which is negative here."""
    moving = np.flatnonzero(run.stage != Stage.NONE)
    return run.time_s - (run.time_s[moving[0]] if moving.size else 0.0)
