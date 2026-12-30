"""Every status, fault and error text of the app. No Qt here.

One format everywhere: ISSUE: concrete value \u2014 immediate action.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from protocol import ARMING_TIME_S, COMM_TIMEOUT_MS, REFERENCE_MAX_G, VOLTAGE_MIN_V, Fault, Telemetry, TestConfig

DASH = "\u2014"
DEG = "\u00b0C"
US = "\u00b5s"


def message(title: str, detail: str = "", action: str = "") -> str:
    """Builds one line. Detail and action can be left out."""
    text = f"{title}: {detail}" if detail else title
    return f"{text} {DASH} {action}" if action else text


@dataclass(frozen=True)
class Blocker:
    """Why a command is not possible now, and what the operator does about it."""

    detail: str
    action: str
    title: str = "BLOCKED"

    def __str__(self) -> str:
        return message(self.title, self.detail, self.action)

    @property
    def short(self) -> str:
        """For the list of further reasons."""
        return self.detail if self.title == "BLOCKED" else self.title.capitalize()


# ---------------------------------------------------------------- Why a command is not possible
OFFLINE = Blocker("", "Select port and click Connect, or enable Mock mode.", "NOT CONNECTED")
NO_DATA = Blocker("no telemetry for 1 s", "Check USB cable.", "NO DATA")
ARMING = Blocker(f"ESC sequence, {ARMING_TIME_S:.1f} s", "Keep clear of propeller.", "ARMING")
TEST_RUNNING = Blocker("test in progress", "Wait for end, or press E-STOP.", "RUNNING")
MANUAL_ACTIVE = Blocker("motor under manual control", "Click EXIT on Manual Control.", "MANUAL")
TARE_RUNNING = Blocker("sensor zeroing in progress", "Wait 1 s.", "TARE")
CALIBRATION_RUNNING = Blocker("load cell calibration in progress", "Wait 3 s.", "CALIBRATION")
BENCH_ARMED = Blocker("bench armed", "Click DISARM first.")
MODE_NOT_APPLIED = Blocker("HX711 mode not applied", "Click APPLY.")
NO_LOAD_CELL = Blocker("load cell disabled in firmware", "Set ENABLE_HX711_THRUST_SENSOR = true, flash firmware.")
CONFIG_PENDING = Blocker("configuration not confirmed by controller", "Wait for ACK, or click APPLY in Test Config.")
NOT_ARMED = Blocker("", "Click ARM to initialize ESC before starting.", "NOT ARMED")
NO_THRUSTER_ID = Blocker("Thruster ID missing", "Enter Thruster ID.")
NOT_IN_MANUAL = Blocker("", "Click RAMP TO TARGET first.", "NOT IN MANUAL MODE")


def profile_blocker(profile_name: str, errors: dict[str, str]) -> Blocker:
    name, rule = next(iter(errors.items()))
    return Blocker(f"Profile {profile_name} {FIELD_NAMES[name]} out of range ({rule})", "Correct in Test Config.")


# Names of the profile settings inside a sentence
FIELD_NAMES = {
    "endurance_us": "Hold PWM",
    "endurance_ms": "Hold time",
    "hold1_ms": "Hold 1 time",
    "hold2_ms": "Hold 2 time",
    "recovery_us": "Recovery PWM",
    "recovery_ms": "Recovery time",
    "sweep_start_us": "First step",
    "sweep_end_us": "Last step",
    "sweep_step_us": "Step size",
    "sweep_hold_ms": "Time per step",
}


# ---------------------------------------------------------------- Faults
def fault_blocker(fault: Fault, sample: Telemetry | None, config: TestConfig) -> Blocker:
    """Text of one fault with the live value, or that the value is back in range and RESET is enough."""

    def over_limit(name: str, value: float | None, limit: float, unit: str, action: str) -> Blocker:
        if value is not None and abs(value) >= limit:
            return Blocker(f"{name} {value:.1f} {unit} (max {limit:.1f} {unit})", f"{action}, press RESET.")
        now = "" if value is None else f", now {value:.1f} {unit}"
        return Blocker(f"{name} reached limit {limit:.1f} {unit}{now}", f"{action}, press RESET.")

    if fault.name == "VOLTAGE_RANGE":
        return _voltage_blocker(sample.voltage_v if sample else None)
    if fault.name == "OVERTEMP_MOSFET":
        return over_limit("MOSFET", sample.mosfet_c if sample else None, config.max_mosfet_c, DEG, "Let ESC cool")
    if fault.name == "OVERTEMP_HEATSINK":
        return over_limit("Heatsink", sample.heatsink_c if sample else None, config.max_heatsink_c, DEG, "Let heatsink cool")
    if fault.name == "OVERCURRENT":
        return over_limit("Current", sample.current_a if sample else None, config.max_current_a, "A", "Check propeller for blockage")
    detail, action = _FAULT_TEXT.get(fault.name, (f"unknown fault {fault.name}", "Check firmware version, press RESET."))
    return Blocker(detail, action)


def _voltage_blocker(volts: float | None) -> Blocker:
    if volts is None:
        return Blocker("Bus voltage reading invalid", "Check divider on A0, press RESET.")
    if volts < VOLTAGE_MIN_V:
        return Blocker(f"Bus voltage {volts:.2f} V (min {VOLTAGE_MIN_V:.1f} V)", "Switch on Buck supply, press RESET.")
    return Blocker(f"Bus voltage was below {VOLTAGE_MIN_V:.1f} V, now {volts:.2f} V", "Press RESET.")


_FAULT_TEXT = {
    "SW_ESTOP": ("E-STOP pressed", "Make bench safe, press RESET."),
    "HW_ESTOP": ("E-stop switch open or wire broken (D2)", "Release switch, press RESET."),
    "COMM_TIMEOUT": (f"PC link lost for {COMM_TIMEOUT_MS / 1000:.1f} s while armed", "Check USB cable, press RESET."),
    "SENSOR_VOLTAGE": ("Bus voltage reading invalid (A0)", "Check supply and divider, press RESET."),
    "SENSOR_CURRENT": ("ACS712 signal lost (A1)", "Check sensor wiring, press RESET."),
    "SENSOR_MOSFET_NTC": ("MOSFET thermistor open or shorted (A2)", "Check wiring, press RESET."),
    "SENSOR_HEATSINK_NTC": ("Heatsink thermistor open or shorted (A3)", "Check wiring, press RESET."),
    "SENSOR_THRUST": ("HX711 not responding (D4/D5)", "Check wiring or select Manual scale, press RESET."),
}


# ---------------------------------------------------------------- Replies of the controller
def rejected(command: str, reason: str) -> str:
    """Text of an ERR line."""
    detail, action = _ERROR_TEXT.get(reason, (reason, "Check Serial console."))
    return message(f"{'COMMAND' if command in ('CMD', 'RX') else command} REJECTED", detail, action)


_ERROR_TEXT = {
    "INVALID_ARG": ("value missing or not a number", "Check command syntax."),
    "INVALID_ARG_COUNT": ("wrong number of values", "Check command syntax."),
    "INVALID_PROFILE": ("unknown profile", "Use 0, 1 or 2."),
    "INVALID_THRUST_MODE": ("unknown thrust mode", "Use 0, 1 or 2."),
    "INVALID_RANGE": ("PWM order must be Minimum < Neutral < Maximum, ramp above 0", "Correct in Test Config."),
    "INVALID_PROFILE_CFG": ("profile setting out of range", "Correct in Test Config."),
    "OUT_OF_LIMITS": ("value above firmware limit", "Correct in Test Config."),
    "OUT_OF_RANGE": ("PWM outside Minimum\u2013Maximum", "Choose a value in range."),
    "NOT_ARMED": ("bench not armed", "Click ARM."),
    "FAULT_LATCHED": ("fault latched", "Press RESET."),
    "BUSY": ("arming, tare or motor active", "Wait, or click DISARM."),
    "INVALID_STATE": ("not possible in current state", "Check state in top bar."),
    "NOT_IN_MANUAL": ("manual mode not active", ""),
    "FAILED": ("sensor disconnected or not ready", "Check sensor wiring."),
    "NOT_DISARMED": ("bench not disarmed", "Click DISARM, or RESET after a fault."),
    "NOT_HX711_MODE": ("load cell mode not active", "Select Load cell + HX711, click APPLY."),
    "NO_LOAD_CELL": ("load cell disabled in firmware", "Set ENABLE_HX711_THRUST_SENSOR = true, flash firmware."),
    "NO_ZERO": ("zero point missing", "Do step 1 first."),
    "NO_LOAD": ("no weight detected, reading unchanged", "Place reference weight, repeat."),
    "OVERLOAD": ("load cell signal at end of range", "Reduce load, check bridge wiring."),
    "INVALID_WEIGHT": (f"weight must be above 0, max {REFERENCE_MAX_G:.0f} g", "Correct the weight."),
    "NOT_SAVED": ("EEPROM did not keep the value", "Repeat, replace Uno if it persists."),
    "NO_CALIBRATION": ("firmware has no calibration commands", "Flash current firmware."),
    "LINE_TOO_LONG": ("line exceeds 111 characters", "Shorten command."),
    "UNKNOWN": ("unknown command", "Check command syntax."),
}


# ---------------------------------------------------------------- Notices
NO_THERMAL_SHUTDOWN = message(
    "NO THERMAL SHUTDOWN", "thermistor not installed", "Keep runs short, check ESC temperature between runs."
)
NO_THRUST_DATA = message("NO THRUST DATA", "run completed with 0 scale readings", "Enter readings in Sessions.")
CONFIG_CONFIRMED = message("CFG", "confirmed by controller")
ARMING_STARTED = str(ARMING)
TARE_DONE = message("TARE", "done")
NOT_CONNECTED = str(OFFLINE)
ESTOP_OFFLINE = message("E-STOP NOT SENT", "controller not connected", "Use physical power cutoff.")
CONTROLLER_RESTARTED = message("CONTROLLER RESTARTED", "bench disarmed, tare lost", "Check supply and USB, then ARM again.")


def scale_factor_saved(counts_per_g: float) -> str:
    return message("CALIBRATION SAVED", f"{counts_per_g:.4f} counts/g in EEPROM")


def scale_factor_reset(counts_per_g: float) -> str:
    return message("CALIBRATION RESET", f"firmware default {counts_per_g:.4f} counts/g")


def not_sent(command: str, blockers: list[Blocker]) -> str:
    return message(f"{command} NOT SENT", ", ".join(blocker.short for blocker in blockers), blockers[0].action)


def port_not_available(error: object) -> str:
    """pyserial packs the Windows error into its own text, for example could not open port 'COM5': PermissionError(...)."""
    text = str(error)
    found = re.search(r"port '([^']+)'", text)
    port = found.group(1) if found else "Port"
    if "PermissionError" in text:
        return message("PORT NOT AVAILABLE", f"{port} in use by another program", "Close Arduino IDE and serial monitors.")
    if "FileNotFoundError" in text:
        return message("PORT NOT AVAILABLE", f"{port} not found", "Check USB cable, click Refresh.")
    return message("PORT NOT AVAILABLE", text, "Check USB cable, close serial monitors.")


def link_lost(error: object) -> str:
    text = str(error)
    unplugged = "PermissionError" in text or "ClearCommError" in text  # What Windows reports when the cable is pulled
    return message("LINK LOST", "USB device removed" if unplugged else text, "Check USB cable, reconnect.")


def no_reply(command: str) -> str:
    return message("NO REPLY", f"{command} not acknowledged", "Check USB cable, repeat command.")


def reading_logged(grams: float, step: str, logged: bool) -> str:
    return message("READING", f"{grams:.1f} g at {step}" if logged else f"{grams:.1f} g, no run active, not logged")


def reading_between_steps(grams: float) -> str:
    return message("READING NOT USED", f"{grams:.1f} g entered between two steps", "Enter it in Sessions after the test.")


def log_error(what: str, error: object) -> str:
    return message("LOG ERROR", f"{what} ({error})", "Check disk space and folder access.")
