"""Mock controller for testing the app without an Arduino.

SimulatedFirmware follows the firmware logic (commands, replies, state machine, safety
checks) on top of a simple thruster model. SimulatedPort makes it look like a serial port,
so mock mode runs through the same worker, parser and logger as the real hardware.
"""

from __future__ import annotations

import math
import random
import re
import time
from dataclasses import replace

from protocol import (
    ACTIVE_STATES,
    ARMING_STEPS_MS,
    COMM_TIMEOUT_MS,
    INVALID_READING,
    MAX_LINE_LENGTH,
    PROFILE_FIELDS,
    PROTOCOL_VERSION,
    REFERENCE_MAX_G,
    SWEEP_HOLD_MS,
    SWEEP_PAUSE_MS,
    SWEEP_STEP_US,
    VOLTAGE_MIN_V,
    Profile,
    Stage,
    SystemState,
    TestConfig,
    ThrustMode,
)

# Conditions the operator can inject from the console drawer
INJECTIONS = {
    "": "None",
    "supply_off": "Buck output off",
    "mosfet_hot": "MOSFET overheating",
    "ntc_open": "MOSFET thermistor open",
    "overcurrent": "Overcurrent",
    "silent": "Link silent",
    "load_cell_off": "Load cell unplugged",  # Only has an effect in HX711 mode
}

TICK_MS = 20
TELEMETRY_MS = 100
HX711_PERIOD_MS = 100
HX711_TIMEOUT_MS = 500
TARE_SAMPLES = 10
CALIBRATION_SAMPLES = 25
DEFAULT_COUNTS_PER_G = 420.0  # HX711_THRUST.scaleFactor
CELL_COUNTS_PER_G = 431.5  # What the simulated load cell really has, so a calibration changes something
MIN_CALIBRATION_COUNTS = 1000
RAW_MAX = 0x7FFFFF
ARM_ZERO_US = 544
UNTARED_LOAD_G = 137.0  # Shown until the operator presses TARE

_UINT = re.compile(r"[0-9]+")
_FLOAT = re.compile(r"[0-9]+(\.[0-9]*)?([eE][+-]?[0-9]+)?")


def _uint(text: str, ceiling: int) -> int | None:
    """Same strictness as the firmware: digits only, and not above the ceiling."""
    if not _UINT.fullmatch(text) or int(text) > ceiling:
        return None
    return int(text)


def _float(text: str) -> float | None:
    return float(text) if _FLOAT.fullmatch(text) else None


class ThrusterModel:
    """Bidirectional ESC and thruster: first-order motor lag plus a two-stage thermal model.

    The constants only give plausible curves. They are not measured on our thruster, so never
    use simulated data to judge the real one.
    """

    AMBIENT_C = 24.0

    def __init__(self, rng: random.Random) -> None:
        self._rng = rng
        self.speed = 0.0  # -1..1
        self.current_a = 0.0
        self.voltage_v = 12.05
        self.mosfet_c = self.AMBIENT_C
        self.heatsink_c = self.AMBIENT_C
        self.thrust_g = 0.0
        self.placed_g = 0.0  # Reference weight on the load cell, set by the calibration dialog
        self.injection = ""

    def step(self, pwm_us: int, dt_s: float) -> None:
        """Advances the model by dt_s with the given pulse width."""
        offset = pwm_us - 1500
        # BLHeli treats pulses below 800 us as zero throttle; small offsets are deadband
        throttle = 0.0 if pwm_us < 800 or abs(offset) < 25 else max(-1.0, min(1.0, offset / 400))
        self.speed += (throttle - self.speed) * min(1.0, dt_s / 0.15)
        load = abs(self.speed)

        self.current_a = 0.12 + 11.4 * load**2.3 * (self.voltage_v / 12.0)
        if self.injection == "overcurrent":
            self.current_a += 18.0
        self.voltage_v = 12.05 - 0.055 * self.current_a  # Resistance of the Buck output and the wiring

        heat_w = 0.055 * self.current_a**2 + 0.10 * self.current_a
        if self.injection == "mosfet_hot":
            heat_w += 28.0
        self.heatsink_c += ((self.mosfet_c - self.heatsink_c) / 9.0 - (self.heatsink_c - self.AMBIENT_C) / 55.0) * dt_s
        self.mosfet_c += (heat_w / 1.9 - (self.mosfet_c - self.heatsink_c) / 3.2) * dt_s

        loss = 1.0 - 0.0016 * max(0.0, self.mosfet_c - self.AMBIENT_C)
        thrust = 1850.0 * load**1.9 * (self.voltage_v / 12.0) * loss
        self.thrust_g = math.copysign(thrust * (1.0 if self.speed >= 0 else 0.8), self.speed)

    def noise(self, sigma: float) -> float:
        return self._rng.gauss(0.0, sigma)


class SimulatedFirmware:
    """Port of the firmware logic. Method names follow TestBenchApp, ProfileEngine and SafetyMonitor.

    When the behavior of the firmware changes, change it here as well. The simulated bench has a load
    cell exactly when HX711 is selected, so both thrust methods can be tried in mock mode.
    """

    def __init__(self, seed: int | None = None, eeprom: dict[str, float] | None = None) -> None:
        self._eeprom = {} if eeprom is None else eeprom  # Kept by the caller to survive a reconnect
        self._rng = random.Random(seed)
        self.model = ThrusterModel(self._rng)
        self._out: list[str] = []
        self.boot()

    # ---------------------------------------------------------------- Lifecycle
    def boot(self) -> None:
        """State after power-up or reset: default configuration, no faults, not tared."""
        self.now = 0
        self.cfg = TestConfig()
        self.active_profile = Profile.A
        self.state = SystemState.DISARMED
        self.stage = Stage.NONE
        self.pwm = float(self.cfg.neutral_us)
        self.output_us = self.cfg.neutral_us
        self.manual_target = self.cfg.neutral_us
        self.arm_step = 0
        self.sweep_offset = 0  # Distance of the current step from neutral, as in ProfileEngine
        self.sweep_reversed = False
        self.stage_changed = False
        self.stage_start = 0
        self.last_heartbeat = 0
        self.active_faults = 0
        self.latched_faults = 0
        self.last_fault_mask = 0
        self.sampling = ""  # TARE, CAL_ZERO or CAL_WEIGHT while its samples are collected
        self.samples: list[int] = []
        self.offset_raw = 0
        self.counts_per_g = self._eeprom.get("scale_factor", DEFAULT_COUNTS_PER_G)
        self.has_calibration_zero = False
        self.reference_g = 0.0
        self.last_conversion = 0
        self.thrust: float | None = None
        self.thrust_status = "NOT_READY"
        self.filtered = {"v": self.model.voltage_v, "a": 0.0, "m": self.model.mosfet_c, "h": self.model.heatsink_c}
        self._rx = ""
        self._discarding = False
        self._send("EVT,BOOT,READY")

    def advance(self, milliseconds: int) -> None:
        """Runs the periodic tasks for this much simulated time."""
        for _ in range(milliseconds):
            self.now += 1
            if self.now % TICK_MS == 0:
                self._poll_sensors()
                self._control_tick()
            if self.now % TELEMETRY_MS == 0:
                self._send_telemetry()

    def feed(self, data: str) -> None:
        """Received characters, like SerialProtocol::poll()."""
        for char in data:
            if char == "\r":
                continue
            if char == "\n":
                if not self._discarding and self._rx:
                    self._dispatch(self._rx)
                self._rx = ""
                self._discarding = False
            elif self._discarding:
                continue
            elif len(self._rx) < MAX_LINE_LENGTH:
                self._rx += char
            else:
                self._rx = ""
                self._discarding = True
                self._send("ERR,RX,LINE_TOO_LONG")

    def take_output(self) -> str:
        lines, self._out = self._out, []
        return "".join(line + "\r\n" for line in lines)

    def _send(self, line: str) -> None:
        """Queues a line for the app. "Link silent" swallows everything."""
        if self.model.injection != "silent":
            self._out.append(line)

    # ---------------------------------------------------------------- Commands
    def _dispatch(self, line: str) -> None:
        command, *args = line.split(",")
        handlers = {
            "HB": self._on_heartbeat,
            "PING": self._on_ping,
            "STOP": self._on_stop,
            "RESET": self._on_reset,
            "ARM": self._on_arm,
            "DISARM": self._on_disarm,
            "EXIT": self._on_exit,
            "TARE": self._on_tare,
            "CAL_ZERO": self._on_calibrate_zero,
            "CAL_RESET": self._on_reset_calibration,
        }
        if command in handlers:
            handlers[command]()
        elif command == "START":
            profile = _uint(args[0], 65535) if len(args) == 1 else None
            if profile is None:
                self._send("ERR,START,INVALID_ARG")
            elif profile > Profile.C:
                self._send("ERR,START,INVALID_PROFILE")
            else:
                self._on_start(Profile(profile))
        elif command == "MANUAL":
            pulse = _uint(args[0], 65535) if len(args) == 1 else None
            if pulse is None:
                self._send("ERR,MANUAL,INVALID_ARG")
            else:
                self._on_manual(pulse)
        elif command == "CAL_WEIGHT":
            grams = _float(args[0]) if len(args) == 1 else None
            if grams is None:
                self._send("ERR,CAL_WEIGHT,INVALID_ARG")
            else:
                self._on_calibrate_weight(grams)
        elif command == "CFG":
            self._on_cfg(args)
        elif command == "SWEEP":
            self._on_sweep(args)
        else:
            self._send("ERR,CMD,UNKNOWN")

    def _on_heartbeat(self) -> None:
        self.last_heartbeat = self.now

    def _on_ping(self) -> None:
        self._on_heartbeat()
        self._send(f"ACK,PING,{PROTOCOL_VERSION}")

    def _on_cfg(self, args: list[str]) -> None:
        if len(args) != 14:
            self._send("ERR,CFG,INVALID_ARG_COUNT")
            return
        values = [_uint(arg, 65535) for arg in args[:4]]
        values += [_uint(arg, 2**32 - 1) for arg in args[4:7]]
        values += [_float(arg) for arg in args[7:10]]
        mode = _uint(args[10], 65535)
        extra = [_uint(args[11], 65535), _uint(args[12], 2**32 - 1), _uint(args[13], 65535)]
        if None in values or mode is None or None in extra:
            self._send("ERR,CFG,INVALID_ARG")
            return
        if mode > ThrustMode.DIGITAL_SCALE:
            self._send("ERR,CFG,INVALID_THRUST_MODE")
            return
        sweep = {name: getattr(self.cfg, name) for name in PROFILE_FIELDS[Profile.C]}
        cfg = replace(TestConfig(*values, ThrustMode(mode), *extra), **sweep)
        if not cfg.min_us < cfg.neutral_us < cfg.max_us or cfg.ramp_us_per_s == 0:
            self._send("ERR,CFG,INVALID_RANGE")
            return
        if cfg.errors():
            self._send("ERR,CFG,OUT_OF_LIMITS")
            return
        self._on_heartbeat()
        if self.state in ACTIVE_STATES:
            self._send("ERR,CFG,BUSY")
            return
        neutral_changed = cfg.neutral_us != self.cfg.neutral_us
        self.cfg = cfg
        if neutral_changed and self.state is not SystemState.FAULT:
            self._reset_to_disarmed()
        self._hold_neutral()
        self._send("ACK,CFG")

    def _on_sweep(self, args: list[str]) -> None:
        values = [_uint(arg, 65535) for arg in args[:5]]
        if None in values:
            self._send("ERR,SWEEP,INVALID_ARG")
            return
        if len(args) != 5:
            self._send("ERR,SWEEP,INVALID_ARG_COUNT")
            return
        start, end, step, hold, reverse = values
        if (
            reverse > 1
            or not SWEEP_STEP_US[0] <= step <= SWEEP_STEP_US[1]
            or not SWEEP_HOLD_MS[0] <= hold <= SWEEP_HOLD_MS[1]
        ):
            self._send("ERR,SWEEP,OUT_OF_LIMITS")
            return
        self._on_heartbeat()
        if self.state in ACTIVE_STATES:
            self._send("ERR,SWEEP,BUSY")
            return
        self.cfg = replace(
            self.cfg,
            sweep_start_us=start,
            sweep_end_us=end,
            sweep_step_us=step,
            sweep_hold_ms=hold,
            sweep_reverse=bool(reverse),
        )
        self._send("ACK,SWEEP")

    def _on_arm(self) -> None:
        self._on_heartbeat()
        if self.sampling:
            self._send("ERR,ARM,BUSY")
        elif self._passes_precheck("ARM"):
            if self.state is not SystemState.DISARMED:
                self._send("ERR,ARM,INVALID_STATE")
                return
            self.state = SystemState.ARMING
            self.arm_step = 0
            self.stage_start = self.now
            self._hold_neutral()
            self._send("ACK,ARM")

    def _on_disarm(self) -> None:
        self._on_heartbeat()
        if self.state is not SystemState.FAULT:
            self._reset_to_disarmed()
        self._send("ACK,DISARM")

    def _on_start(self, profile: Profile) -> None:
        self._on_heartbeat()
        if self.sampling:
            self._send("ERR,START,BUSY")
        elif self._passes_precheck("START"):
            if self.state is SystemState.DISARMED:
                self._send("ERR,START,NOT_ARMED")
                return
            if self.cfg.profile_errors(profile):
                self._send("ERR,START,INVALID_PROFILE_CFG")
                return
            if self.state not in (SystemState.IDLE, SystemState.COMPLETED):
                self._send("ERR,START,INVALID_STATE")
                return
            self.active_profile = profile
            self.state = SystemState.RUNNING
            self._hold_neutral()
            self._send("ACK,START")
            self.sweep_offset = self.cfg.sweep_start_us - self.cfg.neutral_us
            self.sweep_reversed = False
            self.stage = Stage.SWEEP_RAMP if profile is Profile.C else Stage.RAMP_UP_1
            self.stage_start = self.now
            self.stage_changed = True  # Reported in the next control tick

    def _on_manual(self, pulse: int) -> None:
        self._on_heartbeat()
        if self.latched_faults:
            self._send("ERR,MANUAL,FAULT_LATCHED")
        elif self.sampling or self.state in (SystemState.ARMING, SystemState.RUNNING):
            self._send("ERR,MANUAL,BUSY")
        elif self.state is SystemState.DISARMED:
            self._send("ERR,MANUAL,NOT_ARMED")
        elif not self.cfg.min_us <= pulse <= self.cfg.max_us:
            self._send("ERR,MANUAL,OUT_OF_RANGE")
        elif self.state is SystemState.MANUAL or self._passes_precheck("MANUAL"):
            if self.state is not SystemState.MANUAL:
                self.state = SystemState.MANUAL
                self.stage = Stage.NONE
                self._hold_neutral()
            self.manual_target = pulse
            self._send("ACK,MANUAL")

    def _on_exit(self) -> None:
        self._on_heartbeat()
        if self.state is not SystemState.MANUAL:
            self._send("ERR,EXIT,NOT_IN_MANUAL")
            return
        self.state = SystemState.IDLE
        self._hold_neutral()
        self._send("ACK,EXIT")

    def _on_tare(self) -> None:
        self._on_heartbeat()
        if self.state in ACTIVE_STATES or self.sampling:
            self._send("ERR,TARE,BUSY")
        else:
            self._start_sampling("TARE")

    def _start_sampling(self, command: str) -> None:
        """The reply follows when the last sample has arrived."""
        if self._uses_load_cell and self.thrust_status != "OK":
            self._send(f"ERR,{command},FAILED")
            return
        self.sampling = command
        self.samples = []

    def _may_calibrate(self, command: str) -> bool:
        self._on_heartbeat()
        reason = ""
        if self.state is not SystemState.DISARMED:
            reason = "NOT_DISARMED"
        elif self.sampling:
            reason = "BUSY"
        elif not self._uses_load_cell:
            reason = "NOT_HX711_MODE"
        if reason:
            self._send(f"ERR,{command},{reason}")
        return not reason

    def _on_calibrate_zero(self) -> None:
        if self._may_calibrate("CAL_ZERO"):
            self._start_sampling("CAL_ZERO")

    def _on_calibrate_weight(self, grams: float) -> None:
        if not self._may_calibrate("CAL_WEIGHT"):
            return
        if not 0 < grams <= REFERENCE_MAX_G:
            self._send("ERR,CAL_WEIGHT,INVALID_WEIGHT")
        elif not self.has_calibration_zero:
            self._send("ERR,CAL_WEIGHT,NO_ZERO")
        else:
            self.reference_g = grams
            self._start_sampling("CAL_WEIGHT")

    def _on_reset_calibration(self) -> None:
        if self._may_calibrate("CAL_RESET"):
            self._eeprom.pop("scale_factor", None)
            self.counts_per_g = DEFAULT_COUNTS_PER_G
            self._send(f"ACK,CAL_RESET,{self.counts_per_g:.4f}")

    def _on_stop(self) -> None:
        self.active_faults |= 1
        self.latched_faults |= 1
        self._enter_fault()
        self._send("ACK,STOP")
        self._report_faults(self.latched_faults)

    def _on_reset(self) -> None:
        self._on_heartbeat()
        if self.active_faults & ~1:
            self._send("ERR,RESET,ACTIVE_FAULT")
            self._send(f"EVT,FAULT,0x{self.latched_faults:04X}")
            return
        self.active_faults = self.latched_faults = self.last_fault_mask = 0
        self._reset_to_disarmed()
        self._send("ACK,RESET")

    # ---------------------------------------------------------------- Sensors and safety
    @property
    def _uses_load_cell(self) -> bool:
        return self.cfg.thrust_mode is ThrustMode.HX711

    def _poll_sensors(self) -> None:
        """Model values with noise and the same smoothing as the firmware."""
        model = self.model
        model.step(self.output_us, TICK_MS / 1000)
        bus_v = 0.0 if model.injection == "supply_off" else model.voltage_v
        for key, value, alpha in (
            ("v", bus_v + model.noise(0.02), 0.25),
            ("a", model.current_a + model.noise(0.06), 0.25),
            ("m", model.mosfet_c + model.noise(0.15), 0.2),
            ("h", model.heatsink_c + model.noise(0.12), 0.2),
        ):
            self.filtered[key] += alpha * (value - self.filtered[key])

        if not self._uses_load_cell:
            self._finish_sampling("ACK,TARE" if self.sampling == "TARE" else f"ERR,{self.sampling},FAILED")
            self.thrust = None
            self.last_conversion = self.now
            return
        if model.injection == "load_cell_off":
            if self.now - self.last_conversion > HX711_TIMEOUT_MS:
                self.thrust_status = "DISCONNECTED"
                self.thrust = None
                self.has_calibration_zero = False
                self._finish_sampling(f"ERR,{self.sampling},FAILED")
            return
        if self.now - self.last_conversion < HX711_PERIOD_MS:
            return

        self.last_conversion = self.now
        load_g = model.thrust_g + model.placed_g + UNTARED_LOAD_G + model.noise(1.2)
        raw = max(-RAW_MAX - 1, min(RAW_MAX, round(load_g * CELL_COUNTS_PER_G)))
        if self.sampling:
            self.samples.append(raw)
            if len(self.samples) < (TARE_SAMPLES if self.sampling == "TARE" else CALIBRATION_SAMPLES):
                return
            self._finish_sampling(self._evaluate_samples())
        self.thrust = (raw - self.offset_raw) / self.counts_per_g
        self.thrust_status = "OK"

    def _evaluate_samples(self) -> str:
        """Takes the result of a tare or calibration and returns the reply."""
        average = int(sum(self.samples) / len(self.samples))
        if self.sampling != "TARE" and any(abs(raw) >= RAW_MAX for raw in self.samples):
            return f"ERR,{self.sampling},OVERLOAD"
        if self.sampling == "CAL_WEIGHT":
            difference = average - self.offset_raw
            if abs(difference) < MIN_CALIBRATION_COUNTS:
                return "ERR,CAL_WEIGHT,NO_LOAD"
            self.counts_per_g = self._eeprom["scale_factor"] = difference / self.reference_g
            return f"ACK,CAL_WEIGHT,{self.counts_per_g:.4f}"
        self.offset_raw = average
        if self.sampling == "CAL_ZERO":
            self.has_calibration_zero = True
            return f"ACK,CAL_ZERO,{average}"
        return "ACK,TARE"

    def _finish_sampling(self, reply: str) -> None:
        if self.sampling:
            self.sampling = ""
            self._send(reply)

    @property
    def _voltage_ok(self) -> bool:
        return self.filtered["v"] >= VOLTAGE_MIN_V

    @property
    def _mosfet_ok(self) -> bool:
        return self.model.injection != "ntc_open"

    def _evaluate_faults(self) -> int:
        """Fault bits as in namespace Fault, returns the latched ones."""
        faults = 0
        armed_or_arming = self.state not in (SystemState.DISARMED, SystemState.FAULT)
        if armed_or_arming and self.now - self.last_heartbeat > COMM_TIMEOUT_MS:
            faults |= 1 << 2
        if not self._voltage_ok:
            faults |= 1 << 6
        if abs(self.filtered["a"]) >= self.cfg.max_current_a:
            faults |= 1 << 5
        if not self._mosfet_ok:
            faults |= 1 << 9
        elif self.filtered["m"] >= self.cfg.max_mosfet_c:
            faults |= 1 << 3
        if self.filtered["h"] >= self.cfg.max_heatsink_c:
            faults |= 1 << 4
        if self._uses_load_cell and self.thrust_status == "DISCONNECTED":
            faults |= 1 << 11
        self.active_faults = faults | (self.active_faults & 1)
        self.latched_faults |= faults
        return self.latched_faults

    def _passes_precheck(self, command: str) -> bool:
        """Sensor check before ARM, START and MANUAL."""
        block = self.latched_faults
        if not self._voltage_ok:
            block |= 1 << 7
        if not self._mosfet_ok:
            block |= 1 << 9
        if self._uses_load_cell and self.thrust_status != "OK":
            block |= 1 << 11
        if block:
            self._send(f"ERR,{command},PRECHECK_FAILED")
            self._send(f"EVT,FAULT,0x{block:04X}")
        return not block

    def _report_faults(self, mask: int) -> None:
        self.last_fault_mask = mask
        self._send(f"EVT,FAULT,0x{mask:04X}")

    # ---------------------------------------------------------------- State machine
    def _hold_neutral(self) -> None:
        self.pwm = float(self.cfg.neutral_us)
        self.output_us = self.cfg.neutral_us

    def _reset_to_disarmed(self) -> None:
        self.state = SystemState.DISARMED
        self.stage = Stage.NONE
        self.stage_changed = False
        self._hold_neutral()

    def _enter_fault(self) -> None:
        self.state = SystemState.FAULT
        self.stage = Stage.NONE
        self._hold_neutral()

    def _complete(self) -> None:
        self.state = SystemState.COMPLETED
        self.stage = Stage.NONE
        self._hold_neutral()
        self._send("EVT,COMPLETE,DONE")

    def _enter_stage(self, stage: Stage) -> None:
        self.stage = stage
        self.stage_start = self.now
        self.stage_changed = True

    def _control_tick(self) -> None:
        faults = self._evaluate_faults()
        if faults:
            if self.state is not SystemState.FAULT:
                self._enter_fault()
            if faults != self.last_fault_mask:
                self._report_faults(faults)
            return
        if self.state is SystemState.ARMING:
            self._update_arming()
        elif self.state is SystemState.RUNNING:
            self._update_running()
        elif self.state is SystemState.MANUAL:
            self._ramp_toward(self.manual_target)
        if self.stage_changed:
            self.stage_changed = False
            self._send(f"EVT,STAGE,{int(self.stage)}")

    def _update_arming(self) -> None:
        if self.now - self.stage_start < ARMING_STEPS_MS[self.arm_step]:
            return
        self.stage_start = self.now
        self.arm_step += 1
        if self.arm_step == 1:
            self.output_us = ARM_ZERO_US
        elif self.arm_step == 2:
            self._hold_neutral()
        else:
            self.state = SystemState.IDLE

    def _update_running(self) -> None:
        cfg = self.cfg
        if self.active_profile is Profile.C:
            self._update_sweep()
            return
        if self.active_profile is Profile.A:
            if self.stage is Stage.HOLD_1:
                done = self.now - self.stage_start >= cfg.endurance_ms
            else:
                target = cfg.endurance_us if self.stage is Stage.RAMP_UP_1 else cfg.neutral_us
                done = self._ramp_toward(target)
            if not done:
                return
            if self.stage is Stage.RAMP_DOWN_1:
                self._complete()
            else:
                self._enter_stage(Stage(self.stage + 1))
            return

        holds = {
            Stage.HOLD_1: cfg.hold1_ms,
            Stage.RECOVERY: cfg.recovery_ms,
            Stage.HOLD_2: cfg.hold2_ms,
        }
        if self.stage in holds:
            done = self.now - self.stage_start >= holds[self.stage]
        else:
            targets = {
                Stage.RAMP_UP_1: cfg.max_us,
                Stage.RAMP_DOWN_1: cfg.recovery_us,
                Stage.RAMP_UP_2: cfg.max_us,
                Stage.RAMP_DOWN_2: cfg.neutral_us,
            }
            done = self._ramp_toward(targets[self.stage])
        if not done:
            return
        if self.stage is Stage.RAMP_DOWN_2:
            self._complete()
        else:
            self._enter_stage(Stage(self.stage + 1))

    def _update_sweep(self) -> None:
        cfg = self.cfg
        elapsed = self.now - self.stage_start
        if self.stage is Stage.SWEEP_RAMP:
            if not self._ramp_toward(cfg.neutral_us + (-self.sweep_offset if self.sweep_reversed else self.sweep_offset)):
                return
            if self.sweep_offset:
                self._enter_stage(Stage.SWEEP_HOLD)
            elif cfg.sweep_reverse and not self.sweep_reversed:
                self._enter_stage(Stage.SWEEP_PAUSE)
            else:
                self._complete()
        elif self.stage is Stage.SWEEP_HOLD and elapsed >= cfg.sweep_hold_ms:
            self.sweep_offset += cfg.sweep_step_us
            if self.sweep_offset > cfg.sweep_end_us - cfg.neutral_us:
                self.sweep_offset = 0
            self._enter_stage(Stage.SWEEP_RAMP)
        elif self.stage is Stage.SWEEP_PAUSE and elapsed >= SWEEP_PAUSE_MS:
            self.sweep_reversed = True
            self.sweep_offset = cfg.sweep_start_us - cfg.neutral_us
            self._enter_stage(Stage.SWEEP_RAMP)

    def _ramp_toward(self, target: int) -> bool:
        """One ramp step. True when the target is reached."""
        step = self.cfg.ramp_us_per_s * TICK_MS / 1000
        if abs(target - self.pwm) <= step:
            self.pwm = float(target)
        else:
            self.pwm += math.copysign(step, target - self.pwm)
        self.output_us = int(self.pwm + 0.5)
        return self.pwm == target

    # ---------------------------------------------------------------- Telemetry
    def _send_telemetry(self) -> None:
        voltage = f"{max(0.0, self.filtered['v']):.2f}"  # Sent as measured, also below the limit
        mosfet = f"{self.filtered['m']:.1f}" if self._mosfet_ok else f"{INVALID_READING:.1f}"
        thrust = f"{self.thrust:.1f}" if self.thrust is not None else f"{INVALID_READING:.1f}"
        self._send(
            f"TEL,{self.now},{int(self.state)},{int(self.stage)},{self.output_us},"
            f"{voltage},{self.filtered['a']:.2f},{mosfet},{self.filtered['h']:.1f},"
            f"{thrust},{self.latched_faults}"
        )


class SimulatedPort:
    """The subset of serial.Serial that LinkWorker uses, running in real time."""

    def __init__(self, timeout: float = 0.02, eeprom: dict[str, float] | None = None) -> None:
        self._timeout = timeout
        self._firmware = SimulatedFirmware(eeprom=eeprom)
        self._received = bytearray()
        self._last = time.monotonic()

    def inject(self, name: str) -> None:
        """Selects one of the INJECTIONS, "" for none."""
        self._firmware.model.injection = name

    def place_weight(self, grams: float) -> None:
        """Puts a weight on the simulated load cell, 0 removes it."""
        self._firmware.model.placed_g = grams

    @property
    def scale_g(self) -> float:
        """What a digital scale on the simulated bench would show."""
        return self._firmware.model.thrust_g

    def _run(self) -> None:
        """Lets the firmware catch up with the real time that has passed."""
        elapsed_ms = int((time.monotonic() - self._last) * 1000)
        self._last += elapsed_ms / 1000
        self._firmware.advance(min(elapsed_ms, 1000))
        self._received += self._firmware.take_output().encode("ascii")

    @property
    def in_waiting(self) -> int:
        return len(self._received)

    def read(self, size: int = 1) -> bytes:
        self._run()
        if not self._received:
            time.sleep(self._timeout)
            self._run()
        data = bytes(self._received[:size])
        del self._received[:size]
        return data

    def write(self, data: bytes) -> int:
        self._run()
        self._firmware.feed(data.decode("ascii", errors="replace"))
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass
