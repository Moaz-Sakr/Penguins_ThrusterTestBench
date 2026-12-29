"""Serial protocol v1.2, see docs/SERIAL_PROTOCOL.md.

Constants, message parsing and configuration checks. No Qt and no I/O here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import IntEnum

PROTOCOL_VERSION = "v1.2"
BAUD_RATE = 115200
HEARTBEAT_PERIOD_S = 0.4  # Must stay well below COMM_TIMEOUT_MS
COMM_TIMEOUT_MS = 1500  # Copy of COMM_TIMEOUT_MS: the controller goes to neutral after this long without a frame
MAX_LINE_LENGTH = 111  # The controller rejects longer lines
INVALID_READING = -999.0  # Sent in place of a reading that is not valid


class SystemState(IntEnum):
    """State numbers, the same as in firmware/include/hal/Types.h."""

    IDLE = 0
    PRE_CHECK = 1
    ARMING = 2
    RUNNING = 3
    MANUAL = 4
    COMPLETED = 5
    FAULT = 6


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


class ThrustMode(IntEnum):
    """How thrust is measured. DIGITAL_SCALE is called "Manual scale" in the app."""

    NONE = 0
    HX711 = 1
    DIGITAL_SCALE = 2


class Profile(IntEnum):
    """A: one long hold at a fixed PWM. B: two full-power holds with a recovery stage between them."""

    A = 0
    B = 1

    @property
    def title(self) -> str:
        return "Continuous Endurance" if self is Profile.A else "Continuous Cyclic Load"


# A profile is running / the motor may turn
TEST_STATES = frozenset({SystemState.ARMING, SystemState.RUNNING})
ACTIVE_STATES = TEST_STATES | {SystemState.MANUAL}

THRUST_MODE_LABELS = {
    ThrustMode.DIGITAL_SCALE: "Manual scale",
    ThrustMode.HX711: "Load cell + HX711 (needs the firmware flag)",
    ThrustMode.NONE: "No thrust measurement",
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

# Fixed in the firmware, not part of CFG
# VOLTAGE_RANGE_V   = VOLTAGE_DIVIDER.minValidVolts, .maxValidVolts
# ARMING_STEPS_MS   = ESC.armStage1HoldMs, .armStage2HoldMs, .armSettleHoldMs
VOLTAGE_RANGE_V = (9.0, 13.0)
ARMING_STEPS_MS = (5000, 500, 1000)
ARMING_TIME_S = sum(ARMING_STEPS_MS) / 1000


@dataclass(frozen=True)
class TestConfig:
    """The 14 CFG fields in protocol order. The defaults match DEFAULT_TEST_CONFIG."""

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

    def to_command(self) -> str:
        """The CFG line for the controller."""
        return (
            f"CFG,{self.min_us},{self.neutral_us},{self.max_us},{self.ramp_us_per_s},"
            f"{self.hold1_ms},{self.recovery_ms},{self.hold2_ms},"
            f"{self.max_mosfet_c:.1f},{self.max_heatsink_c:.1f},{self.max_current_a:.1f},"
            f"{int(self.thrust_mode)},{self.endurance_us},{self.endurance_ms},{self.recovery_us}"
        )

    @classmethod
    def from_command(cls, line: str) -> "TestConfig | None":
        """Reads a CFG line typed in the console. None if it is not a complete one."""
        fields = line.strip().split(",")
        if len(fields) != 15 or fields[0] != "CFG":
            return None
        try:
            return cls(
                *(int(value) for value in fields[1:8]),
                *(float(value) for value in fields[8:11]),
                ThrustMode(int(fields[11])),
                *(int(value) for value in fields[12:]),
            )
        except ValueError:
            return None

    def errors(self) -> dict[str, str]:
        """Checks against the firmware rules. Returns {field name: message}, empty when valid."""
        found: dict[str, str] = {}

        for name in ("min_us", "neutral_us", "max_us", "endurance_us", "recovery_us"):
            if not PWM_MIN_US <= getattr(self, name) <= PWM_MAX_US:
                found[name] = f"Allowed: {PWM_MIN_US} to {PWM_MAX_US} \u00b5s"
        if "min_us" not in found and self.min_us >= self.neutral_us:
            found["min_us"] = "Must be below neutral"
        if "max_us" not in found and self.max_us <= self.neutral_us:
            found["max_us"] = "Must be above neutral"
        if "endurance_us" not in found and not self.neutral_us < self.endurance_us <= self.max_us:
            found["endurance_us"] = "Above neutral, up to maximum"
        if "recovery_us" not in found and not self.neutral_us <= self.recovery_us < self.max_us:
            found["recovery_us"] = "Neutral or above, below maximum"

        if not 1 <= self.ramp_us_per_s <= RAMP_MAX_US_PER_S:
            found["ramp_us_per_s"] = f"Allowed: 1 to {RAMP_MAX_US_PER_S} \u00b5s/s"

        for name in ("hold1_ms", "recovery_ms", "hold2_ms", "endurance_ms"):
            if not 0 <= getattr(self, name) <= DURATION_MAX_MS:
                found[name] = f"Allowed: 0 to {DURATION_MAX_MS // 1000} s"

        for name, ceiling, unit in (
            ("max_mosfet_c", MOSFET_MAX_C, "\u00b0C"),
            ("max_heatsink_c", HEATSINK_MAX_C, "\u00b0C"),
            ("max_current_a", CURRENT_MAX_A, "A"),
        ):
            if not 0 < getattr(self, name) <= ceiling:
                found[name] = f"Firmware ceiling: {ceiling:.0f} {unit}"
        return found

    def as_metadata(self) -> dict[str, object]:
        """The fields as they are written into the log file."""
        values = asdict(self)
        values["thrust_mode"] = self.thrust_mode.name
        return values

    def stage_durations_s(self, profile: Profile = Profile.B) -> dict[Stage, float]:
        """Planned duration of every stage for the selected profile."""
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
        """Planned time from START to the end, including the arming sequence."""
        return ARMING_TIME_S + sum(self.stage_durations_s(profile).values())


# ---------------------------------------------------------------- Faults
@dataclass(frozen=True)
class Fault:
    """One bit of the fault mask with the text shown to the operator."""

    mask: int
    name: str
    text: str


FAULTS = (
    Fault(1 << 0, "SW_ESTOP", "Emergency stop pressed in the app"),
    Fault(1 << 1, "HW_ESTOP", "Physical E-stop pressed, or its wire is broken"),
    Fault(1 << 2, "COMM_TIMEOUT", "Heartbeat lost while the motor was active"),
    Fault(1 << 3, "OVERTEMP_MOSFET", "MOSFET temperature reached its limit"),
    Fault(1 << 4, "OVERTEMP_HEATSINK", "Heatsink temperature reached its limit"),
    Fault(1 << 5, "OVERCURRENT", "Current reached its limit"),
    Fault(
        1 << 6,
        "VOLTAGE_RANGE",
        f"Bus voltage outside {VOLTAGE_RANGE_V[0]:.1f} to {VOLTAGE_RANGE_V[1]:.1f} V, or battery off",
    ),
    Fault(1 << 7, "SENSOR_VOLTAGE", "Voltage reading not valid"),
    Fault(1 << 8, "SENSOR_CURRENT", "Current sensor disconnected"),
    Fault(1 << 9, "SENSOR_MOSFET_NTC", "MOSFET thermistor open or shorted"),
    Fault(1 << 10, "SENSOR_HEATSINK_NTC", "Heatsink thermistor open or shorted"),
    Fault(1 << 11, "SENSOR_THRUST", "Load cell (HX711) not responding"),
)
FAULT_SW_ESTOP = FAULTS[0].mask
FAULT_THERMISTORS = sum(fault.mask for fault in FAULTS if fault.name.endswith("_NTC"))


def decode_faults(mask: int) -> list[Fault]:
    """Splits a fault mask into its single faults."""
    known = [fault for fault in FAULTS if mask & fault.mask]
    unknown = mask & ~sum(fault.mask for fault in FAULTS)
    if unknown:
        known.append(Fault(unknown, f"0x{unknown:04X}", "Unknown fault bit"))
    return known


def fault_names(mask: int) -> str:
    """Short form for the log, for example "OVERTEMP_MOSFET + COMM_TIMEOUT"."""
    return " + ".join(fault.name for fault in decode_faults(mask))


# Reasons of an ERR line, worded to follow "<command> rejected: "
ERROR_TEXT = {
    "INVALID_ARG": "a value is missing or not a number",
    "INVALID_ARG_COUNT": "wrong number of values",
    "INVALID_PROFILE": "unknown profile",
    "INVALID_THRUST_MODE": "unknown thrust mode",
    "INVALID_RANGE": "PWM order must be min < neutral < max with both profile values in between, and the ramp above 0",
    "OUT_OF_LIMITS": "a value exceeds the firmware ceilings",
    "OUT_OF_RANGE": "pulse outside the configured minimum and maximum",
    "PRECHECK_FAILED": "the pre-test check failed",
    "FAULT_LATCHED": "a fault is latched, press RESET first",
    "BUSY": "the motor is active or a tare is in progress",
    "INVALID_STATE": "only possible from IDLE or COMPLETED",
    "NOT_IN_MANUAL": "the controller is not in manual mode",
    "FAILED": "a sensor is disconnected or not ready",
    "ACTIVE_FAULT": "the cause of the fault is still present",
    "LINE_TOO_LONG": "the command line was too long",
    "UNKNOWN": "unknown command",
}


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
    """ERR,<command>,<reason>: the command was rejected, see ERROR_TEXT."""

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
