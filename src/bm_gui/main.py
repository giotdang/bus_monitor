"""Entry point: ``bus-monitor``."""

from __future__ import annotations

import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from bm_gui.main_window import MainWindow


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    window = MainWindow()
    window.show()
    QTimer.singleShot(0, window.show_startup_warning)  # a broken last file: say so, then go on
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
