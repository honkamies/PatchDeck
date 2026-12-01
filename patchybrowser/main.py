"""Application entry point for PatchyBrowser."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from .main_window import MainWindow


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("PatchyBrowser")
    app.setOrganizationName("PatchyBrowser")

    win = MainWindow(app)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
