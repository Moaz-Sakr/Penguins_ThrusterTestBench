"""Serial protocol v1.3, see docs/SERIAL_PROTOCOL.md.

Constants, message parsing and configuration checks. No Qt and no I/O here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from enum import IntEnum

PROTOCOL_VERSION = "v1.3"
BAUD_RATE = 115200
HEARTBEAT_PERIOD_S = 0.4  # Must stay well below COMM_TIMEOUT_MS
COMM_TIMEOUT_MS = 1500  # Copy of COMM_TIMEOUT_MS: the controller goes to neutral after this long without a frame
MAX_LINE_LENGTH = 111  # The controller rejects longer lines
INVALID_READING = -999.0  # Sent in place of a reading that is not valid


class SystemState(IntEnum):
    """State numbers, the same as in firmware/include/hal/Types.h."""

    IDLE = 0  # Armed and at rest
    PRE_CHECK = 1
    ARMING = 2
    RUNNING = 3
    MANUAL = 4
    COMPLETED = 5  # Still armed
    FAULT = 6
    DISARMED = 7  # After boot, RESET and DISARM


class Stage(IntEnum):
    """Stages of a profile in the order they run. NONE outside of a running profile."""

    NONE = 0
    RAMP_UP_1 = 1
    HOLD_1 = 2
    RAMP_DOWN_1 = 3
    RECOVERY = 4
    RAMP_UP_2 = 5
    HOLD_2 = 6
    RAMP_DOWN_2 = 7
    SWEEP_RAMP = 8  # Profile C repeats 8 and 9 for every step
    SWEEP_HOLD = 9
    SWEEP_PAUSE = 10  # At neutral, before the reverse steps


class ThrustMode(IntEnum):
    """How thrust is measured. DIGITAL_SCALE is called "Manual scale" in the app."""

    NONE = 0
    HX711 = 1
    DIGITAL_SCALE = 2


class Profile(IntEnum):
    """A: one long hold. B: two full-power holds with a recovery between them. C: a hold at every PWM step."""

    A = 0
    B = 1
    C = 2

    @property
    def title(self) -> str:
        return ("Continuous Endurance", "Continuous Cyclic Load", "Performance Sweep")[self]


# Arming or moving: CFG and TARE have to wait
ACTIVE_STATES = frozenset({SystemState.ARMING, SystemState.RUNNING, SystemState.MANUAL})
# START and MANUAL are possible without a new ARM
ARMED_STATES = frozenset({SystemState.IDLE, SystemState.RUNNING, SystemState.MANUAL, SystemState.COMPLETED})

THRUST_MODE_LABELS = {
    ThrustMode.DIGITAL_SCALE: "Manual scale",
    ThrustMode.HX711: "Load cell + HX711",
    ThrustMode.NONE: "None",
}


# ---------------------------------------------------------------- Configuration
# The values down to ARMING_TIME_S are copies from firmware/include/TestBenchConfig.h.
# Change both files together, otherwise the app shows limits the controller does not use.

# HardLimits: the highest values CFG may ask for
PWM_MIN_US = 1000
PWM_MAX_US = 2000
RAMP_MAX_US_PER_S = 1000
MOSFET_MAX_C = 120.0
HEATSINK_MAX_C = 100.0
CURRENT_MAX_A = 30.0
DURATION_MAX_MS = 2**32 - 1
SWEEP_STEP_US = (10, 500)
REFERENCE_MAX_G = 50000.0  # Heaviest weight for the calibration of the load cell
SWEEP_HOLD_MS = (2000, 60000)

# Fixed in the firmware, not part of CFG
# VOLTAGE_MIN_V     = VOLTAGE_DIVIDER.minValidVolts
# VOLTAGE_CEILING_V = ADC_VREF_VOLTS * (rTopOhms + rBottomOhms) / rBottomOhms
# ARMING_STEPS_MS   = ESC.armStage1HoldMs, .armStage2HoldMs, .armSettleHoldMs
# SWEEP_PAUSE_MS    = SWEEP_PAUSE_MS
VOLTAGE_MIN_V = 9.0  # There is no upper limit
VOLTAGE_CEILING_V = 12.5  # The 15k / 10k divider cannot show more, the real voltage may be higher
SWEEP_PAUSE_MS = 3000
ARMING_STEPS_MS = (5000, 500, 1000)
ARMING_TIME_S = sum(ARMING_STEPS_MS) / 1000


# Fields that only one profile uses. They are checked only when that profile runs.
PROFILE_FIELDS = {
    Profile.A: ("endurance_us", "endurance_ms"),
    Profile.B: ("recovery_us", "hold1_ms", "recovery_ms", "hold2_ms"),
    Profile.C: ("sweep_start_us", "sweep_end_us", "sweep_step_us", "sweep_hold_ms", "sweep_reverse"),
}


@dataclass(frozen=True)
class TestConfig:
    """The 14 CFG fields and the 5 SWEEP fields in protocol order. The defaults match DEFAULT_TEST_CONFIG."""

    min_us: int = 1100
    neutral_us: int = 1500
    max_us: int = 1900
    ramp_us_per_s: int = 100
    hold1_ms: int = 15000
    recovery_ms: int = 10000
    hold2_ms: int = 15000
    max_mosfet_c: float = 80.0
    max_heatsink_c: float = 70.0
    max_current_a: float = 15.0
    thrust_mode: ThrustMode = ThrustMode.DIGITAL_SCALE
    endurance_us: int = 1850  # Profile A
    endurance_ms: int = 30000  # Profile A
    recovery_us: int = 1650  # Profile B, neutral_us stops the motor during the recovery
    sweep_start_us: int = 1600  # Profile C from here on
    sweep_end_us: int = 1900
    sweep_step_us: int = 50
    sweep_hold_ms: int = 10000
    sweep_reverse: bool = False

    def to_command(self) -> str:
        """The CFG line for the controller."""
        return (
            f"CFG,{self.min_us},{self.neutral_us},{self.max_us},{self.ramp_us_per_s},"
            f"{self.hold1_ms},{self.recovery_ms},{self.hold2_ms},"
            f"{self.max_mosfet_c:.1f},{self.max_heatsink_c:.1f},{self.max_current_a:.1f},"
            f"{int(self.thrust_mode)},{self.endurance_us},{self.endurance_ms},{self.recovery_us}"
        )

    def to_sweep_command(self) -> str:
        """The SWEEP line for the controller."""
        return (
            f"SWEEP,{self.sweep_start_us},{self.sweep_end_us},{self.sweep_step_us},"
            f"{self.sweep_hold_ms},{int(self.sweep_reverse)}"
        )

    def with_command(self, line: str) -> "TestConfig | None":
        """This configuration after a CFG or SWEEP line typed in the console. None if the line is not complete."""
        kind, *fields = line.strip().split(",")
        try:
            if kind == "CFG" and len(fields) == 14:
                return replace(
                    TestConfig(
                        *(int(value) for value in fields[:7]),
                        *(float(value) for value in fields[7:10]),
                        ThrustMode(int(fields[10])),
                        *(int(value) for value in fields[11:]),
                    ),
                    **{name: getattr(self, name) for name in PROFILE_FIELDS[Profile.C]},
                )
            if kind == "SWEEP" and len(fields) == 5:
                start, end, step, hold, reverse = (int(value) for value in fields)
                return replace(
                    self,
                    sweep_start_us=start,
                    sweep_end_us=end,
                    sweep_step_us=step,
                    sweep_hold_ms=hold,
                    sweep_reverse=bool(reverse),
                )
        except ValueError:
            pass
        return None

    def errors(self) -> dict[str, str]:
        """Checks the values every profile uses. Returns {field name: message}, empty when valid."""
        found: dict[str, str] = {}

        for name in ("min_us", "neutral_us", "max_us"):
            if not PWM_MIN_US <= getattr(self, name) <= PWM_MAX_US:
                found[name] = f"Range {PWM_MIN_US}\u2013{PWM_MAX_US} \u00b5s"
        if "min_us" not in found and self.min_us >= self.neutral_us:
            found["min_us"] = f"Max {self.neutral_us - 1} \u00b5s (below Neutral)"
        if "max_us" not in found and self.max_us <= self.neutral_us:
            found["max_us"] = f"Min {self.neutral_us + 1} \u00b5s (above Neutral)"

        if not 1 <= self.ramp_us_per_s <= RAMP_MAX_US_PER_S:
            found["ramp_us_per_s"] = f"Range 1\u2013{RAMP_MAX_US_PER_S} \u00b5s/s"

        for name, ceiling, unit in (
            ("max_mosfet_c", MOSFET_MAX_C, "\u00b0C"),
            ("max_heatsink_c", HEATSINK_MAX_C, "\u00b0C"),
            ("max_current_a", CURRENT_MAX_A, "A"),
        ):
            if not 0 < getattr(self, name) <= ceiling:
                found[name] = f"Above 0, max {ceiling:.0f} {unit}"
        return found

    def profile_errors(self, profile: Profile) -> dict[str, str]:
        """Checks the values only this profile uses. The firmware does the same at START."""
        found: dict[str, str] = {}
        if profile is Profile.A:
            if not self.neutral_us < self.endurance_us <= self.max_us:
                found["endurance_us"] = f"Range {self.neutral_us + 1}\u2013{self.max_us} \u00b5s"
        elif profile is Profile.B:
            if not self.neutral_us <= self.recovery_us < self.max_us:
                found["recovery_us"] = f"Range {self.neutral_us}\u2013{self.max_us - 1} \u00b5s"
        else:
            if not self.neutral_us < self.sweep_start_us <= self.sweep_end_us:
                found["sweep_start_us"] = f"Range {self.neutral_us + 1}\u2013{self.sweep_end_us} \u00b5s"
            if self.sweep_end_us > self.max_us:
                found["sweep_end_us"] = f"Max {self.max_us} \u00b5s"
            elif self.sweep_reverse and self.sweep_end_us - self.neutral_us > self.neutral_us - self.min_us:
                found["sweep_end_us"] = f"Max {2 * self.neutral_us - self.min_us} \u00b5s with Reverse sweep"
            low, high = SWEEP_STEP_US
            if not low <= self.sweep_step_us <= high:
                found["sweep_step_us"] = f"Range {low}\u2013{high} \u00b5s"
            low, high = SWEEP_HOLD_MS
            if not low <= self.sweep_hold_ms <= high:
                found["sweep_hold_ms"] = f"Range {low // 1000}\u2013{high // 1000} s"
        for name in PROFILE_FIELDS[profile]:
            if name.endswith("_ms") and not 0 <= getattr(self, name) <= DURATION_MAX_MS:
                found.setdefault(name, "Min 0 s")
        return found

    def sweep_steps(self) -> list[int]:
        """The PWM of every step of Profile C in the order they run."""
        if self.profile_errors(Profile.C):
            return []
        forward = list(range(self.sweep_start_us, self.sweep_end_us + 1, self.sweep_step_us))
        reverse = [2 * self.neutral_us - pwm for pwm in forward] if self.sweep_reverse else []
        return forward + reverse

    def sweep_path(self) -> list[tuple[float, int]]:
        """Corner points (seconds, PWM) of Profile C from neutral back to neutral."""
        time_s, pwm = 0.0, self.neutral_us
        points = [(time_s, pwm)]

        def go(target: int, hold_ms: int) -> None:
            nonlocal time_s, pwm
            time_s += abs(target - pwm) / self.ramp_us_per_s
            pwm = target
            points.append((time_s, pwm))
            if hold_ms:
                time_s += hold_ms / 1000
                points.append((time_s, pwm))

        for step in self.sweep_steps():
            if step < self.neutral_us < pwm:
                go(self.neutral_us, SWEEP_PAUSE_MS)
            go(step, self.sweep_hold_ms)
        go(self.neutral_us, 0)
        return points

    def as_metadata(self) -> dict[str, object]:
        """The fields as they are written into the log file."""
        values = asdict(self)
        values["thrust_mode"] = self.thrust_mode.name
        return values

    def stage_durations_s(self, profile: Profile = Profile.B) -> dict[Stage, float]:
        """Planned duration of every stage of Profile A or B."""
        if profile is Profile.A:
            ramp_s = (self.endurance_us - self.neutral_us) / self.ramp_us_per_s
            return {
                Stage.RAMP_UP_1: ramp_s,
                Stage.HOLD_1: self.endurance_ms / 1000,
                Stage.RAMP_DOWN_1: ramp_s,
            }
        ramp_up_s = (self.max_us - self.neutral_us) / self.ramp_us_per_s
        ramp_mid_s = (self.max_us - self.recovery_us) / self.ramp_us_per_s
        return {
            Stage.RAMP_UP_1: ramp_up_s,
            Stage.HOLD_1: self.hold1_ms / 1000,
            Stage.RAMP_DOWN_1: ramp_mid_s,
            Stage.RECOVERY: self.recovery_ms / 1000,
            Stage.RAMP_UP_2: ramp_mid_s,
            Stage.HOLD_2: self.hold2_ms / 1000,
            Stage.RAMP_DOWN_2: ramp_up_s,
        }

    def total_time_s(self, profile: Profile = Profile.B) -> float:
        """Planned time from START to the end. Arming is a separate step before it."""
        if profile is Profile.C:
            return self.sweep_path()[-1][0]
        return sum(self.stage_durations_s(profile).values())


# ---------------------------------------------------------------- Faults
@dataclass(frozen=True)
class Fault:
    """One bit of the fault mask. The text for the operator is in messages.py."""

    mask: int
    name: str


FAULTS = (
    Fault(1 << 0, "SW_ESTOP"),
    Fault(1 << 1, "HW_ESTOP"),
    Fault(1 << 2, "COMM_TIMEOUT"),
    Fault(1 << 3, "OVERTEMP_MOSFET"),
    Fault(1 << 4, "OVERTEMP_HEATSINK"),
    Fault(1 << 5, "OVERCURRENT"),
    Fault(1 << 6, "VOLTAGE_RANGE"),
    Fault(1 << 7, "SENSOR_VOLTAGE"),
    Fault(1 << 8, "SENSOR_CURRENT"),
    Fault(1 << 9, "SENSOR_MOSFET_NTC"),
    Fault(1 << 10, "SENSOR_HEATSINK_NTC"),
    Fault(1 << 11, "SENSOR_THRUST"),
)
FAULT_SW_ESTOP = FAULTS[0].mask
FAULT_THERMISTORS = sum(fault.mask for fault in FAULTS if fault.name.endswith("_NTC"))


def decode_faults(mask: int) -> list[Fault]:
    """Splits a fault mask into its single faults."""
    known = [fault for fault in FAULTS if mask & fault.mask]
    unknown = mask & ~sum(fault.mask for fault in FAULTS)
    if unknown:
        known.append(Fault(unknown, f"0x{unknown:04X}"))
    return known


def fault_names(mask: int) -> str:
    """Short form for the log, for example "OVERTEMP_MOSFET + COMM_TIMEOUT"."""
    return " + ".join(fault.name for fault in decode_faults(mask))


# ---------------------------------------------------------------- Controller messages
@dataclass(frozen=True)
class Telemetry:
    """One TEL line. A reading is None when it is disabled, disconnected or out of range."""

    timestamp_ms: int
    state: SystemState
    stage: Stage
    pwm_us: int
    voltage_v: float | None
    current_a: float | None
    mosfet_c: float | None
    heatsink_c: float | None
    thrust_g: float | None
    fault_mask: int

    @property
    def step_key(self) -> tuple[SystemState, Stage, int]:
        """Changes with every step. A fast ramp between two sweep steps can fall between two samples,
        so the PWM of the step is part of it."""
        return self.state, self.stage, self.pwm_us if self.stage is Stage.SWEEP_HOLD else 0

    @property
    def power_w(self) -> float | None:
        if self.voltage_v is None or self.current_a is None:
            return None
        return self.voltage_v * self.current_a


@dataclass(frozen=True)
class Ack:
    """ACK,<command>[,<info>]: the command was accepted."""

    command: str
    info: str = ""


@dataclass(frozen=True)
class Error:
    """ERR,<command>,<reason>: the command was rejected, see messages.py."""

    command: str
    reason: str


@dataclass(frozen=True)
class Event:
    """EVT,<kind>,<detail>: something happened on the controller."""

    kind: str
    detail: str


Message = Telemetry | Ack | Error | Event


def _reading(field: str) -> float | None:
    value = float(field)
    return None if value == INVALID_READING else value


def parse_line(line: str) -> Message | None:
    """Parses one controller line. Returns None for anything malformed or unknown."""
    kind, _, rest = line.strip().partition(",")
    fields = rest.split(",")
    try:
        if kind == "TEL" and len(fields) == 10:
            return Telemetry(
                int(fields[0]),
                SystemState(int(fields[1])),
                Stage(int(fields[2])),
                int(fields[3]),
                *(_reading(field) for field in fields[4:9]),
                int(fields[9]),
            )
        if kind == "ACK" and fields[0]:
            return Ack(fields[0], ",".join(fields[1:]))
        if kind == "ERR" and len(fields) == 2:
            return Error(*fields)
        if kind == "EVT" and len(fields) == 2:
            return Event(*fields)
    except ValueError:
        pass
    return None
