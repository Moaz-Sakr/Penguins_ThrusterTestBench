"""Window layout: sidebar, header, attention banner, pages and console."""

from __future__ import annotations

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QMessageBox, QStackedWidget, QVBoxLayout, QWidget

from controller import BenchController
from views.banner import AttentionBanner
from views.config import ConfigView
from views.console import ConsoleDrawer
from views.dashboard import DashboardView
from views.header import Header
from views.manual import ManualView
from views.sessions import SessionsView
from views.sidebar import Sidebar
from views.widgets import scrollable


class MainWindow(QMainWindow):
    """Puts the parts together. All state lives in the controller."""

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self.setWindowTitle("Team Penguins \u2014 Thruster Bench")
        self.setMinimumSize(1240, 760)

        self._sidebar = Sidebar(controller)
        self._header = Header(controller)
        self._dashboard = DashboardView(controller)
        self._sessions = SessionsView(controller)
        self._pages = (self._dashboard, ManualView(controller), ConfigView(controller), self._sessions)
        self._stack = QStackedWidget()
        for page in self._pages:
            self._stack.addWidget(page if isinstance(page, ConfigView) else scrollable(page))

        content = QVBoxLayout()
        content.setContentsMargins(22, 16, 22, 14)
        content.setSpacing(12)
        content.addWidget(AttentionBanner(controller))
        content.addWidget(self._stack, 1)
        main = QVBoxLayout()
        main.setSpacing(0)
        main.addWidget(self._header)
        main.addLayout(content, 1)
        main.addWidget(ConsoleDrawer(controller))
        root = QWidget()
        root.setObjectName("page")
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._sidebar)
        layout.addLayout(main, 1)
        self.setCentralWidget(root)

        self._sidebar.page_selected.connect(self.show_page)
        self._sidebar.mock_toggled.connect(self._on_mock_toggled)
        self._dashboard.execution.show_run.connect(self._open_run)
        self.show_page(0)

    def show_page(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        self._sidebar.select_page(index)
        self._header.set_title(self._pages[index].title)

    def _open_run(self, path) -> None:
        self._sessions.open_run(path)
        self.show_page(self._pages.index(self._sessions))

    def _on_mock_toggled(self, enabled: bool) -> None:
        if enabled:
            self._controller.connect_simulator()
        else:
            self._controller.disconnect_link()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Asks before closing while the motor is active, and stops it first."""
        if self._controller.motor_active:
            answer = QMessageBox.question(
                self,
                "Motor active",
                "The motor is active. Stop it and close the app?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._controller.disconnect_link()
        event.accept()
