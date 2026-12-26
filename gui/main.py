"""Entry point of the Team Penguins thruster bench app.

Setup and start (Windows, from the gui folder):
    py -3.10 -m venv .venv
    .venv\\Scripts\\python -m pip install -r requirements.txt
    .venv\\Scripts\\python main.py
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

import theme
from controller import BenchController
from views.main_window import MainWindow


def main() -> int:
    """Creates the application, the controller and the window, then runs until it is closed."""
    QLocale.setDefault(QLocale.c())  # Decimal points, whatever the Windows region is
    app = QApplication(sys.argv)
    app.setApplicationName("Thruster Bench")
    app.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    app.setWindowIcon(QIcon(str(theme.ASSETS / "penguins_logo.png")))
    theme.apply(app)

    controller = BenchController()
    window = MainWindow(controller)
    window.resize(1440, 900)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
