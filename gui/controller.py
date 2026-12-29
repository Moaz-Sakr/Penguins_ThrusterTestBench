"""Application state between the link and the views: commands, replies, configuration, logging."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum
from functools import partial

from PySide6.QtCore import QObject, QTimer, Signal

from analysis import efficiency
from logger import RunLogger
from protocol import (
    ACTIVE_STATES,
    ERROR_TEXT,
    FAULT_SW_ESTOP,
    FAULT_THERMISTORS,
    TEST_STATES,
    Ack,
    Error,
    Event,
    Profile,
    Stage,
    SystemState,
    Telemetry,
    TestConfig,
    ThrustMode,
    fault_names,
    parse_line,
)
from serial_worker import LinkWorker, open_serial_port
from simulator import SimulatedPort

REPLY_TIMEOUT_S = 1.5  # A command without a reply is reported after this time
TARE_TIMEOUT_S = 3.0  # The load cell needs about 1 s
STALE_AFTER_S = 1.0  # Without telemetry for this long the readings count as outdated
CONFIG_RETRY_S = 2.0  # Pause between attempts to send the configuration
SHUTDOWN_WAIT_MS = 2000  # Longest wait for the worker thread when disconnecting

THERMAL_WARNING = (
    "No temperature shutdown: a thermistor is not installed or switched off in the firmware. "
    "Overheating will not stop the test, so keep runs short and check the ESC temperature between runs."
)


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

    @property
    def efficiency(self) -> float:
        return efficiency(self.grams, self.power_w)


class BenchController(QObject):
    """Everything the app knows about the bench. The views show this state and call its methods.

    Commands are only requests: the state changes when the reply or the telemetry arrives, never
    when a button is pressed. The *_blocker() methods return why a command is not possible now,
    or "" if it is; the views use them to disable buttons and to explain why.
    """

    changed = Signal()  # Link, state, configuration or command availability changed
    telemetry_received = Signal(object)
    notice = Signal(object, str)  # Level, text
    start_blocked = Signal(str, int)  # Command, blocking fault mask
    block_cleared = Signal()
    console_line = Signal(str, str)  # ">" sent or "<" received, text
    heartbeat_sent = Signal()
    scale_recorded = Signal(object)  # ScaleReading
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
        self._thermal_warning_shown = False  # Once per connection
        self.profile = Profile.A
        self.identity = Identity()
        self.logger = RunLogger()
        self.last_reading: ScaleReading | None = None
        self.read_stages: set[Stage] = set()  # Stages of the current or last run with a reading

        self._worker: LinkWorker | None = None
        self._sim_port: SimulatedPort | None = None
        self._port_name = ""
        self._pending: dict[str, float] = {}  # Command -> reply deadline
        self._pending_config: TestConfig | None = None
        self._pending_profile = Profile.A
        self._config_retry_at = 0.0
        self._blocked_command = ""  # Its reasons are expected in the next EVT,FAULT
        self._last_telemetry_at = 0.0
        self._run_start_ms: int | None = None  # Controller clock at the first sample of the run

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(100)

    # ---------------------------------------------------------------- Link
    def connect_serial(self, port_name: str) -> None:
        self._open(partial(open_serial_port, port_name), port_name, simulated=False)

    def connect_simulator(self) -> None:
        """Mock mode: the same path as a real port, with SimulatedPort in place of the hardware."""
        self._sim_port = SimulatedPort()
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
        """Closes the link. Sends STOP first if the motor may be active."""
        worker, self._worker = self._worker, None
        if worker is None:
            return
        for signal in (worker.ready, worker.line_received, worker.line_sent, worker.closed):
            signal.disconnect()
        worker.shut_down(stop_motor=self.motor_active)
        worker.wait(SHUTDOWN_WAIT_MS)
        self._forget_link("disconnected", "")

    def inject(self, name: str) -> None:
        """Simulated fault condition, mock mode only."""
        if self.simulated and self._sim_port is not None:
            self._sim_port.inject(name)

    def _on_ready(self) -> None:
        """Handshake done. The next _tick() sends the configuration."""
        self.config_synced = False
        self._config_retry_at = 0.0
        self._last_telemetry_at = time.monotonic()
        self._set_link(Link.ONLINE, self._port_name)

    def _on_closed(self, reason: str) -> None:
        """The worker ended by itself: port not available, cable pulled or no reply."""
        self._worker = None
        was_active = self.motor_active
        self._forget_link("connection lost", reason)
        if reason:
            hint = " The controller returns to neutral on its own after 1.5 s." if was_active else ""
            self.notice.emit(Level.DANGER, reason + hint)

    def _forget_link(self, run_result: str, detail: str) -> None:
        """Back to the offline state. A run that is being logged ends here with run_result."""
        self._finish_run(run_result)
        self.telemetry = None
        self.telemetry_stale = False
        self.last_reading = None
        self.config_synced = False
        self._thermal_warning_shown = False
        self.tared = False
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
        """The profile stage, or the system state outside of it."""
        if self.telemetry is None:
            return ""
        in_stage = self.telemetry.stage is not Stage.NONE
        return (self.telemetry.stage if in_stage else self.telemetry.state).name

    @property
    def simulated_scale_g(self) -> float | None:
        return self._sim_port.scale_g if self._sim_port is not None else None

    def scale_blocker(self) -> str:
        if not self.online or self.telemetry is None:
            return "Not connected"
        return "No telemetry from the controller" if self.telemetry_stale else ""

    def _idle_blocker(self) -> str:
        """Conditions for everything that needs a stopped motor."""
        if not self.online or self.state is None:
            return "Not connected"
        if self.telemetry_stale:
            return "No telemetry from the controller"
        if self.state in TEST_STATES or "START" in self._pending:
            return "A test is running"
        if self.state is SystemState.MANUAL or "MANUAL" in self._pending:
            return "Exit manual mode first"
        if "TARE" in self._pending:
            return "Tare in progress"
        return ""

    def _motion_blocker(self) -> str:
        """Additional conditions for everything that starts the motor."""
        if self.state is SystemState.FAULT or self.fault_mask:
            return "A fault is latched, press RESET"
        if not self.config_synced:
            return "The controller has not confirmed the configuration"
        return ""

    def start_blocker(self) -> str:
        """Why START is not possible now. Empty when it is."""
        return self._idle_blocker() or self._motion_blocker()

    def manual_blocker(self) -> str:
        """In manual mode a new target is always possible, otherwise the same rules as for START."""
        if self.online and self.state is SystemState.MANUAL and not self.telemetry_stale:
            return self._motion_blocker()
        return self._idle_blocker() or self._motion_blocker()

    def tare_blocker(self) -> str:
        return self._idle_blocker()

    def config_blocker(self) -> str:
        return self._idle_blocker()

    # ---------------------------------------------------------------- Commands
    def start_test(self, profile: Profile) -> None:
        """Sends START. The log file is opened when the controller accepts it."""
        if blocker := self.start_blocker():
            self.notice.emit(Level.WARNING, f"START not sent: {blocker}.")
            return
        try:
            self.logger.directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self.notice.emit(Level.DANGER, f"START not sent: the log folder is not writable ({error}).")
            return
        self._pending_profile = profile
        self._send(f"START,{int(profile)}")

    def set_manual(self, pulse_us: int) -> None:
        """Sends MANUAL. The controller ramps to the pulse width."""
        if blocker := self.manual_blocker():
            self.notice.emit(Level.WARNING, f"MANUAL not sent: {blocker}.")
            return
        self._send(f"MANUAL,{pulse_us}")

    def exit_manual(self) -> None:
        self._send("EXIT")

    def tare(self) -> None:
        if blocker := self.tare_blocker():
            self.notice.emit(Level.WARNING, f"TARE not sent: {blocker}.")
            return
        self._send("TARE", TARE_TIMEOUT_S)

    def record_scale(self, grams: float) -> None:
        """Attaches a scale reading to the newest telemetry sample, and to the log during a run."""
        if blocker := self.scale_blocker():
            self.notice.emit(Level.WARNING, f"Reading not recorded: {blocker}.")
            return
        sample = self.telemetry
        logged = self.logger.attach_thrust(grams)
        if logged:
            self.read_stages.add(sample.stage)
        self.last_reading = ScaleReading(grams, sample.timestamp_ms, self.step_name, sample.power_w, logged)
        target = f"logged in {self.step_name}" if logged else "not logged, no run is active"
        self.notice.emit(Level.INFO, f"Scale reading {grams:.1f} g {target}.")
        self.scale_recorded.emit(self.last_reading)

    def reset_faults(self) -> None:
        """The controller refuses this while the cause of a fault is still present."""
        self._send("RESET")

    def emergency_stop(self) -> None:
        """Never blocked and never queued behind other commands."""
        self._pending.pop("START", None)
        self._pending.pop("MANUAL", None)
        if self._worker is None:
            self.notice.emit(Level.DANGER, "E-STOP not sent: no controller is connected. Use the physical power cutoff.")
            return
        self._worker.emergency_stop()

    def apply_config(self, config: TestConfig) -> None:
        """Stores a valid configuration. It is sent now, or on the next connection."""
        if config.errors():
            return
        if self.online:
            if blocker := self.config_blocker():
                self.notice.emit(Level.WARNING, f"CFG not sent: {blocker}.")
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
        if command == "START" and argument in ("0", "1"):
            self._pending_profile = Profile(int(argument))
        elif command == "CFG":
            self._pending_config = TestConfig.from_command(line)
        if line:
            self._send(line, TARE_TIMEOUT_S if command == "TARE" else REPLY_TIMEOUT_S)

    def _send_config(self, config: TestConfig) -> None:
        """The configuration counts as applied only after ACK,CFG."""
        self._pending_config = config
        self._send(config.to_command())

    def _send(self, line: str, timeout: float = REPLY_TIMEOUT_S) -> None:
        """Sends a command and remembers until when its reply has to arrive."""
        if self._worker is None or not self.online:
            self.notice.emit(Level.WARNING, "Not connected.")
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
        self.telemetry = sample
        self._last_telemetry_at = time.monotonic()
        was_stale, self.telemetry_stale = self.telemetry_stale, False

        if self.logger.active:
            if self._run_start_ms is None:
                self._run_start_ms = sample.timestamp_ms
            try:
                self.logger.write(sample)
            except OSError as error:
                self.notice.emit(Level.DANGER, f"Logging failed, this run is incomplete: {error}")
                self._finish_run("log write error")
            if sample.state not in TEST_STATES:
                self._finish_run(self._result_of(sample))

        if self.config_synced and self.thermal_unavailable and not self._thermal_warning_shown:
            self._thermal_warning_shown = True
            self.notice.emit(Level.WARNING, THERMAL_WARNING)

        self.telemetry_received.emit(sample)
        if (
            previous is None
            or was_stale
            or sample.state is not previous.state
            or sample.fault_mask != previous.fault_mask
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
        return "aborted"

    def _on_ack(self, ack: Ack) -> None:
        self._pending.pop(ack.command, None)
        if ack.command == "CFG":
            if self._pending_config is not None:
                self.config = self._pending_config
                self._pending_config = None
                self.config_synced = True
                self.notice.emit(Level.INFO, "Configuration confirmed by the controller (ACK,CFG).")
        elif ack.command == "START":
            self.block_cleared.emit()
            self._begin_run()
        elif ack.command == "TARE":
            self.tared = True
            self.notice.emit(Level.INFO, "Tare done.")
        elif ack.command in ("RESET", "MANUAL"):
            self.block_cleared.emit()
        self.changed.emit()

    def _on_error(self, error: Error) -> None:
        self._pending.pop(error.command, None)
        if error.command == "CFG":
            self._pending_config = None
        if error.reason in ("PRECHECK_FAILED", "ACTIVE_FAULT"):
            self._blocked_command = error.command  # The blocking bits follow in EVT,FAULT
        else:
            text = ERROR_TEXT.get(error.reason, error.reason)
            command = "Command" if error.command in ("CMD", "RX") else error.command
            self.notice.emit(Level.WARNING, f"{command} rejected: {text}.")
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
        self._finish_run("controller restarted")
        self.telemetry = None
        self.config_synced = False
        self.tared = False
        self._config_retry_at = 0.0
        self._pending.clear()
        text = "The controller restarted. The configuration is sent again, and the tare is lost."
        self.notice.emit(Level.DANGER if was_running else Level.WARNING, text)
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
        self._run_start_ms = None
        self.last_reading = None
        self.read_stages = set()
        try:
            path = self.logger.start(self._pending_profile, self.config, details)
        except OSError as error:
            self.notice.emit(Level.DANGER, f"This run is NOT being logged: {error}")
            return
        self.run_started.emit(path)

    def _finish_run(self, result: str) -> None:
        """Closes the log file. run_finished then triggers the report."""
        if not self.logger.active:
            return
        try:
            path = self.logger.finish(result)
        except OSError as error:
            self.notice.emit(Level.DANGER, f"The log could not be closed cleanly: {error}")
            path = self.logger.path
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
            if command == "CFG":
                self._pending_config = None
            self.notice.emit(Level.WARNING, f"No reply to {command}.")
            self.changed.emit()

        stale = now - self._last_telemetry_at > STALE_AFTER_S
        if stale and not self.telemetry_stale:
            self.telemetry_stale = True
            self.changed.emit()

        if (
            not self.config_synced
            and "CFG" not in self._pending
            and now >= self._config_retry_at
            and not self.config_blocker()
        ):
            self._config_retry_at = now + CONFIG_RETRY_S
            self._send_config(self.config)
