"""Window layout: sidebar, header, attention banner, pages and console."""

from __future__ import annotations

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QStackedWidget, QVBoxLayout, QWidget

import theme
from controller import BenchController
from messages import message
from views.banner import AttentionBanner
from views.compare import CompareView
from views.config import ConfigView
from views.console import ConsoleDrawer
from views.dashboard import DashboardView
from views.header import Header
from views.manual import ManualView
from views.sessions import SessionsView
from views.sidebar import Sidebar
from views.widgets import confirm, scrollable


PREFERRED_SIZE = (1500, 900)
MINIMUM_SIZE = (1160, 620)  # A 1080p laptop at 150 % scaling has 1280 x 672 left
FRAME_HEIGHT = 40  # Title bar


class MainWindow(QMainWindow):
    """Puts the parts together. All state lives in the controller."""

    def __init__(self, controller: BenchController) -> None:
        super().__init__()
        self._controller = controller
        self.setWindowTitle("Team Penguins \u2014 Thruster Bench")
        self.setWindowIcon(theme.app_icon())
        self.setMinimumSize(*MINIMUM_SIZE)
        self._fit_to_screen()

        self._sidebar = Sidebar(controller)
        self._header = Header(controller)
        self._dashboard = DashboardView(controller)
        self._sessions = SessionsView(controller)
        self._pages = (
            self._dashboard,
            ManualView(controller),
            ConfigView(controller),
            self._sessions,
            CompareView(controller),
        )
        self._stack = QStackedWidget()
        for page in self._pages:
            scrolls = page is self._dashboard or isinstance(page, ManualView)  # The others scroll inside
            self._stack.addWidget(scrollable(page) if scrolls else page)

        content = QVBoxLayout()
        content.setContentsMargins(10, 8, 10, 8)
        content.setSpacing(8)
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

    def _fit_to_screen(self) -> None:
        """Preferred size, but never larger than the desktop without the taskbar."""
        room = self.screen().availableGeometry()
        self.resize(min(PREFERRED_SIZE[0], room.width() - 20), min(PREFERRED_SIZE[1], room.height() - FRAME_HEIGHT))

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
            issue = message("MOTOR ACTIVE", "closing sends STOP and disarms")
            if not confirm(self, "Close Thruster Bench", issue, "Stop motor and close app?", "Stop and close"):
                event.ignore()
                return
        self._controller.disconnect_link()
        self._sessions.finish_reports()
        event.accept()
