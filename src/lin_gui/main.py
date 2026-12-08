"""Entry point: ``lin-monitor``."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from lin_gui.main_window import MainWindow


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
