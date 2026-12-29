"""Read-only tables in the app style."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget

import theme

ROW_HEIGHT = 25
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def make_table(headers: tuple[str, ...], table: QTableWidget | None = None) -> QTableWidget:
    """Sets up a table without grid, selection marks and editing."""
    table = table or QTableWidget()
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
    table.setShowGrid(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.horizontalHeader().setHighlightSections(False)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return table


class FigureTable(QTableWidget):
    """One row per figure, one column of values per run or hold.

    The names of the figures are the row headers, so they stay in place when many runs scroll sideways.
    Every column is as wide as its texts need. Spare room is shared up to max_width, so the values
    stay close to their names.
    """

    def __init__(self, headers: tuple[str, ...], name_width: int, max_width: int) -> None:
        super().__init__()
        self._max_width = max_width
        make_table(headers, self)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setCornerButtonEnabled(False)
        names = self.verticalHeader()
        names.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        names.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        names.setSectionsClickable(False)
        names.setHighlightSections(False)
        names.setFixedWidth(name_width)
        names.show()

    def set_names(self, names: list[str]) -> None:
        """Sets the number of rows and the name of each one."""
        self.setRowCount(len(names))
        self.setVerticalHeaderLabels(names)

    def names(self) -> list[str]:
        return [self.verticalHeaderItem(row).text() for row in range(self.rowCount())]

    def fit_columns(self) -> None:
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        columns = [column for column in range(self.columnCount()) if not self.isColumnHidden(column)]
        share = self.viewport().width() // max(1, len(columns))
        for column in columns:
            needed = max(self.sizeHintForColumn(column), header.sectionSizeHint(column))
            self.setColumnWidth(column, max(needed, min(share, self._max_width)))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_columns()  # Also when a scroll bar takes some of the width


class RunHeader(QHeaderView):
    """Header with the color dot of the run directly in front of its name."""

    DOT = 8
    GAP = 6
    MARGIN = 6  # Like DeltaDelegate, which draws the values below

    def __init__(self) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self._runs: dict[int, tuple[str, str]] = {}  # Column -> name, color

    def set_runs(self, runs: dict[int, tuple[str, str]]) -> None:
        self._runs = runs
        self.viewport().update()

    @staticmethod
    def _font():
        return theme.ui_font(12, bold=True)

    def sectionSizeFromContents(self, index: int):
        size = super().sectionSizeFromContents(index)
        if index in self._runs:
            text = QFontMetrics(self._font()).horizontalAdvance(self._runs[index][0])
            size.setWidth(text + self.DOT + self.GAP + 2 * self.MARGIN + 2)
        return size

    def paintSection(self, painter: QPainter, rect: QRect, index: int) -> None:
        painter.save()
        super().paintSection(painter, rect, index)  # Background and line, the item itself has no text
        painter.restore()
        if index not in self._runs:
            return
        name, color = self._runs[index]
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self._font())
        painter.setPen(QColor(theme.TEXT))
        area = rect.adjusted(self.MARGIN, 0, -self.MARGIN, 0)
        painter.drawText(area, RIGHT, name)
        left = area.right() - QFontMetrics(self._font()).horizontalAdvance(name) - self.GAP - self.DOT
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(left, area.center().y() - self.DOT // 2 + 1, self.DOT, self.DOT)
        painter.restore()
