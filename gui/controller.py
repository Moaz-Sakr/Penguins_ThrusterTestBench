"""Application state between the link and the views: commands, replies, configuration, logging."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, replace
from enum import Enum
from functools import partial

from PySide6.QtCore import QObject, QTimer, Signal

import messages
from analysis import efficiency
from logger import RunLogger
from messages import Blocker
from protocol import (
    ACTIVE_STATES,
    ARMED_STATES,
    FAULT_SW_ESTOP,
    FAULT_THERMISTORS,
    Ack,
    Error,
    Event,
    Profile,
    Stage,
    SystemState,
    Telemetry,
    TestConfig,
    ThrustMode,
    decode_faults,
    fault_names,
    parse_line,
)
from serial_worker import LinkWorker, open_serial_port
from simulator import SimulatedPort

REPLY_TIMEOUT_S = 1.5  # A command without a reply is reported after this time
TARE_TIMEOUT_S = 3.0  # The load cell needs about 1 s
CALIBRATION_TIMEOUT_S = 5.0  # 25 samples take 2.5 s
CALIBRATION_COMMANDS = ("CAL_ZERO", "CAL_WEIGHT", "CAL_RESET")
STALE_AFTER_S = 1.0  # Without telemetry for this long the readings count as outdated
CONFIG_RETRY_S = 2.0  # Pause between attempts to send the configuration
SHUTDOWN_WAIT_MS = 2000  # Longest wait for the worker thread when disconnecting
IDLE_VOLTAGE_SAMPLES = 10  # The bus voltage without load is the average of the last second before START


class Link(Enum):
    """State of the connection to the controller."""

    OFFLINE = "Disconnected"
    CONNECTING = "Connecting"
    ONLINE = "Connected"


class Level(Enum):
    """Importance of a message to the operator. The values are the tones of the style sheet."""

    INFO = "info"
    WARNING = "warn"
    DANGER = "danger"


@dataclass
class Identity:
    """What is on the bench. Stored in the log, never sent to the controller."""

    thruster_id: str = ""
    esc: str = "EMAX BLHeli 30A (bidirectional)"
    notes: str = ""


@dataclass(frozen=True)
class ScaleReading:
    """A thrust value the operator read from the digital scale."""

    grams: float
    timestamp_ms: int  # Controller clock, like every telemetry row
    step: str  # Stage name, or the state name outside the profile stages
    power_w: float | None
    logged: bool  # False when no run was active
    between_steps: bool = False  # Profile C: taken while moving, so it belongs to no step

    @property
    def efficiency(self) -> float:
        return efficiency(self.grams, self.power_w)


class BenchController(QObject):
    """Everything the app knows about the bench. The views show this state and call its methods.

    Commands are only requests: the state changes when the reply or the telemetry arrives, never
    when a button is pressed. The *_blocker() and *_blockers() methods return why a command is not
    possible now, None or empty if it is; the views use them to disable buttons and to explain why.
    """

    changed = Signal()  # Link, state, configuration or command availability changed
    identity_changed = Signal()
    telemetry_received = Signal(object)
    notice = Signal(object, str)  # Level, text
    start_blocked = Signal(str, int)  # Command, blocking fault mask
    block_cleared = Signal()
    console_line = Signal(str, str)  # ">" sent or "<" received, text
    heartbeat_sent = Signal()
    scale_recorded = Signal(object)  # ScaleReading
    calibration_result = Signal(str, bool, str)  # Command, accepted, text for the operator
    run_started = Signal(object)  # Path
    run_finished = Signal(object, str)  # Path, result

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.link = Link.OFFLINE
        self.link_detail = ""
        self.simulated = False
        self.telemetry: Telemetry | None = None
        self.telemetry_stale = False
        self.config = TestConfig()  # Last configuration the operator applied
        self.config_synced = False  # The controller acknowledged self.config
        self.tared = False  # Since the controller booted
        self.zero_raw: int | None = None  # Calibration step 1 is done, raw counts at 0 g
        self.scale_factor: float | None = None  # Counts per gram, known after a calibration or a reset of it
        self._thermal_warning_shown = False  # Once per connection
        self.load_cell_unused = False  # The firmware sends thrust, but another method is selected
        self.profile = Profile.A
        self.identity = Identity()
        self.logger = RunLogger()
        self.last_reading: ScaleReading | None = None
        self.read_stages: set[Stage] = set()  # Stages of the current or last run with a reading
        self.read_steps: set[int] = set()  # Profile C: PWM of the steps with a reading

        self._worker: LinkWorker | None = None
        self._sim_port: SimulatedPort | None = None
        self._sim_eeprom: dict[str, float] = {}  # Mock calibration, survives a reconnect like the real EEPROM
        self._port_name = ""
        self._pending: dict[str, float] = {}  # Command -> reply deadline
        self._pending_config: TestConfig | None = None
        self._pending_profile = Profile.A
        self._config_retry_at = 0.0
        self._blocked_command = ""  # Its reasons are expected in the next EVT,FAULT
        self._last_telemetry_at = 0.0
        self._run_start_ms: int | None = None  # Controller clock at the first sample of the run
        self._idle_volts: deque[float] = deque(maxlen=IDLE_VOLTAGE_SAMPLES)  # At neutral, motor stopped

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(100)

    # ---------------------------------------------------------------- Link
    def connect_serial(self, port_name: str) -> None:
        self._open(partial(open_serial_port, port_name), port_name, simulated=False)

    def connect_simulator(self) -> None:
        """Mock mode: the same path as a real port, with SimulatedPort in place of the hardware."""
        self._sim_port = SimulatedPort(eeprom=self._sim_eeprom)
        self._open(lambda: self._sim_port, "simulator", simulated=True)

    def _open(self, open_port, name: str, simulated: bool) -> None:
        """Starts a new worker thread for this port. A previous link is closed first."""
        self.disconnect_link()
        self.simulated = simulated
        self._port_name = name
        worker = LinkWorker(open_port, self)
        worker.ready.connect(self._on_ready)
        worker.line_received.connect(self._on_line)
        worker.line_sent.connect(self._on_line_sent)
        worker.closed.connect(self._on_closed)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        self._set_link(Link.CONNECTING, name)
        worker.start()

    def disconnect_link(self) -> None:
        """Closes the link. Sends STOP first if the motor may be active, otherwise DISARM."""
        worker, self._worker = self._worker, None
        if worker is None:
            return
        for signal in (worker.ready, worker.line_received, worker.line_sent, worker.closed):
            signal.disconnect()
        worker.shut_down("STOP" if self.motor_active else "DISARM" if self.online else "")
        worker.wait(SHUTDOWN_WAIT_MS)
        self._forget_link("disconnected", "")

    def inject(self, name: str) -> None:
        """Simulated fault condition, mock mode only."""
        if self.simulated and self._sim_port is not None:
            self._sim_port.inject(name)

    def _on_ready(self) -> None:
        """Handshake done. The bench always starts disarmed; the next _tick() sends the configuration."""
        self.config_synced = False
        self._config_retry_at = 0.0
        self._last_telemetry_at = time.monotonic()
        self._set_link(Link.ONLINE, self._port_name)
        self._send("DISARM")

    def _on_closed(self, reason: str) -> None:
        """The worker ended by itself: port not available, cable pulled or no reply."""
        self._worker = None
        was_active = self.motor_active or self.armed
        self._forget_link("connection lost", reason)
        if reason:
            hint = " Controller goes to neutral and disarms after 1.5 s." if was_active else ""
            self.notice.emit(Level.DANGER, reason + hint)

    def _forget_link(self, run_result: str, detail: str) -> None:
        """Back to the offline state. A run that is being logged ends here with run_result."""
        self._abort_calibration()
        self._finish_run(run_result)
        self.telemetry = None
        self.telemetry_stale = False
        self.last_reading = None
        self.config_synced = False
        self._thermal_warning_shown = False
        self.load_cell_unused = False
        self.tared = False
        self.zero_raw = self.scale_factor = None
        self._idle_volts.clear()
        self._pending.clear()
        self._sim_port = None
        self.block_cleared.emit()
        self._set_link(Link.OFFLINE, detail)

    def _set_link(self, link: Link, detail: str) -> None:
        self.link = link
        self.link_detail = detail
        self.changed.emit()

    # ---------------------------------------------------------------- State queries
    @property
    def online(self) -> bool:
        return self.link is Link.ONLINE

    @property
    def state(self) -> SystemState | None:
        return self.telemetry.state if self.telemetry else None

    @property
    def motor_active(self) -> bool:
        """The motor turns, or is about to because of a command that was just sent."""
        return self.state in ACTIVE_STATES or "START" in self._pending or "MANUAL" in self._pending

    @property
    def armed(self) -> bool:
        """The controller accepts START and MANUAL. Only its telemetry decides this."""
        return self.online and not self.telemetry_stale and self.state in ARMED_STATES

    @property
    def fault_mask(self) -> int:
        return self.telemetry.fault_mask if self.telemetry else 0

    @property
    def run_elapsed_s(self) -> float | None:
        """Seconds since START by the clock of the controller. None when no run is logged."""
        if not self.logger.active or self._run_start_ms is None or self.telemetry is None:
            return None
        return (self.telemetry.timestamp_ms - self._run_start_ms) / 1000

    @property
    def uses_scale(self) -> bool:
        """Manual scale mode: thrust is typed in by the operator."""
        return self.config.thrust_mode is ThrustMode.DIGITAL_SCALE

    @property
    def load_cell_missing(self) -> bool:
        """HX711 mode is selected, but the firmware sends no thrust and reports no fault."""
        return (
            self.config.thrust_mode is ThrustMode.HX711
            and self.telemetry is not None
            and self.telemetry.thrust_g is None
            and not self.fault_mask
        )

    @property
    def needs_tare(self) -> bool:
        return self.online and self.config.thrust_mode is ThrustMode.HX711 and not self.tared

    @property
    def thermal_unavailable(self) -> bool:
        """A thermistor is switched off in the firmware, so its shutdown limit does nothing.

        A broken thermistor is a different case: the firmware reports it as a fault.
        """
        return (
            self.online
            and self.telemetry is not None
            and not self.telemetry_stale
            and not self.fault_mask & FAULT_THERMISTORS
            and (self.telemetry.mosfet_c is None or self.telemetry.heatsink_c is None)
        )

    @property
    def step_name(self) -> str:
        """The profile stage, the PWM of a Profile C step, or the system state outside of a run."""
        if self.telemetry is None:
            return ""
        if self.telemetry.stage is Stage.SWEEP_HOLD:
            return f"{self.telemetry.pwm_us} \u00b5s"
        in_stage = self.telemetry.stage is not Stage.NONE
        return (self.telemetry.stage if in_stage else self.telemetry.state).name

    @property
    def simulated_scale_g(self) -> float | None:
        return self._sim_port.scale_g if self._sim_port is not None else None

    # ---------------------------------------------------------------- What is possible now
    def scale_blocker(self) -> Blocker | None:
        if not self.online or self.telemetry is None:
            return messages.OFFLINE
        return messages.NO_DATA if self.telemetry_stale else None

    def _idle_blocker(self) -> Blocker | None:
        """Conditions for everything that needs a stopped motor."""
        if not self.online or self.state is None:
            return messages.OFFLINE
        if self.telemetry_stale:
            return messages.NO_DATA
        if self.state is SystemState.ARMING or "ARM" in self._pending:
            return messages.ARMING
        if self.state is SystemState.RUNNING or "START" in self._pending:
            return messages.TEST_RUNNING
        if self.state is SystemState.MANUAL or "MANUAL" in self._pending:
            return messages.MANUAL_ACTIVE
        if "TARE" in self._pending:
            return messages.TARE_RUNNING
        if any(command in self._pending for command in CALIBRATION_COMMANDS):
            return messages.CALIBRATION_RUNNING
        return None

    def fault_blockers(self, mask: int | None = None) -> list[Blocker]:
        """The latched faults, or those of the given mask, with their live values."""
        faults = decode_faults(self.fault_mask if mask is None else mask)
        return [messages.fault_blocker(fault, self.telemetry, self.config) for fault in faults]

    def _safety_blockers(self) -> list[Blocker]:
        """Conditions for everything that arms or moves the motor."""
        found = self.fault_blockers()
        if not found and self.state is SystemState.FAULT:
            found.append(Blocker("fault latched", "Press RESET."))
        if not self.config_synced:
            found.append(messages.CONFIG_PENDING)
        return found

    def arm_blockers(self) -> list[Blocker]:
        """Every reason why ARM is not possible now."""
        if blocker := self._idle_blocker():
            return [blocker]
        return self._safety_blockers()

    def _motion_blockers(self) -> list[Blocker]:
        if blocker := self._idle_blocker():
            return [blocker]
        return self._safety_blockers() + ([] if self.armed else [messages.NOT_ARMED])

    def start_blockers(self) -> list[Blocker]:
        """Every reason why START is not possible now, the most urgent one first. Empty when it is."""
        found = self._motion_blockers()
        if self.needs_thruster_id:
            found.append(messages.NO_THRUSTER_ID)
        if errors := self.config.profile_errors(self.profile):
            found.append(messages.profile_blocker(self.profile.name, errors))
        return found

    def manual_blockers(self) -> list[Blocker]:
        """In manual mode a new target is always possible, otherwise the bench must be armed and at rest."""
        if self.online and self.state is SystemState.MANUAL and not self.telemetry_stale:
            return self._safety_blockers()
        return self._motion_blockers()

    @property
    def needs_thruster_id(self) -> bool:
        """A run on the real bench must say which thruster it belongs to. Mock runs need no ID."""
        return not self.simulated and not self.identity.thruster_id

    def tare_blocker(self) -> Blocker | None:
        return self._idle_blocker()

    def config_blocker(self) -> Blocker | None:
        return self._idle_blocker()

    def calibration_blocker(self) -> Blocker | None:
        """The load cell can only be calibrated while the bench is disarmed and at rest."""
        if blocker := self._idle_blocker():
            return blocker
        if faults := self.fault_blockers():
            return faults[0]
        if self.state is not SystemState.DISARMED:
            return messages.BENCH_ARMED
        if self.config.thrust_mode is not ThrustMode.HX711 or not self.config_synced:
            return messages.MODE_NOT_APPLIED
        return messages.NO_LOAD_CELL if self.load_cell_missing else None

    # ---------------------------------------------------------------- Commands
    def select_profile(self, profile: Profile) -> None:
        """The profile START runs, and the one whose settings must be valid."""
        self.profile = profile
        self.changed.emit()

    def set_identity(self, **values: str) -> None:
        """Updates the entries that go into the next log file, for example thruster_id."""
        identity = replace(self.identity, **values)
        if identity != self.identity:
            self.identity = identity
            self.identity_changed.emit()
            self.changed.emit()

    def arm(self) -> None:
        """Sends ARM. The controller runs the ESC arming sequence once and then stays armed."""
        if blockers := self.arm_blockers():
            self.notice.emit(Level.WARNING, messages.not_sent("ARM", blockers))
            return
        self._send("ARM")

    def disarm(self) -> None:
        """Never blocked. The controller goes to neutral at once, also in the middle of a test."""
        self._send("DISARM")

    def start_test(self, profile: Profile) -> None:
        """Sends START. The log file is opened when the controller accepts it."""
        self.profile = profile
        if blockers := self.start_blockers():
            self.notice.emit(Level.WARNING, messages.not_sent("START", blockers))
            return
        try:
            self.logger.directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self.notice.emit(Level.DANGER, messages.log_error("START not sent, log folder not writable", error))
            return
        self._pending_profile = profile
        self._send(f"START,{int(profile)}")

    def set_manual(self, pulse_us: int) -> None:
        """Sends MANUAL. The controller ramps to the pulse width."""
        if blockers := self.manual_blockers():
            self.notice.emit(Level.WARNING, messages.not_sent("MANUAL", blockers))
            return
        self._send(f"MANUAL,{pulse_us}")

    def exit_manual(self) -> None:
        self._send("EXIT")

    def tare(self) -> None:
        if blocker := self.tare_blocker():
            self.notice.emit(Level.WARNING, messages.not_sent("TARE", [blocker]))
            return
        self._send("TARE", TARE_TIMEOUT_S)

    def calibrate_zero(self) -> None:
        """Step 1: averages the raw value of the empty load cell."""
        self._send_calibration("CAL_ZERO")

    def calibrate_weight(self, grams: float) -> None:
        """Step 2: computes the scale factor from a known weight and saves it in the EEPROM."""
        self._send_calibration("CAL_WEIGHT", f",{grams:.3f}")

    def reset_calibration(self) -> None:
        """Deletes the saved scale factor, the default of the firmware is used again."""
        self._send_calibration("CAL_RESET")

    def _send_calibration(self, command: str, argument: str = "") -> None:
        if blocker := self.calibration_blocker():
            self.calibration_result.emit(command, False, messages.not_sent(command, [blocker]))
            return
        self._send(command + argument, CALIBRATION_TIMEOUT_S)

    def place_simulated_weight(self, grams: float) -> None:
        """Mock mode only: puts a weight on the simulated load cell, 0 removes it."""
        if self._sim_port is not None:
            self._sim_port.place_weight(grams)

    def record_scale(self, grams: float) -> None:
        """Attaches a scale reading to the newest telemetry sample, and to the log during a run."""
        if blocker := self.scale_blocker():
            self.notice.emit(Level.WARNING, messages.not_sent("READING", [blocker]))
            return
        sample = self.telemetry
        between_steps = self.logger.active and sample.stage in (Stage.SWEEP_RAMP, Stage.SWEEP_PAUSE)
        logged = not between_steps and self.logger.attach_thrust(grams)
        if logged:
            self.read_stages.add(sample.stage)
            if sample.stage is Stage.SWEEP_HOLD:
                self.read_steps.add(sample.pwm_us)
        self.last_reading = ScaleReading(
            grams, sample.timestamp_ms, self.step_name, sample.power_w, logged, between_steps
        )
        if between_steps:
            self.notice.emit(Level.WARNING, messages.reading_between_steps(grams))
        else:
            self.notice.emit(Level.INFO, messages.reading_logged(grams, self.step_name, logged))
        self.scale_recorded.emit(self.last_reading)

    def reset_faults(self) -> None:
        """The controller refuses this while the cause of a fault is still present."""
        self._send("RESET")

    def emergency_stop(self) -> None:
        """Never blocked and never queued behind other commands."""
        for command in ("ARM", "START", "MANUAL"):
            self._pending.pop(command, None)
        if self._worker is None:
            self.notice.emit(Level.DANGER, messages.ESTOP_OFFLINE)
            return
        self._worker.emergency_stop()

    def apply_config(self, config: TestConfig) -> None:
        """Stores a configuration that is valid for the selected profile. It is sent now, or on the next connection."""
        if config.errors() or config.profile_errors(self.profile):
            return
        if self.online:
            if blocker := self.config_blocker():
                self.notice.emit(Level.WARNING, messages.not_sent("CFG", [blocker]))
                return
            self._send_config(config)
        else:
            self.config = config
            self.changed.emit()

    def send_raw(self, line: str) -> None:
        """Console input. Known commands still update the app state and the log."""
        line = line.strip()
        command, _, argument = line.partition(",")
        if command == "STOP":
            self.emergency_stop()
            return
        if command == "START" and argument in ("0", "1", "2"):
            if self.needs_thruster_id:
                self.notice.emit(Level.WARNING, messages.not_sent("START", [messages.NO_THRUSTER_ID]))
                return
            self._pending_profile = Profile(int(argument))
        elif command in ("CFG", "SWEEP"):
            self._pending_config = self.config.with_command(line)
        if line:
            slow = {"TARE": TARE_TIMEOUT_S} | dict.fromkeys(CALIBRATION_COMMANDS, CALIBRATION_TIMEOUT_S)
            self._send(line, slow.get(command, REPLY_TIMEOUT_S))

    def _send_config(self, config: TestConfig) -> None:
        """Sends CFG, then SWEEP. The configuration counts as applied after the reply to the second one."""
        self._pending_config = config
        self._send(config.to_command())

    def _send(self, line: str, timeout: float = REPLY_TIMEOUT_S) -> None:
        """Sends a command and remembers until when its reply has to arrive."""
        if self._worker is None or not self.online:
            self.notice.emit(Level.WARNING, messages.NOT_CONNECTED)
            return
        command = line.partition(",")[0]
        if command != "HB":
            self._pending[command] = time.monotonic() + timeout
        self._worker.send(line)
        self.changed.emit()

    # ---------------------------------------------------------------- Incoming lines
    def _on_line_sent(self, line: str) -> None:
        if line == "HB":
            self.heartbeat_sent.emit()
        self.console_line.emit(">", line)

    def _on_line(self, line: str) -> None:
        if self.link is Link.OFFLINE:
            return  # Was still queued when the link was closed, would show old readings as live ones
        self.console_line.emit("<", line)
        message = parse_line(line)
        if isinstance(message, Telemetry):
            self._on_telemetry(message)
        elif isinstance(message, Ack):
            self._on_ack(message)
        elif isinstance(message, Error):
            self._on_error(message)
        elif isinstance(message, Event):
            self._on_event(message)

    def _on_telemetry(self, sample: Telemetry) -> None:
        """Ten times per second: updates the state and the log, and ends a run when its state is over."""
        previous = self.telemetry
        if previous is not None and sample.timestamp_ms + 1000 < previous.timestamp_ms:
            self._on_controller_boot()  # Its BOOT event was lost
        self.load_cell_unused = sample.thrust_g is not None and self.config.thrust_mode is not ThrustMode.HX711
        if self.load_cell_unused:
            sample = replace(sample, thrust_g=None)  # Must not mix with the readings of the scale
        if sample.thrust_g is None:
            self.zero_raw = None  # An unplugged load cell also loses its zero point in the controller
        self.telemetry = sample
        self._last_telemetry_at = time.monotonic()
        if sample.state in (SystemState.RUNNING, SystemState.MANUAL) or sample.fault_mask:
            self._idle_volts.clear()
        elif sample.voltage_v is not None:
            self._idle_volts.append(sample.voltage_v)
        was_stale, self.telemetry_stale = self.telemetry_stale, False

        if self.logger.active:
            if self._run_start_ms is None:
                self._run_start_ms = sample.timestamp_ms
            try:
                self.logger.write(sample)
            except OSError as error:
                self.notice.emit(Level.DANGER, messages.log_error("run incomplete", error))
                self._finish_run("log write error")
            if sample.state is not SystemState.RUNNING:
                self._finish_run(self._result_of(sample))

        if self.config_synced and self.thermal_unavailable and not self._thermal_warning_shown:
            self._thermal_warning_shown = True
            self.notice.emit(Level.WARNING, messages.NO_THERMAL_SHUTDOWN)

        self.telemetry_received.emit(sample)
        if (
            previous is None
            or was_stale
            or sample.state is not previous.state
            or sample.fault_mask != previous.fault_mask
            or (sample.thrust_g is None) != (previous.thrust_g is None)
        ):
            self.changed.emit()

    @staticmethod
    def _result_of(sample: Telemetry) -> str:
        """Result text for the log from the last sample of a run."""
        if sample.state is SystemState.COMPLETED:
            return "completed"
        if sample.fault_mask == FAULT_SW_ESTOP:
            return "stopped by operator"
        if sample.fault_mask:
            return f"fault {fault_names(sample.fault_mask)}"
        return "disarmed by operator" if sample.state is SystemState.DISARMED else "aborted"

    def _on_ack(self, ack: Ack) -> None:
        self._pending.pop(ack.command, None)
        if ack.command == "CFG":
            if self._pending_config is not None:
                self.config_synced = False  # Until the second half is confirmed as well
                self._send(self._pending_config.to_sweep_command())
        elif ack.command == "SWEEP":
            if self._pending_config is not None:
                self.config = self._pending_config
                self._pending_config = None
                self.config_synced = True
                self.notice.emit(Level.INFO, messages.CONFIG_CONFIRMED)
        elif ack.command == "ARM":
            self.block_cleared.emit()
            self.notice.emit(Level.INFO, messages.ARMING_STARTED)
        elif ack.command == "START":
            self.block_cleared.emit()
            self._begin_run()
        elif ack.command == "TARE":
            self.tared = True
            self.notice.emit(Level.INFO, messages.TARE_DONE)
        elif ack.command in ("RESET", "MANUAL"):
            self.block_cleared.emit()
        elif ack.command in CALIBRATION_COMMANDS:
            self._on_calibration_ack(ack)
        self.changed.emit()

    def _on_calibration_ack(self, ack: Ack) -> None:
        try:
            value = float(ack.info)
        except ValueError:
            return  # Damaged line, the next reading in the dialog still tells the truth
        if ack.command == "CAL_ZERO":
            self.zero_raw = round(value)
            text = messages.message("ZERO SET", f"{self.zero_raw} raw counts at 0 g")
        else:
            self.scale_factor = value
            saved = ack.command == "CAL_WEIGHT"
            text = messages.scale_factor_saved(value) if saved else messages.scale_factor_reset(value)
        self.notice.emit(Level.INFO, text)
        self.calibration_result.emit(ack.command, True, text)

    def _abort_calibration(self) -> None:
        """The link is gone or the controller restarted, no reply will come."""
        for command in CALIBRATION_COMMANDS:
            if self._pending.pop(command, None) is not None:
                text = messages.message(f"{command} ABORTED", "connection lost or controller restarted", "Repeat from step 1.")
                self.calibration_result.emit(command, False, text)

    def _on_error(self, error: Error) -> None:
        waiting = next((command for command in CALIBRATION_COMMANDS if command in self._pending), "")
        if waiting and error.command == "CMD":
            error = Error(waiting, "NO_CALIBRATION")  # Firmware from before this feature
        if error.command in CALIBRATION_COMMANDS:
            self._pending.pop(error.command, None)
            self.calibration_result.emit(error.command, False, messages.rejected(error.command, error.reason))
            self.changed.emit()
            return
        self._pending.pop(error.command, None)
        if error.command in ("CFG", "SWEEP"):
            self._pending_config = None
        if error.reason in ("PRECHECK_FAILED", "ACTIVE_FAULT"):
            self._blocked_command = error.command  # The blocking bits follow in EVT,FAULT
        else:
            self.notice.emit(Level.WARNING, messages.rejected(error.command, error.reason))
        self.changed.emit()

    def _on_event(self, event: Event) -> None:
        if event.kind == "FAULT" and self._blocked_command:
            command, self._blocked_command = self._blocked_command, ""
            try:
                self.start_blocked.emit(command, int(event.detail, 16))
            except ValueError:
                pass
        elif event.kind == "BOOT" and self.online:
            self._on_controller_boot()

    def _on_controller_boot(self) -> None:
        """The controller restarted behind our back: it lost the configuration and the tare."""
        was_running = self.logger.active
        self._abort_calibration()
        self._finish_run("controller restarted")
        self.telemetry = None
        self.config_synced = False
        self.tared = False
        self.zero_raw = self.scale_factor = None
        self._config_retry_at = 0.0
        self._pending.clear()
        self._idle_volts.clear()
        self.notice.emit(Level.DANGER if was_running else Level.WARNING, messages.CONTROLLER_RESTARTED)
        self.changed.emit()

    # ---------------------------------------------------------------- Run log
    def _begin_run(self) -> None:
        """Opens the log file. Called when the controller has accepted START."""
        details = {
            "thruster_id": self.identity.thruster_id,
            "esc": self.identity.esc,
            "notes": self.identity.notes,
            "source": self._port_name,
            "tared": self.tared,
            "temperature_shutdown": "off, sensor missing" if self.thermal_unavailable else "on",
        }
        if self._idle_volts:
            details["idle_voltage_v"] = f"{sum(self._idle_volts) / len(self._idle_volts):.2f}"
        self.profile = self._pending_profile  # Differs only after a START from the console
        self._run_start_ms = None
        self.last_reading = None
        self.read_stages = set()
        self.read_steps = set()
        try:
            path = self.logger.start(self._pending_profile, self.config, details)
        except OSError as error:
            self.notice.emit(Level.DANGER, messages.log_error("this run is not logged", error))
            return
        self.run_started.emit(path)

    def _finish_run(self, result: str) -> None:
        """Closes the log file. run_finished then triggers the report."""
        if not self.logger.active:
            return
        try:
            path = self.logger.finish(result)
        except OSError as error:
            self.notice.emit(Level.DANGER, messages.log_error("log not closed cleanly", error))
            path = self.logger.path
        if result == "completed" and self.uses_scale and not self.read_stages:
            self.notice.emit(Level.WARNING, messages.NO_THRUST_DATA)
        self.run_finished.emit(path, result)

    # ---------------------------------------------------------------- 100 ms housekeeping
    def _tick(self) -> None:
        """Heartbeat permission, missing replies, silent link and sending the configuration again."""
        if self._worker is None:
            return
        self._worker.touch()
        if not self.online:
            return
        now = time.monotonic()

        for command in [name for name, deadline in self._pending.items() if now > deadline]:
            del self._pending[command]
            if command in ("CFG", "SWEEP"):
                self._pending_config = None
                self.config_synced = False  # Unknown what the controller uses now, so it is sent again
            self.notice.emit(Level.WARNING, messages.no_reply(command))
            if command in CALIBRATION_COMMANDS:
                self.calibration_result.emit(command, False, messages.no_reply(command))
            self.changed.emit()

        stale = now - self._last_telemetry_at > STALE_AFTER_S
        if stale and not self.telemetry_stale:
            self.telemetry_stale = True
            self.changed.emit()

        if (
            not self.config_synced
            and "CFG" not in self._pending
            and "SWEEP" not in self._pending
            and now >= self._config_retry_at
            and not self.config_blocker()
        ):
            self._config_retry_at = now + CONFIG_RETRY_S
            self._send_config(self.config)
