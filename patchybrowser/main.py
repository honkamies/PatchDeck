"""Application entry point for PatchDeck."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from .main_window import MainWindow


def _resolve_asset(name: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "patchybrowser" / "assets" / name
    return Path(__file__).resolve().parent / "assets" / name


def main() -> int:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PatchDeck.App")
        except Exception:
            pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("PatchDeck")
    app.setOrganizationName("PatchDeck")

    ico_path = _resolve_asset("patchdeck.ico")
    png_path = _resolve_asset("patchdeck.png")
    if ico_path.is_file():
        app.setWindowIcon(QIcon(str(ico_path)))
    elif png_path.is_file():
        app.setWindowIcon(QIcon(str(png_path)))

    win = MainWindow(app)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
