"""Exports the PWM <-> thrust lookup table of a performance sweep as C++ and Python code. No Qt here."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from analysis import Run, report_folder, sweep_steps
from protocol import VOLTAGE_CEILING_V

MIN_POINTS = 2  # Measured steps, without the neutral point


class LutError(ValueError):
    """No table can be made from this run. The message is shown to the operator."""


def lut_blocker(run: Run | None) -> str:
    """Why the table cannot be exported, or "" if it can."""
    if run is None or not run.is_sweep:
        return "Profile C runs only"
    if not run.is_completed:
        return "Sweep not completed"
    if len(measured_points(run)) < MIN_POINTS:
        return f"Needs thrust readings for at least {MIN_POINTS} steps"
    return ""


def measured_points(run: Run) -> dict[int, float]:
    """PWM -> thrust in grams of every step with a reading, sorted by PWM."""
    points = {step.pwm_us: step.thrust_g for step in sweep_steps(run) if not np.isnan(step.thrust_g)}
    return dict(sorted(points.items()))


def lut_warnings(run: Run) -> list[str]:
    """What the user of the table has to know. Written into the files and shown in the app."""
    points = measured_points(run)
    found = []
    if run.metadata.get("source") == "simulator":
        found.append("SIMULATED DATA, do not use on ROV")
    missing = [str(step.pwm_us) for step in sweep_steps(run) if step.pwm_us not in points]
    if missing:
        found.append(f"No reading at {', '.join(missing)} us, steps left out")
    values = [grams for _, grams in sorted({**points, run.neutral_us: 0.0}.items())]
    if any(after <= before for before, after in zip(values, values[1:])):
        found.append("Thrust not rising with every step, repeat sweep")
    if not any(pwm < run.neutral_us for pwm in points):
        found.append("Forward only, no reverse data")
    if run.idle_voltage_clipped:
        found.append(f"Supply voltage at {VOLTAGE_CEILING_V:.1f} V divider limit")
    return found


def export_lut(run: Run) -> tuple[Path, Path]:
    """Writes the .h and the .py file into the report folder. Raises LutError or OSError."""
    if blocker := lut_blocker(run):
        raise LutError(blocker)
    header, module = lut_paths(run)
    header.parent.mkdir(exist_ok=True)
    header.write_text(_cpp(run), encoding="utf-8")
    module.write_text(_python(run), encoding="utf-8")
    return header, module


def refresh_lut(run: Run) -> None:
    """Rewrites exported files after a reading was changed. Removes them if no table is possible any more."""
    paths = lut_paths(run)
    if not any(path.exists() for path in paths):
        return
    if lut_blocker(run):
        for path in paths:
            path.unlink(missing_ok=True)
    else:
        export_lut(run)


def lut_paths(run: Run) -> tuple[Path, Path]:
    folder, name = report_folder(run.path), _identifier(run)
    return folder / f"{name}.h", folder / f"{name}.py"


def _identifier(run: Run) -> str:
    """Valid in both languages, for example thrust_lut_t_03."""
    thruster = re.sub(r"[^a-z0-9]+", "_", run.metadata.get("thruster_id", "").lower()).strip("_")
    return f"thrust_lut_{thruster}" if thruster else "thrust_lut"


def _description(run: Run) -> list[str]:
    meta = run.metadata
    volts = [step.voltage_v for step in sweep_steps(run) if not np.isnan(step.voltage_v)]
    supply = f"{min(volts):.2f} to {max(volts):.2f} V during the steps" if volts else "not measured"

    def printable(key: str) -> str:
        """One plain line: a backslash or a quote at its end must not change the code around it."""
        text = " ".join(meta.get(key, "").split())
        return re.sub(r"[^ -~]", "?", text).replace("\\", "/").replace('"', "'") or "-"

    return [
        "PWM <-> thrust lookup table, made by Team Penguins Thruster Bench.",
        f"Run {printable('started')}, thruster {printable('thruster_id')}, ESC {printable('esc')}",
        f"Notes: {printable('notes')}",
        f"Supply: {supply}",
        f"Thrust by {'load cell' if run.has_load_cell else 'digital scale'}, in grams, reverse is negative.",
        "Between neutral and the first step nothing was measured, the values there are interpolated.",
        *(f"WARNING: {text}." for text in lut_warnings(run)),
    ]


def _cpp(run: Run) -> str:
    name = _identifier(run)
    points = sorted({**measured_points(run), run.neutral_us: 0.0}.items())
    neutral_index = [pwm for pwm, _ in points].index(run.neutral_us)
    comment = "\n".join(f"// {line}" for line in _description(run))
    rows = "\n".join(f"    {{{pwm}, {grams:.1f}f}}," for pwm, grams in points)
    return f"""{comment}
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace {name} {{

struct Point {{
    uint16_t pwmUs;
    float thrustG;
}};

// Sorted by PWM
constexpr Point TABLE[] = {{
{rows}
}};
constexpr size_t SIZE = sizeof(TABLE) / sizeof(TABLE[0]);
constexpr size_t NEUTRAL_INDEX = {neutral_index};

// Thrust in grams at a pulse width. Linear between the points, limited to the measured range.
inline float thrustForPwm(uint16_t pwmUs) {{
    if (pwmUs <= TABLE[0].pwmUs) return TABLE[0].thrustG;
    for (size_t i = 1; i < SIZE; ++i) {{
        if (pwmUs <= TABLE[i].pwmUs) {{
            const Point& a = TABLE[i - 1];
            const Point& b = TABLE[i];
            return a.thrustG + (b.thrustG - a.thrustG) * (pwmUs - a.pwmUs) / (b.pwmUs - a.pwmUs);
        }}
    }}
    return TABLE[SIZE - 1].thrustG;
}}

// Pulse width for a thrust in grams, 0 gives neutral. Uses the point closest to neutral that reaches the
// thrust. More than the thruster can do gives the pulse width of its highest measured thrust.
inline uint16_t pwmForThrust(float thrustG) {{
    const int direction = thrustG < 0.0f ? -1 : 1;
    const float wanted = thrustG * direction;
    size_t best = NEUTRAL_INDEX;
    for (size_t i = NEUTRAL_INDEX; direction > 0 ? i + 1 < SIZE : i > 0; i += direction) {{
        const Point& a = TABLE[i];
        const Point& b = TABLE[i + direction];
        const float from = a.thrustG * direction;
        const float to = b.thrustG * direction;
        if (wanted <= from) return a.pwmUs;
        if (wanted <= to) {{
            const float offset = (wanted - from) / (to - from) * (static_cast<float>(b.pwmUs) - a.pwmUs);
            return static_cast<uint16_t>(a.pwmUs + offset + 0.5f);
        }}
        if (to > TABLE[best].thrustG * direction) best = i + direction;
    }}
    return TABLE[best].pwmUs;
}}

}}  // namespace {name}
"""


def _python(run: Run) -> str:
    points = sorted({**measured_points(run), run.neutral_us: 0.0}.items())
    description = "\n".join(_description(run))
    forward = "\n".join(f"    {pwm}: {grams:.1f}," for pwm, grams in points)
    inverse = "\n".join(f"    {grams:.1f}: {pwm}," for pwm, grams in sorted(points, key=lambda point: point[1]))
    return f'''"""{description}
"""

NEUTRAL_US = {run.neutral_us}

# Pulse width in us -> thrust in grams
PWM_TO_THRUST_G = {{
{forward}
}}

# The same points the other way round
THRUST_G_TO_PWM = {{
{inverse}
}}


def thrust_for_pwm(pwm_us):
    """Thrust in grams at a pulse width. Linear between the points, limited to the measured range."""
    points = sorted(PWM_TO_THRUST_G.items())
    if pwm_us <= points[0][0]:
        return points[0][1]
    for (pwm_a, grams_a), (pwm_b, grams_b) in zip(points, points[1:]):
        if pwm_us <= pwm_b:
            return grams_a + (grams_b - grams_a) * (pwm_us - pwm_a) / (pwm_b - pwm_a)
    return points[-1][1]


def pwm_for_thrust(thrust_g):
    """Pulse width for a thrust in grams, 0 gives neutral.

    Uses the point closest to neutral that reaches the thrust. More than the thruster can do gives
    the pulse width of its highest measured thrust.
    """
    direction = -1 if thrust_g < 0 else 1
    wanted = abs(thrust_g)
    side = sorted(
        (abs(pwm - NEUTRAL_US), grams * direction, pwm)
        for pwm, grams in PWM_TO_THRUST_G.items()
        if (pwm - NEUTRAL_US) * direction >= 0
    )
    for (_, from_g, from_us), (_, to_g, to_us) in zip(side, side[1:]):
        if wanted <= from_g:
            return from_us
        if wanted <= to_g:
            return int(from_us + (wanted - from_g) / (to_g - from_g) * (to_us - from_us) + 0.5)
    return max(side, key=lambda point: point[1])[2]
'''
