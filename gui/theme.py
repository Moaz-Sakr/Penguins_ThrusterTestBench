"""Colors, fonts and the application style sheet: a neutral dark instrument look."""

from __future__ import annotations

import sys
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QWidget

# The one-file .exe unpacks its data files into sys._MEIPASS
ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "assets"

CANVAS = "#0E1116"
SURFACE = "#151A22"
RAISED = "#1D2430"  # Inputs, buttons, hovered and selected rows
RAISED_HOVER = "#263040"
BORDER = "#2A3342"
BORDER_STRONG = "#3A465A"
TEXT = "#E6EAF0"
MUTED = "#94A0B3"
DISABLED = "#5C6779"

ACCENT = "#3B82F6"
ACCENT_FILL = "#2563C9"  # White text needs a darker blue than lines do
ACCENT_FILL_HOVER = "#2E70DC"

# Status colors, used for nothing else: text and line color, background
OK_TEXT, OK_BG = "#22C55E", "#12261C"
WARN_TEXT, WARN_BG = "#F59E0B", "#2A2112"
DANGER_TEXT, DANGER_BG = "#EF4444", "#2C171B"
ESTOP, ESTOP_HOVER = "#D92626", "#EF4444"

# Plot series, chosen away from the status colors
SERIES_A = "#5B9CF6"
SERIES_B = "#C3CBD8"
SERIES_C = "#4FB8AE"
# One color per run on the Compare Runs page
RUN_COLORS = (SERIES_A, SERIES_C, "#B79CF2", "#E08BB5", SERIES_B, "#7C8CA6")
REGION = "#3B82F6"  # Shading of the holds, drawn almost transparent

UI_FAMILIES = ("Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI")
MONO_FAMILIES = ("Cascadia Mono", "Consolas")


def _first_installed(families: tuple[str, ...]) -> str:
    """The first font of the list that is installed, otherwise the last one."""
    installed = set(QFontDatabase.families())
    return next((name for name in families if name in installed), families[-1])


def mono_font(pixel_size: int, bold: bool = False) -> QFont:
    """For numbers: every digit has the same width, so live values do not jitter."""
    font = QFont(_first_installed(MONO_FAMILIES))
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPixelSize(pixel_size)
    font.setBold(bold)
    return font


def ui_font(pixel_size: int, bold: bool = False) -> QFont:
    font = QFont(_first_installed(UI_FAMILIES))
    font.setPixelSize(pixel_size)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return font


def app_icon() -> QIcon:
    """All sizes from 16 to 256 px, Windows picks the one it needs."""
    return QIcon(str(ASSETS / "app.ico"))


def restyle(widget: QWidget, **properties: object) -> None:
    """Sets dynamic properties and re-applies the style sheet rules that depend on them."""
    if all(widget.property(name) == value for name, value in properties.items()):
        return
    for name, value in properties.items():
        widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def apply(app: QApplication) -> None:
    """Called once at start, before any widget is created."""
    app.setStyle("Fusion")
    app.setFont(ui_font(13))

    palette = QPalette()
    for role, color in (
        (QPalette.ColorRole.Window, CANVAS),
        (QPalette.ColorRole.Base, SURFACE),
        (QPalette.ColorRole.AlternateBase, SURFACE),
        (QPalette.ColorRole.Button, RAISED),
        (QPalette.ColorRole.WindowText, TEXT),
        (QPalette.ColorRole.Text, TEXT),
        (QPalette.ColorRole.ButtonText, TEXT),
        (QPalette.ColorRole.PlaceholderText, MUTED),
        (QPalette.ColorRole.Highlight, ACCENT_FILL),
        (QPalette.ColorRole.HighlightedText, "#FFFFFF"),
        (QPalette.ColorRole.ToolTipBase, RAISED),
        (QPalette.ColorRole.ToolTipText, TEXT),
    ):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(_style_sheet())
    pg.setConfigOptions(antialias=True, background=SURFACE, foreground=MUTED)


def _style_sheet() -> str:
    """Qt style sheet. Widgets are selected by object name (#card) and by the
    properties "role", "variant" and "tone" that views/widgets.py sets.
    """
    mono = _first_installed(MONO_FAMILIES)
    chevron = (ASSETS / "chevron_down.svg").as_posix()
    check = (ASSETS / "check.svg").as_posix()
    return f"""
    QWidget {{ color: {TEXT}; font-size: 13px; }}
    QMainWindow, QDialog, #page {{ background: {CANVAS}; }}
    QLabel {{ background: transparent; }}
    QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; padding: 4px 7px; }}

    #sidebar {{ background: {SURFACE}; border: none; border-right: 1px solid {BORDER}; }}
    #header {{ background: {SURFACE}; border: none; border-bottom: 1px solid {BORDER}; }}
    #consoleBar {{ background: {SURFACE}; border: none; border-top: 1px solid {BORDER}; }}
    #separator {{ background: {BORDER}; border: none; }}

    #card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 4px; }}
    #banner {{ background: {WARN_BG}; border: 1px solid {WARN_TEXT}; border-radius: 4px; }}
    #banner[tone="danger"] {{ background: {DANGER_BG}; border-color: {DANGER_TEXT}; }}
    #sidebarStatus {{ background: transparent; border: none; border-top: 1px solid {BORDER}; }}

    QLabel[role="pageTitle"] {{ font-size: 16px; font-weight: 600; }}
    QLabel[role="cardTitle"] {{ font-size: 13px; font-weight: 600; }}
    QLabel[role="brand"] {{ font-size: 14px; font-weight: 600; }}
    QLabel[role="muted"] {{ color: {MUTED}; font-size: 12px; }}
    QLabel[role="status"] {{ font-size: 13px; }}
    QLabel[role="section"] {{ color: {MUTED}; font-size: 11px; font-weight: 600; }}
    QLabel[role="empty"] {{ color: {MUTED}; font-size: 14px; }}
    QLabel[role="mono"] {{ font-family: "{mono}"; font-size: 12px; }}
    QLabel[role="kpi"] {{ font-family: "{mono}"; font-size: 24px; font-weight: 600; }}
    QLabel[role="value"] {{ font-family: "{mono}"; font-size: 14px; font-weight: 600; }}
    QLabel[role="readout"] {{
        font-family: "{mono}"; font-size: 12px; background: {RAISED};
        border: 1px solid {BORDER_STRONG}; border-radius: 4px; padding: 5px 8px;
    }}
    QLabel[role="tag"] {{
        color: {TEXT}; background: {RAISED}; border: 1px solid {BORDER}; border-radius: 3px;
        padding: 1px 6px; font-size: 12px;
    }}
    QLabel[tone="ok"] {{ color: {OK_TEXT}; }}
    QLabel[tone="warn"] {{ color: {WARN_TEXT}; }}
    QLabel[tone="danger"] {{ color: {DANGER_TEXT}; }}
    QLabel[role="tag"][tone="ok"] {{ color: {OK_TEXT}; background: {OK_BG}; border-color: {OK_TEXT}; }}
    QLabel[role="tag"][tone="warn"] {{ color: {WARN_TEXT}; background: {WARN_BG}; border-color: {WARN_TEXT}; }}
    QLabel[role="tag"][tone="danger"] {{ color: {DANGER_TEXT}; background: {DANGER_BG}; border-color: {DANGER_TEXT}; }}

    #pill {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 4px; }}
    #pill QLabel {{ color: {MUTED}; font-size: 12px; font-weight: 600; }}
    #pill[tone="ok"] {{ background: {OK_BG}; border-color: {OK_TEXT}; }}
    #pill[tone="ok"] QLabel {{ color: {OK_TEXT}; }}
    #pill[tone="warn"] {{ background: {WARN_BG}; border-color: {WARN_TEXT}; }}
    #pill[tone="warn"] QLabel {{ color: {WARN_TEXT}; }}
    #pill[tone="danger"] {{ background: {DANGER_BG}; border-color: {DANGER_TEXT}; }}
    #pill[tone="danger"] QLabel {{ color: {DANGER_TEXT}; }}

    QPushButton {{
        background: {RAISED}; border: 1px solid {BORDER}; border-radius: 4px;
        padding: 0 12px; min-height: 26px; font-weight: 500;
    }}
    QPushButton:hover {{ background: {RAISED_HOVER}; border-color: {BORDER_STRONG}; }}
    QPushButton:pressed {{ background: {BORDER}; }}
    QPushButton:focus {{ border-color: {ACCENT}; }}
    QPushButton:disabled {{ background: {SURFACE}; color: {DISABLED}; border-color: {BORDER}; }}
    QPushButton[variant="primary"] {{ background: {ACCENT_FILL}; border-color: {ACCENT}; color: #FFFFFF; font-weight: 600; }}
    QPushButton[variant="primary"]:hover {{ background: {ACCENT_FILL_HOVER}; }}
    QPushButton[variant="primary"]:disabled {{ background: {RAISED}; color: {DISABLED}; border-color: {BORDER}; }}
    QPushButton[variant="ghost"] {{ background: transparent; border: none; color: {MUTED}; padding: 0 6px; }}
    QPushButton[variant="ghost"]:hover {{ color: {TEXT}; }}
    QPushButton[variant="danger"] {{ color: {DANGER_TEXT}; }}
    QPushButton[variant="danger"]:hover {{ background: {DANGER_BG}; border-color: {DANGER_TEXT}; }}
    QPushButton[variant="danger"]:disabled {{ color: {DISABLED}; }}

    QPushButton[prominent="true"] {{ min-height: 34px; font-size: 14px; font-weight: 700; }}
    QPushButton[variant="arm"] {{ background: {WARN_BG}; color: {WARN_TEXT}; border: 2px solid {WARN_TEXT}; }}
    QPushButton[variant="arm"]:hover {{ background: #3D2F14; }}
    QPushButton[variant="arm"]:disabled {{ background: {SURFACE}; color: {DISABLED}; border: 2px solid {BORDER}; }}
    QPushButton[variant="armed"] {{ background: {WARN_TEXT}; color: #14100A; border: 2px solid {WARN_TEXT}; }}
    QPushButton[variant="armed"]:hover {{ background: #FFB224; }}
    #estop {{
        background: {ESTOP}; color: #FFFFFF; border: 2px solid {DANGER_TEXT}; border-radius: 4px;
        min-height: 32px; padding: 0 20px; font-size: 15px; font-weight: 800;
    }}
    #estop:hover, #estop:pressed {{ background: {ESTOP_HOVER}; }}
    #estop:focus {{ border-color: #FFFFFF; }}

    QPushButton[variant="nav"] {{
        background: transparent; border: none; border-left: 2px solid transparent; border-radius: 0;
        color: {MUTED}; text-align: left; padding: 0 10px; min-height: 32px;
    }}
    QPushButton[variant="nav"]:hover {{ color: {TEXT}; background: {RAISED}; }}
    QPushButton[variant="nav"]:checked {{ background: {RAISED}; color: {TEXT}; border-left: 2px solid {ACCENT}; }}
    QPushButton[variant="nav"]:focus {{ color: {TEXT}; }}

    #segmented {{ background: {CANVAS}; border: 1px solid {BORDER}; border-radius: 4px; }}
    #segmented QPushButton {{
        background: transparent; border: none; border-radius: 3px; color: {MUTED};
        min-height: 24px; padding: 0 12px;
    }}
    #segmented[compact="true"] QPushButton {{ min-height: 20px; padding: 0 8px; font-size: 12px; }}
    #segmented QPushButton:hover {{ color: {TEXT}; }}
    #segmented QPushButton:checked {{ background: {ACCENT_FILL}; color: #FFFFFF; }}
    #segmented QPushButton:disabled {{ color: {DISABLED}; }}
    #segmented QPushButton:checked:disabled {{ background: {RAISED_HOVER}; color: {MUTED}; }}

    QLineEdit, QSpinBox, QComboBox {{
        background: {RAISED}; border: 1px solid {BORDER}; border-radius: 4px;
        padding: 0 8px; min-height: 26px; selection-background-color: {ACCENT_FILL};
    }}
    QLineEdit:hover, QSpinBox:hover, QComboBox:hover {{ border-color: {BORDER_STRONG}; }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
    QLineEdit[numeric="true"], QSpinBox {{ font-family: "{mono}"; }}
    QLineEdit[invalid="true"] {{ border-color: {DANGER_TEXT}; }}
    QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ background: {SURFACE}; color: {DISABLED}; }}
    QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
    QComboBox::drop-down {{ border: none; width: 24px; }}
    QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}
    QComboBox QAbstractItemView {{
        background: {SURFACE}; border: 1px solid {BORDER_STRONG}; outline: none; padding: 2px;
        selection-background-color: {ACCENT_FILL};
    }}
    QCheckBox {{ color: {TEXT}; font-size: 12px; spacing: 6px; }}
    QCheckBox:disabled {{ color: {DISABLED}; }}
    QCheckBox::indicator, QTableWidget::indicator {{
        width: 13px; height: 13px; border: 1px solid {BORDER_STRONG}; border-radius: 2px; background: {CANVAS};
    }}
    QCheckBox::indicator:hover, QTableWidget::indicator:hover {{ border-color: {ACCENT}; }}
    QCheckBox::indicator:checked, QTableWidget::indicator:checked {{
        background: {ACCENT_FILL}; border-color: {ACCENT}; image: url("{check}");
    }}

    QSlider {{ min-height: 24px; }}
    QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: {BORDER}; }}
    QSlider::handle:horizontal {{
        width: 10px; height: 20px; margin: -8px 0; border-radius: 2px; background: {TEXT};
    }}
    QSlider::handle:horizontal:disabled {{ background: {DISABLED}; }}

    QPlainTextEdit {{
        background: {CANVAS}; border: 1px solid {BORDER}; border-radius: 4px; padding: 4px;
        font-family: "{mono}"; font-size: 12px; selection-background-color: {ACCENT_FILL};
    }}

    QTableWidget {{ background: transparent; border: none; outline: none; }}
    QTableWidget::item {{ border: none; border-bottom: 1px solid {BORDER}; padding: 0 8px; }}
    QTableWidget::item:selected {{ background: {RAISED_HOVER}; color: {TEXT}; }}
    QTableWidget QLineEdit {{ min-height: 0; padding: 0 6px; border-radius: 2px; font-family: "{mono}"; }}
    QHeaderView {{ background: transparent; }}
    QHeaderView::section {{
        background: {SURFACE}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER_STRONG};
        padding: 4px 8px; font-size: 12px; font-weight: 600;
    }}
    QHeaderView::section:vertical {{
        color: {TEXT}; border-bottom: 1px solid {BORDER}; font-size: 13px; font-weight: 400;
    }}
    QTableCornerButton::section {{ background: {SURFACE}; border: none; border-bottom: 1px solid {BORDER_STRONG}; }}

    QSplitter::handle {{ background: transparent; }}
    QSplitter::handle:hover {{ background: {ACCENT}; }}

    QAbstractScrollArea::corner {{ background: transparent; border: none; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
    QScrollBar::handle {{ background: {BORDER_STRONG}; border-radius: 3px; margin: 2px; min-height: 28px; min-width: 28px; }}
    QScrollBar::handle:hover {{ background: {DISABLED}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    """
