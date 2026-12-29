"""Line icons drawn from inline SVG, tinted at load time."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

import theme

_PATHS = {
    "dashboard": (
        '<rect x="3" y="3" width="6" height="8" rx="1.5"/><rect x="11" y="3" width="6" height="5" rx="1.5"/>'
        '<rect x="3" y="13" width="6" height="4" rx="1.5"/><rect x="11" y="10" width="6" height="7" rx="1.5"/>'
    ),
    "manual": (
        '<path d="M3 6h7M14 6h3M3 14h3M10 14h7"/><circle cx="12" cy="6" r="2"/><circle cx="8" cy="14" r="2"/>'
    ),
    "config": (
        '<path d="M5 2.5h7l4 4v11H5z"/><path d="M12 2.5v4h4M8 10.5h5M8 13.5h5"/>'
    ),
    "sessions": '<path d="M3 3v14h14"/><path d="M7 14v-4M11 14V6M15 14v-6"/>',
    "compare": '<path d="M3 3v14h14"/><path d="M6 13l3.5-5 3 2.5L17 5M6 15l4-2.5 3 1 4-3.5"/>',
    "warning": '<path d="M10 3 18 16.5H2z"/><path d="M10 8v4M10 14.2v.1"/>',
    "chevron_up": '<path d="M5 12l5-5 5 5"/>',
    "chevron_down": '<path d="M5 8l5 5 5-5"/>',
}


def pixmap(name: str, color: str, size: int = 18) -> QPixmap:
    """Renders one of the icons in the given color."""
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="none" stroke="{color}" '
        f'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">{_PATHS[name]}</svg>'
    )
    scale = 3  # Enough pixels for high-DPI screens
    image = QPixmap(QSize(size, size) * scale)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(painter)
    painter.end()
    image.setDevicePixelRatio(scale)
    return image


def nav_icon(name: str) -> QIcon:
    """Muted normally, bright while its page is selected."""
    icon = QIcon()
    icon.addPixmap(pixmap(name, theme.MUTED), QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(pixmap(name, theme.TEXT), QIcon.Mode.Normal, QIcon.State.On)
    return icon


def icon(name: str, color: str = theme.MUTED) -> QIcon:
    return QIcon(pixmap(name, color))
