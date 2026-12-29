"""Entry point of the Team Penguins thruster bench app.

Setup and start (Windows, from the gui folder):
    py -3.10 -m venv .venv
    .venv\\Scripts\\python -m pip install -r requirements.txt
    .venv\\Scripts\\python main.py
"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import QApplication

import theme
from controller import BenchController
from views.main_window import MainWindow

APP_ID = "penguins.thrusterbench.gui.1"


def main() -> int:
    """Creates the application, the controller and the window, then runs until it is closed."""
    if sys.platform == "win32":
        # The taskbar groups and pins windows by this ID. Must be set before the first window exists.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    QLocale.setDefault(QLocale.c())  # Decimal points, whatever the Windows region is
    app = QApplication(sys.argv)
    app.setApplicationName("Thruster Bench")
    app.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    app.setWindowIcon(theme.app_icon())
    theme.apply(app)

    controller = BenchController()
    window = MainWindow(controller)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
