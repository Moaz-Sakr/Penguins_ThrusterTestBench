"""Loads recorded runs, evaluates holds and sweep steps, and writes the report files. No Qt here."""

from __future__ import annotations

import csv
import json
import math
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from protocol import VOLTAGE_CEILING_V, Stage, ThrustMode

NUMERIC_COLUMNS = (
    "timestamp_ms",
    "pwm_us",
    "voltage_v",
    "current_a",
    "power_w",
    "mosfet_c",
    "heatsink_c",
    "thrust_g",
)
EDGE_WINDOW_S = 1.0  # Averaging window at the start and end of a hold
MIN_POWER_W = 5.0  # Below this the current sensor noise dominates and g/W means nothing
SETTLE_S = 1.0  # Start of a sweep step that is left out: motor and filters are still moving

# Scale readings entered after the run. They take precedence over readings in the rows.
HOLD_THRUST_KEYS = {Stage.HOLD_1: "hold1_thrust_g", Stage.HOLD_2: "hold2_thrust_g"}


def step_thrust_key(pwm_us: int) -> str:
    """The same for a step of Profile C."""
    return f"step_{pwm_us}_thrust_g"


def efficiency(grams: float | None, power_w: float | None) -> float:
    """Thrust per electrical power in g/W, NaN when it cannot be stated."""
    if grams is None or power_w is None or not power_w >= MIN_POWER_W:
        return float("nan")
    return abs(grams) / power_w


class RunFormatError(ValueError):
    """The file is not a usable run log. The message is shown to the operator."""
    pass


@dataclass
class Run:
    """One recorded run. Missing values are NaN."""

    path: Path
    metadata: dict[str, str]
    stage: np.ndarray
    columns: dict[str, np.ndarray] = field(repr=False)

    @property
    def time_s(self) -> np.ndarray:
        """Seconds since the first row, which is right after START."""
        stamps = self.columns["timestamp_ms"]
        return (stamps - stamps[0]) / 1000.0

    @property
    def duration_s(self) -> float:
        return float(self.time_s[-1])

    @property
    def has_load_cell(self) -> bool:
        return self.metadata.get("thrust_mode") == ThrustMode.HX711.name

    @property
    def is_sweep(self) -> bool:
        """Profile C. Recognized by its rows, so an aborted run without a step counts as well."""
        return bool(np.isin(self.stage, (Stage.SWEEP_RAMP, Stage.SWEEP_HOLD, Stage.SWEEP_PAUSE)).any())

    @property
    def is_completed(self) -> bool:
        return self.metadata.get("result") == "completed"

    @property
    def neutral_us(self) -> int:
        return int(self.number("neutral_us") or 1500)

    @property
    def idle_voltage_v(self) -> float:
        """Bus voltage without load: measured right before START. Logs up to v1.2 have it in their arming rows."""
        stored = self.number("idle_voltage_v")
        if stored is not None:
            return stored
        started = np.flatnonzero(self.stage != Stage.NONE)
        return _mean(self.columns["voltage_v"][: started[0]]) if started.size else float("nan")

    @property
    def idle_voltage_clipped(self) -> bool:
        """The idle voltage sits at the ceiling of the divider, so the real one and the sag are larger."""
        return abs(self.idle_voltage_v - VOLTAGE_CEILING_V) < 0.02

    def number(self, key: str) -> float | None:
        """A metadata entry as a number, None if it is missing or not one."""
        try:
            return float(self.metadata[key])
        except (KeyError, ValueError):
            return None

    def entered_thrust(self, stage: Stage) -> float | None:
        """The scale reading entered for this hold after the run, if there is one."""
        return self.number(HOLD_THRUST_KEYS[stage])

    def recorded_thrust(self, stage: Stage) -> np.ndarray:
        """Readings in the data rows of this stage."""
        values = self.columns["thrust_g"][self.stage == stage]
        return values[~np.isnan(values)]

    def stage_span(self, stage: Stage) -> tuple[float, float] | None:
        """Start and end of a stage in seconds, None if the run never reached it."""
        inside = self.time_s[self.stage == stage]
        return (float(inside[0]), float(inside[-1])) if inside.size else None

    def hold_spans(self) -> list[tuple[float, float]]:
        """Start and end of every hold or sweep step, for the shading in the charts."""
        holding = np.isin(self.stage, (Stage.HOLD_1, Stage.HOLD_2, Stage.SWEEP_HOLD))
        # The PWM separates two sweep steps whose short ramp is missing in the rows
        level = np.where(holding, self.columns["pwm_us"], 0.0)
        edges = np.flatnonzero(np.diff(level, prepend=0.0, append=0.0))
        time_s = self.time_s
        return [
            (float(time_s[first]), float(time_s[last - 1]))
            for first, last in zip(edges, edges[1:])
            if level[first]
        ]


_metadata_cache: dict[Path, tuple[tuple[int, int], dict[str, str]]] = {}


def cached_metadata(path: Path) -> dict[str, str]:
    """read_metadata() for the lists of runs. Reads a file again only after it has changed."""
    info = path.stat()
    version = (info.st_mtime_ns, info.st_size)
    known = _metadata_cache.get(path)
    if known is None or known[0] != version:
        known = _metadata_cache[path] = (version, read_metadata(path))
    return known[1]


def read_metadata(path: Path) -> dict[str, str]:
    """Reads only the "# key: value" lines, for the session list."""
    metadata = {}
    with path.open(encoding="utf-8-sig", errors="replace") as file:
        for line in file:
            if line.startswith("#"):
                key, _, value = line[1:].partition(":")
                metadata[key.strip()] = value.strip()
    return metadata


def load_run(path: Path) -> Run:
    """Reads a CSV file. Raises RunFormatError or OSError."""
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as file:
        lines = [line for line in file if line.strip() and not line.startswith("#")]
    rows = list(csv.DictReader(lines, skipinitialspace=True))
    if not rows:
        raise RunFormatError("The file has no data rows.")
    missing = [name for name in (*NUMERIC_COLUMNS, "stage") if name not in rows[0]]
    if missing:
        raise RunFormatError(f"Missing columns: {', '.join(missing)}.")

    try:
        columns = {
            name: np.array([float(row[name]) if row[name] else np.nan for row in rows])
            for name in NUMERIC_COLUMNS
        }
        stages = np.array([_parse_stage(row["stage"]) for row in rows])
    except (KeyError, TypeError, ValueError) as error:
        raise RunFormatError(f"A row could not be read: {error}") from error
    return Run(path, read_metadata(path), stages, columns)


def _parse_stage(value: str) -> Stage:
    """Accepts the stage name or its number."""
    return Stage(int(value)) if value.strip().isdigit() else Stage[value.strip()]


# ---------------------------------------------------------------- Hold comparison
@dataclass(frozen=True)
class HoldStats:
    """Figures of one full-power hold. NaN where there is nothing to calculate from."""

    pwm_us: float
    duration_s: float
    avg_voltage_v: float
    voltage_sag_v: float  # Idle voltage minus the average of the hold
    avg_power_w: float
    avg_current_a: float
    peak_current_a: float
    avg_thrust_g: float
    thrust_drop_pct: float  # Within the hold, from its start to its end
    efficiency_g_per_w: float  # Average thrust over average power
    max_mosfet_c: float
    mosfet_rise_c: float  # Maximum minus the first sample of the hold


def _mean(values: np.ndarray) -> float:
    values = values[~np.isnan(values)]
    return float(values.mean()) if values.size else float("nan")


def _max(values: np.ndarray) -> float:
    values = values[~np.isnan(values)]
    return float(values.max()) if values.size else float("nan")


def drop_pct(before: float, after: float) -> float:
    """Loss from before to after in percent. Uses magnitudes, so reverse thrust works too."""
    if np.isnan(before) or np.isnan(after) or abs(before) < 1e-6:
        return float("nan")
    return (abs(before) - abs(after)) / abs(before) * 100.0


def hold_stats(run: Run, stage: Stage) -> HoldStats | None:
    """None if the run does not contain this hold."""
    inside = run.stage == stage
    if not inside.any():
        return None
    data = {name: values[inside] for name, values in run.columns.items()}
    time_s = run.time_s[inside]
    duration = float(time_s[-1] - time_s[0])

    recorded = run.recorded_thrust(stage)
    entered = run.entered_thrust(stage)
    avg_thrust = _mean(recorded) if entered is None else entered
    avg_power = _mean(data["power_w"])

    # With a load cell: first against last second of the hold. With a scale: first against last reading.
    thrust_drop = float("nan")
    if entered is not None:
        pass  # One value for the whole hold
    elif not run.has_load_cell:
        if recorded.size >= 2:
            thrust_drop = drop_pct(float(recorded[0]), float(recorded[-1]))
    elif duration >= 2 * EDGE_WINDOW_S:
        thrust_drop = drop_pct(
            _mean(data["thrust_g"][time_s <= time_s[0] + EDGE_WINDOW_S]),
            _mean(data["thrust_g"][time_s >= time_s[-1] - EDGE_WINDOW_S]),
        )

    mosfet = data["mosfet_c"][~np.isnan(data["mosfet_c"])]
    avg_voltage = _mean(data["voltage_v"])
    return HoldStats(
        pwm_us=float(np.median(data["pwm_us"])),
        duration_s=duration,
        avg_voltage_v=avg_voltage,
        voltage_sag_v=run.idle_voltage_v - avg_voltage,
        avg_power_w=avg_power,
        avg_current_a=_mean(data["current_a"]),
        peak_current_a=_max(np.abs(data["current_a"])),
        avg_thrust_g=avg_thrust,
        thrust_drop_pct=thrust_drop,
        efficiency_g_per_w=efficiency(None if np.isnan(avg_thrust) else avg_thrust, avg_power),
        max_mosfet_c=_max(mosfet),
        mosfet_rise_c=float(mosfet.max() - mosfet[0]) if mosfet.size else float("nan"),
    )


@dataclass(frozen=True)
class ComparisonRow:
    """One table row, already formatted."""

    metric: str
    hold1: str
    hold2: str
    change: str


@dataclass(frozen=True)
class Comparison:
    """Hold 1 against Hold 2. Without a second hold (Profile A) only the Hold 1 column is filled."""

    hold1: HoldStats
    hold2: HoldStats | None

    @property
    def thrust_drop_pct(self) -> float:
        """Average thrust lost from Hold 1 to Hold 2."""
        if self.hold2 is None:
            return float("nan")
        return drop_pct(self.hold1.avg_thrust_g, self.hold2.avg_thrust_g)

    def rows(self) -> list[ComparisonRow]:
        """The rows of the comparison table, used by the Sessions page and summary.txt."""
        layout = (
            ("Avg thrust", "avg_thrust_g", "g", 1),
            ("Thrust drop during hold", "thrust_drop_pct", "%", 1),
            ("Efficiency", "efficiency_g_per_w", "g/W", 2),
            ("Avg power", "avg_power_w", "W", 1),
            ("Avg current", "avg_current_a", "A", 2),
            ("Peak current", "peak_current_a", "A", 2),
            ("Max MOSFET temp", "max_mosfet_c", "\u00b0C", 1),
            ("MOSFET rise (\u0394T) during hold", "mosfet_rise_c", "\u00b0C", 1),
            ("Avg voltage", "avg_voltage_v", "V", 2),
            ("Voltage sag from idle", "voltage_sag_v", "V", 2),
        )
        rows = []
        for metric, name, unit, decimals in layout:
            first = getattr(self.hold1, name)
            second = getattr(self.hold2, name) if self.hold2 else float("nan")
            if name == "thrust_drop_pct" and np.isnan(first) and np.isnan(second):
                continue  # Needs a load cell, or two scale readings in one hold
            if self.hold2 is None:
                rows.append(ComparisonRow(metric, format_value(first, unit, decimals), "", ""))
                continue
            rows.append(
                ComparisonRow(
                    metric,
                    format_value(first, unit, decimals),
                    format_value(second, unit, decimals),
                    format_value(second - first, unit, decimals, signed=True),
                )
            )
            if name == "avg_thrust_g":
                drop = format_value(self.thrust_drop_pct, "%", 1)
                rows.append(ComparisonRow("Thrust drop from Hold 1", "reference", drop, ""))
        return rows


def format_value(value: float, unit: str, decimals: int, signed: bool = False) -> str:
    """Value with unit, "n/a" for NaN."""
    if np.isnan(value):
        return "n/a"
    value = round(value, decimals) + 0.0  # Avoids "-0.0"
    return f"{value:{'+' if signed else ''}.{decimals}f} {unit}"


def compare_holds(run: Run) -> Comparison | None:
    """None if the run has no hold at all."""
    hold1 = hold_stats(run, Stage.HOLD_1)
    return Comparison(hold1, hold_stats(run, Stage.HOLD_2)) if hold1 else None


# ---------------------------------------------------------------- Performance sweep (Profile C)
@dataclass(frozen=True)
class SweepStep:
    """Averages of one PWM step after it has settled. NaN where there is nothing to calculate from."""

    pwm_us: int
    voltage_v: float
    voltage_sag_v: float
    current_a: float
    power_w: float
    thrust_g: float  # Reverse thrust is negative
    efficiency_g_per_w: float
    readings: int  # Scale readings behind thrust_g, 0 with a load cell
    entered: bool  # The reading was entered or corrected after the run


def sweep_steps(run: Run) -> list[SweepStep]:
    """Every step the run reached, in the order they ran."""
    pwm = run.columns["pwm_us"]
    holding = run.stage == Stage.SWEEP_HOLD
    return [_sweep_step(run, int(value), holding & (pwm == value)) for value in dict.fromkeys(pwm[holding])]


def _sweep_step(run: Run, pwm_us: int, inside: np.ndarray) -> SweepStep:
    time_s = run.time_s[inside]
    settle_s = min(SETTLE_S, (time_s[-1] - time_s[0]) / 4)
    settled = time_s >= time_s[0] + settle_s
    data = {name: values[inside] for name, values in run.columns.items()}
    voltage, power = _mean(data["voltage_v"][settled]), _mean(data["power_w"][settled])

    entered = None if run.has_load_cell else run.number(step_thrust_key(pwm_us))
    readings = 0
    if run.has_load_cell:
        thrust = _mean(data["thrust_g"][settled])
    else:
        recorded = data["thrust_g"][~np.isnan(data["thrust_g"])]
        readings = int(recorded.size)
        thrust = _mean(recorded) if entered is None else entered
        # A scale shows no direction, so the side of neutral decides the sign
        thrust = math.copysign(thrust, pwm_us - run.neutral_us)
    return SweepStep(
        pwm_us=pwm_us,
        voltage_v=voltage,
        voltage_sag_v=run.idle_voltage_v - voltage,
        current_a=_mean(data["current_a"][settled]),
        power_w=power,
        thrust_g=thrust,
        efficiency_g_per_w=efficiency(None if np.isnan(thrust) else thrust, power),
        readings=readings,
        entered=entered is not None,
    )


# ---------------------------------------------------------------- Readings entered after the run
def save_readings(path: Path, readings: dict[str, float | None]) -> None:
    """Stores or removes (None) entered readings, given by HOLD_THRUST_KEYS or step_thrust_key().

    Only the metadata lines change, the recorded rows stay as they are. The file is replaced
    in one step, so it cannot be left half-written.
    """
    lines = path.read_bytes().decode("utf-8-sig", errors="replace").splitlines()
    kept = [line for line in lines if line[1:].partition(":")[0].strip() not in readings or line[:1] != "#"]
    kept += [f"# {key}: {value:.1f}" for key, value in readings.items() if value is not None]
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(("\r\n".join(kept) + "\r\n").encode("utf-8"))
    try:
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------- Report folder
def report_folder(path: Path) -> Path:
    """The folder has the name of the CSV file without its extension."""
    return path.with_suffix("")


def write_report_files(run: Run) -> Path:
    """Creates the folder of this run with the raw data, the configuration and a summary."""
    folder = report_folder(run.path)
    folder.mkdir(exist_ok=True)
    shutil.copy2(run.path, folder / "data.csv")
    (folder / "config.json").write_text(json.dumps(run.metadata, indent=2), encoding="utf-8")
    (folder / "summary.txt").write_text(_summary(run), encoding="utf-8")
    return folder


def _summary(run: Run) -> str:
    meta = run.metadata
    lines = [
        f"Run        {run.path.stem}",
        f"Started    {meta.get('started', 'unknown')}",
        f"Profile    {meta.get('profile', 'unknown')}",
        f"Thruster   {meta.get('thruster_id') or '-'}",
        f"ESC        {meta.get('esc') or '-'}",
        f"Notes      {meta.get('notes') or '-'}",
        f"Thrust by  {'load cell' if run.has_load_cell else 'manual scale readings'}",
        f"Source     {meta.get('source', 'unknown')}",
        f"Result     {meta.get('result', 'unknown')}",
        f"Temp. stop {meta.get('temperature_shutdown', 'unknown')}",
        f"Duration   {run.duration_s:.1f} s",
        f"Peaks      {format_value(_max(run.columns['mosfet_c']), 'C', 1)} MOSFET, "
        f"{format_value(_max(run.columns['heatsink_c']), 'C', 1)} heatsink, "
        f"{format_value(_max(np.abs(run.columns['current_a'])), 'A', 2)}, "
        f"{format_value(_max(run.columns['power_w']), 'W', 1)}",
        f"Idle V     {format_value(run.idle_voltage_v, 'V', 2)} before START",
        "",
    ]
    if run.is_sweep:
        return "\n".join(lines + _sweep_summary(run)) + "\n"
    comparison = compare_holds(run)
    if comparison is None:
        lines.append("No hold to evaluate: the run ended before full power was reached.")
    else:
        heads = ("Hold 1", "Hold 2", "Change") if comparison.hold2 else ("Hold", "", "")
        lines.append(f"{'Metric':<34}{heads[0]:>12}{heads[1]:>12}{heads[2]:>12}".rstrip())
        lines += [
            f"{row.metric:<34}{row.hold1:>12}{row.hold2:>12}{row.change:>12}".rstrip()
            for row in comparison.rows()
        ]
        entered = [stage.name for stage in HOLD_THRUST_KEYS if run.entered_thrust(stage) is not None]
        if entered:
            lines += ["", f"Thrust entered after the run: {', '.join(entered)}"]
    return "\n".join(lines + _sag_note(run)) + "\n"


def _sweep_summary(run: Run) -> list[str]:
    steps = sweep_steps(run)
    if not steps:
        return ["No step to evaluate: the run ended before the first one."]
    lines = [f"{'PWM':>9}{'Voltage':>10}{'Current':>10}{'Power':>10}{'Thrust':>12}{'g/W':>8}"]
    for step in steps:
        thrust = format_value(step.thrust_g, "g", 1)
        gain = format_value(step.efficiency_g_per_w, "", 2).strip()
        lines.append(
            f"{step.pwm_us:>6} us{format_value(step.voltage_v, 'V', 2):>10}{format_value(step.current_a, 'A', 2):>10}"
            f"{format_value(step.power_w, 'W', 1):>10}{thrust:>12}{gain:>8}"
        )
    worst = max(steps, key=lambda step: -math.inf if np.isnan(step.voltage_sag_v) else step.voltage_sag_v)
    lines += ["", f"Largest voltage sag from idle: {format_value(worst.voltage_sag_v, 'V', 2)} at {worst.pwm_us} us"]
    missing = [str(step.pwm_us) for step in steps if np.isnan(step.thrust_g)]
    if missing:
        lines.append(f"Steps without a thrust reading: {', '.join(missing)}")
    entered = [str(step.pwm_us) for step in steps if step.entered]
    if entered:
        lines.append(f"Thrust entered after the run: {', '.join(entered)}")
    return lines + _sag_note(run)


def _sag_note(run: Run) -> list[str]:
    if not run.idle_voltage_clipped:
        return []
    return ["", f"The idle voltage is at the {VOLTAGE_CEILING_V:.1f} V ceiling of the divider, so the real sag is larger."]
