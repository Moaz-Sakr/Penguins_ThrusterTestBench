"""Small framed tags such as DONE or MOCK, painted the same way in tables and in the header of a run."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QStyledItemDelegate, QStyleOptionViewItem, QWidget

import theme

TAG_HEIGHT = 18
PADDING = 6
GAP = 5

# Text color, frame color, background
_TONES = {
    "": (theme.TEXT, theme.BORDER_STRONG, theme.RAISED),
    "muted": (theme.MUTED, theme.BORDER_STRONG, theme.CANVAS),
    "ok": (theme.OK_TEXT, theme.OK_TEXT, theme.OK_BG),
    "warn": (theme.WARN_TEXT, theme.WARN_TEXT, theme.WARN_BG),
    "danger": (theme.DANGER_TEXT, theme.DANGER_TEXT, theme.DANGER_BG),
}
Tag = tuple[str, str]  # Text, tone


def _font():
    return theme.ui_font(11, bold=True)


def tag_width(text: str) -> int:
    return QFontMetrics(_font()).horizontalAdvance(text) + 2 * PADDING


def tags_width(tags: list[Tag]) -> int:
    return sum(tag_width(text) for text, _ in tags) + GAP * max(0, len(tags) - 1)


def draw_tags(painter: QPainter, tags: list[Tag], left: float, center: float, right: float) -> None:
    """Draws the tags from left to right. The last one that fits is shortened, further ones are left out."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = _font()
    painter.setFont(font)
    for text, tone in tags:
        width = min(tag_width(text), right - left)
        if width < 30:
            break
        color, frame, back = _TONES[tone]
        box = QRectF(left + 0.5, center - TAG_HEIGHT / 2 + 0.5, width - 1, TAG_HEIGHT - 1)
        painter.setPen(QPen(QColor(frame), 1))
        painter.setBrush(QColor(back))
        painter.drawRoundedRect(box, 3, 3)
        painter.setPen(QColor(color))
        shown = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, int(width - 2 * PADDING + 1))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, shown)
        left += width + GAP
    painter.restore()


class TagBar(QWidget):
    """One line of tags. Never wraps; the tooltip lists all of them."""

    def __init__(self) -> None:
        super().__init__()
        self._tags: list[Tag] = []
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(TAG_HEIGHT + 2)

    def set_tags(self, tags: list[Tag]) -> None:
        self._tags = [tag for tag in tags if tag[0]]
        self.setToolTip("\n".join(text for text, _ in self._tags))
        self.update()

    def texts(self) -> list[str]:
        return [text for text, _ in self._tags]

    def paintEvent(self, event) -> None:
        draw_tags(QPainter(self), self._tags, 0, self.height() / 2, self.width())


class TagDelegate(QStyledItemDelegate):
    """Table cell with tags, stored as a list in ROLE."""

    ROLE = Qt.ItemDataRole.UserRole + 1
    MARGIN = 8

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        super().paint(painter, option, index)  # Background and selection
        cell = option.rect
        draw_tags(painter, index.data(self.ROLE) or [], cell.left() + self.MARGIN, cell.center().y(), cell.right())

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(tags_width(index.data(self.ROLE) or []) + 2 * self.MARGIN, option.rect.height())
