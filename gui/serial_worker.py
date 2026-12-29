"""Runs the controller link on its own thread, so a slow port never blocks the window."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable

import serial
from PySide6.QtCore import QThread, Signal
from serial.tools import list_ports

import messages
from protocol import BAUD_RATE, HEARTBEAT_PERIOD_S, PROTOCOL_VERSION, Ack, Event, parse_line

READ_TIMEOUT_S = 0.02  # Also the longest time a STOP waits for the loop
WRITE_TIMEOUT_S = 0.5
FIRST_PING_S = 2.0  # Opening the port resets an Uno; the bootloader needs this long
PING_RETRY_S = 0.5
HANDSHAKE_TIMEOUT_S = 6.0  # Give up when nothing has answered PING by then
STOP_RETRY_S = 0.2  # STOP is repeated at this rate until ACK,STOP arrives
UI_TIMEOUT_S = 1.0  # No heartbeat when the window has not responded for this long
MAX_BUFFER = 4096  # Limit for received data without a line end


class LinkError(Exception):
    """The link cannot be used. The message is shown to the operator."""
    pass


def available_ports() -> list[tuple[str, str]]:
    """Returns (device, description) for every serial port, in natural order."""
    ports = sorted(list_ports.comports(), key=lambda port: (len(port.device), port.device))
    return [(port.device, port.description) for port in ports]


def open_serial_port(name: str) -> serial.SerialBase:
    """Accepts "COM3" and also pyserial URLs such as "socket://host:port"."""
    return serial.serial_for_url(
        name,
        baudrate=BAUD_RATE,
        timeout=READ_TIMEOUT_S,
        write_timeout=WRITE_TIMEOUT_S,
    )


class LinkWorker(QThread):
    """Owns the port: handshake, heartbeat, line splitting and sending.

    STOP does not wait in the normal queue. It drops every queued command, so nothing can
    restart the motor behind it, and is repeated until the controller acknowledges it.

    The heartbeat stops when the window thread has not called touch() for UI_TIMEOUT_S.
    A frozen app then trips the controller's own timeout instead of keeping the motor on.
    """

    ready = Signal()
    line_received = Signal(str)
    line_sent = Signal(str)
    closed = Signal(str)  # Reason, empty after a requested disconnect

    def __init__(self, open_port: Callable[[], object], parent=None) -> None:
        super().__init__(parent)
        self._open_port = open_port
        self._lock = threading.Lock()
        self._queue: deque[str] = deque()
        self._stop_wanted = False
        self._next_stop = 0.0
        self._quit = threading.Event()
        self._last_command = ""
        self._ui_alive = time.monotonic()
        self._is_ready = False

    # ---------------------------------------------------------------- Called by the window thread
    def send(self, line: str) -> None:
        """Queues a command. Ignored while a STOP is waiting to be acknowledged."""
        with self._lock:
            if not self._stop_wanted:
                self._queue.append(line)

    def emergency_stop(self) -> None:
        """Sends STOP ahead of everything else and drops the queue."""
        with self._lock:
            self._queue.clear()
            self._stop_wanted = True
            self._next_stop = 0.0  # Send at once, whatever the retry timer says

    def touch(self) -> None:
        """Tells the worker that the window is still responding."""
        self._ui_alive = time.monotonic()

    def shut_down(self, last_command: str) -> None:
        """Ends the thread. last_command, STOP or DISARM, is sent before the port is closed."""
        self._last_command = last_command
        self._quit.set()

    # ---------------------------------------------------------------- Worker thread
    def run(self) -> None:
        """Thread body. Always ends with the closed signal, whatever went wrong."""
        reason = ""
        port = None
        try:
            port = self._connect()
            self._communicate(port)
        except LinkError as error:
            reason = str(error)
        except (serial.SerialException, OSError, ValueError) as error:
            reason = messages.link_lost(error)
        finally:
            if port is not None:
                try:
                    if self._last_command:
                        port.write(f"\n{self._last_command}\n".encode("ascii"))
                        port.flush()
                    port.close()
                except (serial.SerialException, OSError):
                    pass
            self.closed.emit(reason)

    def _connect(self):
        try:
            return self._open_port()
        except (serial.SerialException, OSError, ValueError) as error:
            raise LinkError(messages.port_not_available(error)) from error

    def _communicate(self, port) -> None:
        """Loop until quit: read lines, then STOP, handshake, heartbeat and queued commands, in that order."""
        opened = time.monotonic()
        next_ping = opened + FIRST_PING_S
        next_heartbeat = 0.0
        buffer = bytearray()

        while not self._quit.is_set():
            buffer += port.read(max(1, port.in_waiting))
            *lines, rest = buffer.split(b"\n")
            buffer = bytearray(rest[-MAX_BUFFER:])
            for raw in lines:
                line = raw.decode("ascii", errors="replace").strip()
                if not line:
                    continue
                message = parse_line(line)
                if isinstance(message, Event) and message.kind == "BOOT":
                    next_ping = 0.0
                elif isinstance(message, Ack):
                    self._handle_ack(message)
                self.line_received.emit(line)

            now = time.monotonic()
            with self._lock:
                stop_due = self._stop_wanted and now >= self._next_stop
                if stop_due:
                    self._next_stop = now + STOP_RETRY_S
            if stop_due:
                # The leading newline ends any half-sent line, so it cannot swallow STOP
                self._write(port, "STOP", prefix="\n")

            if not self._is_ready:
                if now >= next_ping:
                    self._write(port, "PING")
                    next_ping = now + PING_RETRY_S
                elif now - opened > HANDSHAKE_TIMEOUT_S:
                    raise LinkError(
                        messages.message("NO REPLY", f"no answer to PING in {HANDSHAKE_TIMEOUT_S:.0f} s", "Check port, flash firmware.")
                    )
                continue

            if now >= next_heartbeat and now - self._ui_alive < UI_TIMEOUT_S:
                self._write(port, "HB")
                next_heartbeat = max(next_heartbeat, now - HEARTBEAT_PERIOD_S) + HEARTBEAT_PERIOD_S
            while (line := self._next_command()) is not None:
                self._write(port, line)

    def _handle_ack(self, ack: Ack) -> None:
        """Ends the STOP repetition, and the handshake after the reply to PING."""
        if ack.command == "STOP":
            with self._lock:
                if self._next_stop:  # Ignore a late reply to an earlier STOP
                    self._stop_wanted = False
        elif ack.command == "PING" and not self._is_ready:
            if ack.info != PROTOCOL_VERSION:
                raise LinkError(
                    messages.message(
                        "VERSION MISMATCH",
                        f"controller {ack.info or 'unknown'}, app {PROTOCOL_VERSION}",
                        f"Flash firmware {PROTOCOL_VERSION}.",
                    )
                )
            self._is_ready = True
            self.ready.emit()

    def _next_command(self) -> str | None:
        with self._lock:
            return self._queue.popleft() if self._queue and not self._stop_wanted else None

    def _write(self, port, line: str, prefix: str = "") -> None:
        port.write(f"{prefix}{line}\n".encode("ascii", errors="replace"))
        self.line_sent.emit(line)
