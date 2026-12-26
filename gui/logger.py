"""Writes one CSV file per test run into the logs folder."""

from __future__ import annotations

import csv
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from protocol import PROTOCOL_VERSION, Profile, Telemetry, TestConfig


def _log_directory() -> Path:
    """gui/logs, or for the packaged app a logs folder next to the .exe.

    A one-file .exe unpacks itself into a temporary folder that is deleted when it closes, so
    __file__ must not be used there.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "logs"
    return Path(__file__).resolve().parent / "logs"


LOG_DIR = _log_directory()

# Column names and their order in the file. analysis.py reads them by name.
COLUMNS = (
    "timestamp_ms",
    "state",
    "stage",
    "pwm_us",
    "voltage_v",
    "current_a",
    "power_w",
    "mosfet_c",
    "heatsink_c",
    "thrust_g",
    "fault_mask",
)


def _cell(value: float | None, decimals: int) -> str:
    """Fixed decimals, empty for a missing reading."""
    return "" if value is None else f"{value:.{decimals}f}"


class RunLogger:
    """Metadata goes into "# key: value" lines: the setup on top, the result at the end.

    The newest row is held back until the next one arrives, so a manual scale reading can
    still be written into the row it was taken on. All older rows are already on disk.
    """

    def __init__(self, directory: Path = LOG_DIR) -> None:
        self.directory = directory
        self.path: Path | None = None
        self._file = None
        self._writer = None
        self._newest: Telemetry | None = None

    @property
    def active(self) -> bool:
        return self._file is not None

    def start(self, profile: Profile, config: TestConfig, details: dict[str, object]) -> Path:
        """Opens a new file and writes the setup. Raises OSError if that fails."""
        self.finish("interrupted")
        now = datetime.now()
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"run_{now:%Y%m%d_%H%M%S}_profile{profile.name}.csv"
        self._file = path.open("x", encoding="utf-8", newline="")
        self.path = path

        metadata = {
            "started": now.isoformat(timespec="seconds"),
            "profile": f"{profile.name} ({profile.title})",
            **details,
            "protocol": PROTOCOL_VERSION,
            **config.as_metadata(),
        }
        for key, value in metadata.items():
            self._write_metadata(key, value)
        self._writer = csv.writer(self._file)
        self._writer.writerow(COLUMNS)
        self._file.flush()
        return path

    def write(self, sample: Telemetry) -> None:
        """Called for every telemetry sample of a run."""
        if self._file is None:
            return
        self._write_newest()
        self._newest = sample

    def attach_thrust(self, grams: float) -> bool:
        """Puts a manual reading into the thrust_g cell of the newest row."""
        if self._newest is None:
            return False
        self._newest = replace(self._newest, thrust_g=grams)
        return True

    def _write_newest(self) -> None:
        sample, self._newest = self._newest, None
        if sample is None:
            return
        self._writer.writerow(
            (
                sample.timestamp_ms,
                sample.state.name,
                sample.stage.name,
                sample.pwm_us,
                _cell(sample.voltage_v, 2),
                _cell(sample.current_a, 2),
                _cell(sample.power_w, 1),
                _cell(sample.mosfet_c, 1),
                _cell(sample.heatsink_c, 1),
                _cell(sample.thrust_g, 1),
                sample.fault_mask,
            )
        )
        self._file.flush()

    def finish(self, result: str) -> Path | None:
        """Writes the result and closes the file. Does nothing if no run is being logged."""
        if self._file is None:
            return None
        try:
            self._write_newest()
            self._write_metadata("result", result)
        finally:
            self._file.close()
            self._file = None
            self._writer = None
        return self.path

    def _write_metadata(self, key: str, value: object) -> None:
        """One "# key: value" line. Line breaks in the value are removed."""
        self._file.write(f"# {key}: {' '.join(str(value).split())}\r\n")
