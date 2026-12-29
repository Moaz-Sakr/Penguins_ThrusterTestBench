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

from protocol import (
    ACTIVE_STATES,
    ARMING_STEPS_MS,
    COMM_TIMEOUT_MS,
    INVALID_READING,
    MAX_LINE_LENGTH,
    PROTOCOL_VERSION,
    VOLTAGE_RANGE_V,
    Profile,
    Stage,
    SystemState,
    TestConfig,
    ThrustMode,
)

# Conditions the operator can inject from the console drawer
INJECTIONS = {
    "": "No fault",
    "battery_off": "Battery off",
    "mosfet_hot": "MOSFET overheating",
    "ntc_open": "MOSFET thermistor open",
    "overcurrent": "Overcurrent",
    "silent": "Link silent",
}

# Same as ENABLE_HX711_THRUST_SENSOR in firmware/include/TestBenchConfig.h
LOAD_CELL_ENABLED = False
if LOAD_CELL_ENABLED:
    INJECTIONS["load_cell_off"] = "Load cell unplugged"

TICK_MS = 20
TELEMETRY_MS = 100
HX711_PERIOD_MS = 100
HX711_TIMEOUT_MS = 500
TARE_SAMPLES = 10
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
        self._charge_used = 0.0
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
        self._charge_used += self.current_a * dt_s
        self.voltage_v = 12.1 - 0.055 * self.current_a - 0.0011 * self._charge_used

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

    When the behavior of the firmware changes, change it here as well.
    """

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(seed)
        self.model = ThrusterModel(self._rng)
        self._out: list[str] = []
        self.boot()

    # ---------------------------------------------------------------- Lifecycle
    def boot(self) -> None:
        """State after power-up or reset: default configuration, no faults, not tared."""
        self.now = 0
        self.cfg = TestConfig()
        self.active_profile = Profile.B
        self.state = SystemState.IDLE
        self.stage = Stage.NONE
        self.pwm = float(self.cfg.neutral_us)
        self.output_us = self.cfg.neutral_us
        self.manual_target = self.cfg.neutral_us
        self.arm_step = 0
        self.stage_start = 0
        self.last_heartbeat = 0
        self.active_faults = 0
        self.latched_faults = 0
        self.last_fault_mask = 0
        self.tare_pending = False
        self.tare_samples: list[float] = []
        self.offset_g = 0.0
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
            "EXIT": self._on_exit,
            "TARE": self._on_tare,
        }
        if command in handlers:
            handlers[command]()
        elif command == "START":
            profile = _uint(args[0], 65535) if len(args) == 1 else None
            if profile is None:
                self._send("ERR,START,INVALID_ARG")
            elif profile not in (Profile.A, Profile.B):
                self._send("ERR,START,INVALID_PROFILE")
            else:
                self._on_start(Profile(profile))
        elif command == "MANUAL":
            pulse = _uint(args[0], 65535) if len(args) == 1 else None
            if pulse is None:
                self._send("ERR,MANUAL,INVALID_ARG")
            else:
                self._on_manual(pulse)
        elif command == "CFG":
            self._on_cfg(args)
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
        cfg = TestConfig(*values, ThrustMode(mode), *extra)
        in_order = (
            cfg.min_us < cfg.neutral_us < cfg.max_us
            and cfg.neutral_us < cfg.endurance_us <= cfg.max_us
            and cfg.neutral_us <= cfg.recovery_us < cfg.max_us
        )
        if not in_order or cfg.ramp_us_per_s == 0:
            self._send("ERR,CFG,INVALID_RANGE")
            return
        if cfg.errors():
            self._send("ERR,CFG,OUT_OF_LIMITS")
            return
        self._on_heartbeat()
        if self.state in ACTIVE_STATES:
            self._send("ERR,CFG,BUSY")
            return
        self.cfg = cfg
        self._hold_neutral()
        self._send("ACK,CFG")

    def _on_start(self, profile: Profile) -> None:
        self._on_heartbeat()
        if self.tare_pending:
            self._send("ERR,START,BUSY")
        elif self._passes_precheck("START"):
            if self.state not in (SystemState.IDLE, SystemState.COMPLETED):
                self._send("ERR,START,INVALID_STATE")
                return
            self.active_profile = profile
            self.state = SystemState.ARMING
            self.stage = Stage.NONE
            self.arm_step = 0
            self.stage_start = self.now
            self._hold_neutral()
            self._send("ACK,START")

    def _on_manual(self, pulse: int) -> None:
        self._on_heartbeat()
        if self.latched_faults:
            self._send("ERR,MANUAL,FAULT_LATCHED")
        elif self.tare_pending or self.state in (SystemState.ARMING, SystemState.RUNNING):
            self._send("ERR,MANUAL,BUSY")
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
        if self.state in ACTIVE_STATES or self.tare_pending:
            self._send("ERR,TARE,BUSY")
        elif self._uses_load_cell and self.thrust_status != "OK":
            self._send("ERR,TARE,FAILED")
        else:
            self.tare_pending = True
            self.tare_samples = []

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
        self.state = SystemState.IDLE
        self.stage = Stage.NONE
        self._hold_neutral()
        self._send("ACK,RESET")

    # ---------------------------------------------------------------- Sensors and safety
    @property
    def _uses_load_cell(self) -> bool:
        return LOAD_CELL_ENABLED and self.cfg.thrust_mode is ThrustMode.HX711

    def _poll_sensors(self) -> None:
        """Model values with noise and the same smoothing as the firmware."""
        model = self.model
        model.step(self.output_us, TICK_MS / 1000)
        battery_v = 0.0 if model.injection == "battery_off" else model.voltage_v
        for key, value, alpha in (
            ("v", battery_v + model.noise(0.02), 0.25),
            ("a", model.current_a + model.noise(0.06), 0.25),
            ("m", model.mosfet_c + model.noise(0.15), 0.2),
            ("h", model.heatsink_c + model.noise(0.12), 0.2),
        ):
            self.filtered[key] += alpha * (value - self.filtered[key])

        if not LOAD_CELL_ENABLED:
            self._finish_tare("ACK,TARE")
            return
        if model.injection == "load_cell_off":
            if self.now - self.last_conversion > HX711_TIMEOUT_MS:
                self.thrust_status = "DISCONNECTED"
                self.thrust = None
                self._finish_tare("ERR,TARE,FAILED" if self._uses_load_cell else "ACK,TARE")
            return
        if self.now - self.last_conversion < HX711_PERIOD_MS:
            if self.tare_pending and not self._uses_load_cell:
                self._finish_tare("ACK,TARE")
            return

        self.last_conversion = self.now
        load_g = model.thrust_g + UNTARED_LOAD_G + model.noise(1.2)
        if self.tare_pending and self._uses_load_cell:
            self.tare_samples.append(load_g)
            if len(self.tare_samples) < TARE_SAMPLES:
                return
            self.offset_g = -sum(self.tare_samples) / TARE_SAMPLES
            self._finish_tare("ACK,TARE")
        self.thrust = load_g + self.offset_g
        self.thrust_status = "OK"

    def _finish_tare(self, reply: str) -> None:
        if self.tare_pending:
            self.tare_pending = False
            self._send(reply)

    @property
    def _voltage_ok(self) -> bool:
        return VOLTAGE_RANGE_V[0] <= self.filtered["v"] <= VOLTAGE_RANGE_V[1]

    @property
    def _mosfet_ok(self) -> bool:
        return self.model.injection != "ntc_open"

    def _evaluate_faults(self) -> int:
        """Fault bits as in namespace Fault, returns the latched ones."""
        faults = 0
        if self.state in ACTIVE_STATES and self.now - self.last_heartbeat > COMM_TIMEOUT_MS:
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
        """Sensor check before START and MANUAL."""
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

    def _enter_fault(self) -> None:
        self.state = SystemState.FAULT
        self.stage = Stage.NONE
        self._hold_neutral()

    def _enter_stage(self, stage: Stage) -> None:
        self.stage = stage
        self.stage_start = self.now
        self._send(f"EVT,STAGE,{int(stage)}")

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
            self.state = SystemState.RUNNING
            self._enter_stage(Stage.RAMP_UP_1)

    def _update_running(self) -> None:
        cfg = self.cfg
        if self.active_profile is Profile.A:
            if self.stage is Stage.HOLD_1:
                done = self.now - self.stage_start >= cfg.endurance_ms
            else:
                target = cfg.endurance_us if self.stage is Stage.RAMP_UP_1 else cfg.neutral_us
                done = self._ramp_toward(target)
            if not done:
                return
            if self.stage is Stage.RAMP_DOWN_1:
                self.state = SystemState.COMPLETED
                self.stage = Stage.NONE
                self._hold_neutral()
                self._send("EVT,COMPLETE,DONE")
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
            self.state = SystemState.COMPLETED
            self.stage = Stage.NONE
            self._hold_neutral()
            self._send("EVT,COMPLETE,DONE")
        else:
            self._enter_stage(Stage(self.stage + 1))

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
        voltage = f"{max(0.0, self.filtered['v']):.2f}"  # Sent as measured, also outside the allowed range
        mosfet = f"{self.filtered['m']:.1f}" if self._mosfet_ok else f"{INVALID_READING:.1f}"
        thrust = f"{self.thrust:.1f}" if self.thrust is not None else f"{INVALID_READING:.1f}"
        self._send(
            f"TEL,{self.now},{int(self.state)},{int(self.stage)},{self.output_us},"
            f"{voltage},{self.filtered['a']:.2f},{mosfet},{self.filtered['h']:.1f},"
            f"{thrust},{self.latched_faults}"
        )


class SimulatedPort:
    """The subset of serial.Serial that LinkWorker uses, running in real time."""

    def __init__(self, timeout: float = 0.02) -> None:
        self._timeout = timeout
        self._firmware = SimulatedFirmware()
        self._received = bytearray()
        self._last = time.monotonic()

    def inject(self, name: str) -> None:
        """Selects one of the INJECTIONS, "" for none."""
        self._firmware.model.injection = name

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
