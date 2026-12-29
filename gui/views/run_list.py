"""Table of the recorded runs with its filter bar, used by Sessions and Compare Runs."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QStackedWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import theme
from analysis import cached_metadata
from controller import BenchController
from views.tables import make_table
from views.tags import Tag, TagDelegate, tags_width
from views.widgets import Segmented, label

COLUMNS = ("Started", "Profile", "Thruster", "Status")
THRUSTER_COLUMN = 2
STATUS_COLUMN = 3
PROFILE_WIDTH = 60
THRUSTER_MIN_WIDTH = 76
CELL_MARGIN = 8
SCROLL_BAR_WIDTH = 10
TICK_WIDTH = 42  # Check box and color dot
PROFILE_FILTERS = ("All", "A", "B", "C")
PATH_ROLE = Qt.ItemDataRole.UserRole


def started_text(path: Path, metadata: dict[str, str]) -> str:
    """Start time from the metadata, or from the file name of an incomplete file."""
    try:
        if "started" in metadata:
            started = datetime.fromisoformat(metadata["started"])
        else:
            started = datetime.strptime(path.stem[4:19], "%Y%m%d_%H%M%S")
    except ValueError:
        return path.stem[4:]
    return f"{started:%d %b %H:%M}"  # The file name with year and seconds is in the tooltip


def status_tag(result: str) -> Tag:
    """Short form of the result of a run."""
    if result == "completed":
        return "DONE", "ok"
    if result in ("stopped by operator", "disarmed by operator"):
        return "STOP", "warn"
    if result.startswith("fault"):
        return "FAULT", "danger"
    if result == "recording":
        return "REC", ""
    return "ABORT", "muted"  # Link lost, controller restarted, file incomplete


def is_mock(metadata: dict[str, str]) -> bool:
    return metadata.get("source") == "simulator"


def run_tags(metadata: dict[str, str], result: str) -> list[Tag]:
    return [status_tag(result)] + ([("MOCK", "muted")] if is_mock(metadata) else [])


def swatch(color: str | None, size: int = 9) -> QIcon:
    """Dot in the color of a curve. None gives an empty icon of the same size, so the texts stay aligned."""
    ratio = 3
    image = QPixmap(QSize(size, size) * ratio)
    image.fill(Qt.GlobalColor.transparent)
    if color is not None:
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(image.rect())
        painter.end()
    image.setDevicePixelRatio(ratio)
    return QIcon(image)


class RunList(QWidget):
    """Filter bar and table. With tickable=True every row has a check box and a color dot."""

    selection_changed = Signal()
    reloaded = Signal()  # The filter or the folder has changed, the selection may be smaller now
    ticked = Signal(object, bool)  # Path, checked

    def __init__(self, controller: BenchController, tickable: bool = False) -> None:
        super().__init__()
        self._controller = controller
        self._directory = controller.logger.directory
        self._tickable = tickable
        self._colors: dict[Path, str] = {}  # Ticked runs, always listed whatever the filter is

        self._profile = Segmented(PROFILE_FILTERS, compact=True)
        self._profile.setToolTip("Filter by profile")
        self._profile.selected.connect(lambda index: self.reload())
        self._hide_mock = QCheckBox("Hide mock runs")
        self._hide_mock.toggled.connect(lambda checked: self.reload())
        self._count = label("", "muted")
        bar = QHBoxLayout()
        bar.setSpacing(10)
        bar.addWidget(self._profile)
        bar.addWidget(self._hide_mock)
        bar.addStretch()
        bar.addWidget(self._count)

        self.table = make_table(COLUMNS)
        self.table.setItemDelegateForColumn(STATUS_COLUMN, TagDelegate(self.table))
        self.table.setIconSize(QSize(9, 9))
        started = QFontMetrics(theme.mono_font(12)).horizontalAdvance("29 Dec 22:55") + 2 * CELL_MARGIN + 10
        widths = (
            started + (TICK_WIDTH if tickable else 0),
            PROFILE_WIDTH,
            THRUSTER_MIN_WIDTH,
            tags_width([("ABORT", ""), ("MOCK", "")]) + 2 * CELL_MARGIN,
        )
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(THRUSTER_MIN_WIDTH - 20)
        for column, width in enumerate(widths):
            self.table.setColumnWidth(column, width)
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(THRUSTER_COLUMN, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumWidth(sum(widths) + SCROLL_BAR_WIDTH)  # Every column in full, whatever the window size
        if tickable:
            self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            self.table.itemChanged.connect(self._on_item_changed)
        else:
            self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            self.table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.table.itemSelectionChanged.connect(self.selection_changed)
        self._empty = label("", "empty", wrap=True)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._stack = QStackedWidget()
        self._stack.addWidget(self.table)
        self._stack.addWidget(self._empty)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addLayout(bar)
        layout.addWidget(self._stack, 1)

    # ---------------------------------------------------------------- Content
    @property
    def active_path(self) -> Path | None:
        """The file that is being recorded right now. It must not be edited, compared or deleted."""
        logger = self._controller.logger
        return logger.path if logger.active else None

    def files(self) -> list[Path]:
        return sorted(self._directory.glob("run_*.csv"), reverse=True)

    def reload(self) -> None:
        """Reads the log folder again. Keeps the selection as far as the filter allows."""
        selected = set(self.selected_paths())
        files = self.files()
        shown = [(path, metadata) for path in files if self._matches(path, metadata := self._metadata(path))]
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(len(shown))
        for row, (path, metadata) in enumerate(shown):
            self._fill_row(row, path, metadata)
        self.table.blockSignals(False)
        self._count.setText(f"{len(shown)} of {len(files)}")
        self._empty.setText("No runs match filter" if files else "No runs recorded")
        self._stack.setCurrentIndex(0 if shown else 1)
        self.select(selected)
        self.reloaded.emit()

    @staticmethod
    def _metadata(path: Path) -> dict[str, str]:
        try:
            return cached_metadata(path)
        except OSError:
            return {}

    def _matches(self, path: Path, metadata: dict[str, str]) -> bool:
        if path in self._colors:
            return True
        if self._hide_mock.isChecked() and is_mock(metadata):
            return False
        wanted = PROFILE_FILTERS[self._profile.index]
        return wanted == "All" or metadata.get("profile", "?")[:1] == wanted

    def _fill_row(self, row: int, path: Path, metadata: dict[str, str]) -> None:
        recording = path == self.active_path
        result = metadata.get("result", "recording" if recording else "incomplete")
        cells = (started_text(path, metadata), metadata.get("profile", "?")[:1], metadata.get("thruster_id") or "-", "")
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            item.setData(PATH_ROLE, path)
            item.setToolTip(f"{path.name}\nThruster: {cells[THRUSTER_COLUMN]}\nResult: {result}\nSource: {metadata.get('source', 'unknown')}")
            if column == 0:
                item.setFont(theme.mono_font(12))
                if self._tickable:
                    item.setIcon(swatch(self._colors.get(path)))
                    if not recording:
                        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        item.setCheckState(Qt.CheckState.Checked if path in self._colors else Qt.CheckState.Unchecked)
            elif column == STATUS_COLUMN:
                item.setData(TagDelegate.ROLE, run_tags(metadata, result))
            self.table.setItem(row, column, item)

    # ---------------------------------------------------------------- Selection
    def selected_paths(self) -> list[Path]:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        return [self.table.item(row, 0).data(PATH_ROLE) for row in rows]

    def select(self, paths: set[Path]) -> None:
        """Marks these runs without reporting a change."""
        if self._tickable:
            return
        self.table.blockSignals(True)
        self.table.clearSelection()
        mode = self.table.selectionMode()
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(PATH_ROLE) in paths:
                self.table.selectRow(row)
        self.table.setSelectionMode(mode)
        self.table.blockSignals(False)

    def reveal(self, path: Path) -> None:
        """Selects one run. Clears the filter if it hides this run."""
        if not self._matches(path, self._metadata(path)):
            for widget in (self._profile, self._hide_mock):
                widget.blockSignals(True)
            self._profile.select(0)
            self._hide_mock.setChecked(False)
            for widget in (self._profile, self._hide_mock):
                widget.blockSignals(False)
        self.reload()
        self.select({path})
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(PATH_ROLE) == path:
                self.table.scrollToItem(self.table.item(row, 0))

    # ---------------------------------------------------------------- Ticks
    def set_colors(self, colors: dict[Path, str]) -> None:
        """The ticked runs with the color of their curves."""
        self._colors = colors
        self.table.blockSignals(True)
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            path = item.data(PATH_ROLE)
            item.setIcon(swatch(colors.get(path)))
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                item.setCheckState(Qt.CheckState.Checked if path in colors else Qt.CheckState.Unchecked)
        self.table.blockSignals(False)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == 0:
            self.ticked.emit(item.data(PATH_ROLE), item.checkState() is Qt.CheckState.Checked)
