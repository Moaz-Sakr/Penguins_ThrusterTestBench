"""Team Penguins palette, fonts and the application style sheet."""

from __future__ import annotations

from pathlib import Path

import pyqtgraph as pg
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QWidget

ASSETS = Path(__file__).resolve().parent / "assets"

CANVAS = "#0D1528"
SIDEBAR = "#0A101E"
SIDEBAR_BORDER = "#1C2742"
SURFACE = "#131D36"
BORDER = "#1E2B4A"
PRIMARY = "#26437E"
PRIMARY_HOVER = "#2F5196"
NAV_ACTIVE = "#1D2642"
TEXT = "#F1F5F9"
MUTED = "#8494B2"

# Status colors: background of the pill or card, text
OK_BG, OK_TEXT = "#122D28", "#34D399"
WARN_BG, WARN_TEXT = "#332612", "#F59E0B"
DANGER_BG, DANGER_TEXT = "#381923", "#F43F5E"
ESTOP, ESTOP_HOVER = "#DC2626", "#B91C1C"

# Plot series. Status colors stay reserved for status, so the curves use blue and lavender.
SERIES_A = "#6C9BF5"
SERIES_B = "#C9C3FA"

UI_FAMILIES = ("Segoe UI", "Inter")
MONO_FAMILIES = ("JetBrains Mono", "Consolas")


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
        (QPalette.ColorRole.Button, SURFACE),
        (QPalette.ColorRole.WindowText, TEXT),
        (QPalette.ColorRole.Text, TEXT),
        (QPalette.ColorRole.ButtonText, TEXT),
        (QPalette.ColorRole.PlaceholderText, MUTED),
        (QPalette.ColorRole.Highlight, PRIMARY),
        (QPalette.ColorRole.HighlightedText, TEXT),
        (QPalette.ColorRole.ToolTipBase, NAV_ACTIVE),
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
    QMainWindow, QDialog, QMessageBox, #page {{ background: {CANVAS}; }}
    QLabel {{ background: transparent; }}
    QToolTip {{
        background: {NAV_ACTIVE}; color: {TEXT}; border: 1px solid {BORDER}; padding: 5px 8px;
    }}

    #sidebar {{ background: {SIDEBAR}; border: none; border-right: 1px solid {SIDEBAR_BORDER}; }}
    #header {{ background: {CANVAS}; border: none; border-bottom: 1px solid {SIDEBAR_BORDER}; }}
    #consoleBar {{ background: {SIDEBAR}; border: none; border-top: 1px solid {SIDEBAR_BORDER}; }}

    #card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
    #card[highlighted="true"] {{ background: {PRIMARY}; border-color: {PRIMARY_HOVER}; }}
    #card[tone="warn"] {{ background: {WARN_BG}; border-color: #5A431C; }}
    #card[tone="danger"] {{ background: {DANGER_BG}; border-color: #652838; }}

    QLabel[role="pageTitle"] {{ font-size: 20px; font-weight: 600; }}
    QLabel[role="cardTitle"] {{ font-size: 14px; font-weight: 600; }}
    QLabel[role="brand"] {{ font-size: 15px; font-weight: 600; }}
    QLabel[role="muted"] {{ color: {MUTED}; font-size: 12px; }}
    QLabel[role="section"] {{
        color: {MUTED}; font-size: 11px; font-weight: 600; letter-spacing: 1px;
    }}
    QLabel[role="mono"] {{ font-family: "{mono}"; }}
    QLabel[role="kpi"] {{ font-family: "{mono}"; font-size: 26px; font-weight: 700; }}
    QLabel[role="value"] {{ font-family: "{mono}"; font-size: 15px; font-weight: 700; }}
    QLabel[tone="ok"] {{ color: {OK_TEXT}; }}
    QLabel[tone="warn"] {{ color: {WARN_TEXT}; }}
    QLabel[tone="danger"] {{ color: {DANGER_TEXT}; }}
    #card[highlighted="true"] QLabel[role="muted"] {{ color: #C6D3EE; }}

    #pill {{ background: {NAV_ACTIVE}; border-radius: 13px; }}
    #pill QLabel {{ color: {MUTED}; font-size: 12px; font-weight: 600; }}
    #pill[tone="ok"] {{ background: {OK_BG}; }}
    #pill[tone="ok"] QLabel {{ color: {OK_TEXT}; }}
    #pill[tone="warn"] {{ background: {WARN_BG}; }}
    #pill[tone="warn"] QLabel {{ color: {WARN_TEXT}; }}
    #pill[tone="danger"] {{ background: {DANGER_BG}; }}
    #pill[tone="danger"] QLabel {{ color: {DANGER_TEXT}; }}

    QPushButton {{
        background: {NAV_ACTIVE}; border: 1px solid {BORDER}; border-radius: 8px;
        padding: 0 14px; min-height: 32px; font-weight: 600;
    }}
    QPushButton:hover {{ background: #26325A; }}
    QPushButton:pressed {{ background: {BORDER}; }}
    QPushButton:focus {{ border-color: {PRIMARY_HOVER}; }}
    QPushButton:disabled {{ background: {SURFACE}; color: #55637F; border-color: {BORDER}; }}
    QPushButton[variant="primary"] {{ background: {PRIMARY}; border-color: {PRIMARY_HOVER}; }}
    QPushButton[variant="primary"]:hover {{ background: {PRIMARY_HOVER}; }}
    QPushButton[variant="primary"]:disabled {{
        background: #182544; color: #55637F; border-color: {BORDER};
    }}
    QPushButton[variant="ghost"] {{ background: transparent; border: none; color: {MUTED}; padding: 0 8px; }}
    QPushButton[variant="ghost"]:hover {{ color: {TEXT}; }}
    #estop {{
        background: {ESTOP}; color: #FFFFFF; border: none; border-radius: 8px;
        min-height: 38px; padding: 0 22px; font-size: 15px; font-weight: 800;
    }}
    #estop:hover, #estop:pressed {{ background: {ESTOP_HOVER}; }}
    #estop:focus {{ border: 2px solid #FFFFFF; }}

    QPushButton[variant="nav"] {{
        background: transparent; border: none; border-radius: 9px; color: {MUTED};
        text-align: left; padding: 0 12px; min-height: 38px; font-size: 13px; font-weight: 600;
    }}
    QPushButton[variant="nav"]:hover {{ color: {TEXT}; background: #111A30; }}
    QPushButton[variant="nav"]:checked {{ background: {NAV_ACTIVE}; color: {TEXT}; }}
    QPushButton[variant="nav"]:focus {{ border: 1px solid {PRIMARY_HOVER}; }}

    #segmented {{ background: {CANVAS}; border: 1px solid {BORDER}; border-radius: 9px; }}
    #segmented QPushButton {{
        background: transparent; border: none; border-radius: 7px; color: {MUTED};
        min-height: 26px; padding: 0 14px;
    }}
    #segmented[compact="true"] QPushButton {{ min-height: 18px; padding: 0 9px; font-size: 12px; }}
    #segmented QPushButton:hover {{ color: {TEXT}; }}
    #segmented QPushButton:checked {{ background: {PRIMARY}; color: {TEXT}; }}
    #segmented QPushButton:disabled {{ color: #55637F; }}
    #segmented QPushButton:checked:disabled {{ background: #1B2D55; color: {MUTED}; }}

    QLineEdit, QSpinBox, QComboBox {{
        background: {CANVAS}; border: 1px solid {BORDER}; border-radius: 8px;
        padding: 0 10px; min-height: 32px; selection-background-color: {PRIMARY};
    }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {PRIMARY_HOVER}; }}
    QLineEdit[numeric="true"], QSpinBox {{ font-family: "{mono}"; }}
    QLineEdit[invalid="true"] {{ border-color: {DANGER_TEXT}; }}
    QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ color: #55637F; }}
    QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
    QComboBox::drop-down {{ border: none; width: 26px; }}
    QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}
    QComboBox QAbstractItemView {{
        background: {SURFACE}; border: 1px solid {BORDER}; outline: none; padding: 4px;
        selection-background-color: {PRIMARY};
    }}
    QCheckBox {{ color: {MUTED}; font-size: 12px; spacing: 7px; }}
    QCheckBox::indicator {{
        width: 14px; height: 14px; border: 1px solid #33446D; border-radius: 4px; background: {CANVAS};
    }}
    QCheckBox::indicator:checked {{ background: {PRIMARY}; image: url("{check}"); }}

    QSlider {{ min-height: 26px; }}
    QSlider::groove:horizontal {{ height: 6px; border-radius: 3px; background: {BORDER}; }}
    QSlider::handle:horizontal {{
        width: 18px; height: 18px; margin: -6px 0; border-radius: 9px; background: {TEXT};
    }}
    QSlider::handle:horizontal:disabled {{ background: #55637F; }}

    QPlainTextEdit {{
        background: {CANVAS}; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px;
        font-family: "{mono}"; font-size: 12px; selection-background-color: {PRIMARY};
    }}

    QTableWidget {{ background: transparent; border: none; outline: none; }}
    QTableWidget::item {{ border: none; border-bottom: 1px solid {BORDER}; padding: 0 8px; }}
    QTableWidget::item:selected {{ background: {NAV_ACTIVE}; color: {TEXT}; }}
    QHeaderView {{ background: transparent; }}
    QHeaderView::section {{
        background: transparent; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
        padding: 6px 8px; font-size: 12px; font-weight: 600;
    }}

    QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
    QScrollBar::handle {{ background: #26345A; border-radius: 4px; margin: 2px; min-height: 28px; min-width: 28px; }}
    QScrollBar::handle:hover {{ background: #33446D; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    """
