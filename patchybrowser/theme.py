"""Windows OS Light/Dark theme detection, native DWM titlebar styling, and QSS."""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

if sys.platform == "win32":
    import winreg


@dataclass(frozen=True)
class ThemeColors:
    is_dark: bool
    bg_window: str
    bg_panel: str
    bg_surface: str
    bg_card: str
    bg_card_hover: str
    bg_card_selected: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_text: str
    badge_bg: str
    badge_text: str
    checker_a: str
    checker_b: str


DARK_THEME = ThemeColors(
    is_dark=True,
    bg_window="#1b1b1d",
    bg_panel="#222225",
    bg_surface="#18181a",
    bg_card="#27272b",
    bg_card_hover="#313137",
    bg_card_selected="#1f3b5c",
    border="#333338",
    border_strong="#45454d",
    text_primary="#ececef",
    text_secondary="#b5b5bd",
    text_muted="#82828c",
    accent="#3b82f6",
    accent_hover="#2563eb",
    accent_text="#ffffff",
    badge_bg="#34343b",
    badge_text="#d6d6de",
    checker_a="#2b2b30",
    checker_b="#232327",
)

LIGHT_THEME = ThemeColors(
    is_dark=False,
    bg_window="#f3f3f5",
    bg_panel="#ffffff",
    bg_surface="#eaecef",
    bg_card="#ffffff",
    bg_card_hover="#eef2f7",
    bg_card_selected="#d7e8ff",
    border="#d8dce2",
    border_strong="#b8bec8",
    text_primary="#1a1c20",
    text_secondary="#4c525d",
    text_muted="#737a86",
    accent="#2563eb",
    accent_hover="#1d4ed8",
    accent_text="#ffffff",
    badge_bg="#e4e7ec",
    badge_text="#374151",
    checker_a="#e4e6eb",
    checker_b="#f6f7f9",
)


def is_os_dark_mode(app: QApplication | None = None) -> bool:
    """Detect OS dark mode using Qt 6 styleHints with Windows registry fallback."""
    if app is not None:
        try:
            scheme = app.styleHints().colorScheme()
            if scheme == Qt.ColorScheme.Dark:
                return True
            if scheme == Qt.ColorScheme.Light:
                return False
        except Exception:
            pass

    if sys.platform == "win32":
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return int(val) == 0
        except OSError:
            pass

    return True


def get_theme_colors(app: QApplication | None = None) -> ThemeColors:
    return DARK_THEME if is_os_dark_mode(app) else LIGHT_THEME


def _to_colorref(c: QColor) -> int:
    """Convert QColor to Windows COLORREF (0x00BBGGRR)."""
    return c.red() | (c.green() << 8) | (c.blue() << 16)


def _is_light_color(c: QColor) -> bool:
    """Perceived luminance check to pick crisp dark or white titlebar text."""
    lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return lum > 175


def apply_windows_titlebar_theme(
    widget: QWidget,
    dark: bool,
    accent_hex: str = "",
) -> None:
    """Apply native Windows 10/11 titlebar theme and Windows 11 custom titlebar color."""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        dwmapi = ctypes.windll.dwmapi

        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win 10 20H1+ & Win 11), 19 = older Win 10
        dark_val = ctypes.c_int(1 if dark else 0)
        res = dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val))
        if res != 0:
            dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(dark_val), ctypes.sizeof(dark_val))

        # Windows 11 native titlebar background and text color:
        # 34 = DWMWA_BORDER_COLOR, 35 = DWMWA_CAPTION_COLOR, 36 = DWMWA_TEXT_COLOR
        DWMWA_COLOR_DEFAULT = 0xFFFFFFFF
        default_ref = ctypes.c_uint32(DWMWA_COLOR_DEFAULT)
        if accent_hex and accent_hex.lower() != "default":
            c = QColor(accent_hex)
            if c.isValid():
                cap_ref = ctypes.c_uint32(_to_colorref(c))
                dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap_ref), ctypes.sizeof(cap_ref))
                # Keep OS default outer 1px border so our painted left/right edges fade cleanly to normal
                dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(default_ref), ctypes.sizeof(default_ref))

                text_c = QColor("#18181b") if _is_light_color(c) else QColor("#ffffff")
                text_ref = ctypes.c_uint32(_to_colorref(text_c))
                dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text_ref), ctypes.sizeof(text_ref))
                return

        # Reset to Windows OS default caption / text / border
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(default_ref), ctypes.sizeof(default_ref))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(default_ref), ctypes.sizeof(default_ref))
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(default_ref), ctypes.sizeof(default_ref))
    except Exception:
        pass


def build_stylesheet(c: ThemeColors, topbar_accent: str = "") -> str:
    return f"""
    QMainWindow, QDialog {{
        background-color: {c.bg_window};
        color: {c.text_primary};
    }}
    QWidget {{
        color: {c.text_primary};
        font-family: "Segoe UI", system-ui, sans-serif;
        font-size: 9.5pt;
    }}
    QToolBar {{
        background-color: {c.bg_panel};
        border: none;
        border-bottom: 1px solid {c.border};
        spacing: 6px;
        padding: 4px 8px;
    }}
    QStatusBar {{
        background-color: {c.bg_panel};
        border-top: 1px solid {c.border};
        color: {c.text_secondary};
    }}
    QSplitter::handle {{
        background-color: {c.border};
    }}
    QSplitter::handle:horizontal {{
        width: 1px;
    }}
    QSplitter::handle:vertical {{
        height: 1px;
    }}
    QTreeView, QListWidget, QListView {{
        background-color: {c.bg_panel};
        border: none;
        outline: none;
        color: {c.text_primary};
    }}
    QListView#thumbnailGrid {{
        background-color: {c.bg_surface};
    }}
    QTreeView::item, QListWidget::item {{
        padding: 4px 6px;
        border-radius: 4px;
    }}
    QTreeView::item:hover, QListWidget::item:hover {{
        background-color: {c.bg_card_hover};
    }}
    QTreeView::item:selected, QListWidget::item:selected {{
        background-color: {c.bg_card_selected};
        color: {c.text_primary};
    }}
    QLineEdit, QComboBox {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border};
        border-radius: 5px;
        padding: 4px 8px;
        color: {c.text_primary};
        selection-background-color: {c.accent};
        selection-color: {c.accent_text};
    }}
    QLineEdit:focus, QComboBox:focus {{
        border-color: {c.accent};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 20px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {c.bg_panel};
        border: 1px solid {c.border_strong};
        selection-background-color: {c.bg_card_selected};
        selection-color: {c.text_primary};
    }}
    QPushButton, QToolButton {{
        background-color: {c.bg_card};
        border: 1px solid {c.border};
        border-radius: 5px;
        padding: 4px 10px;
        color: {c.text_primary};
    }}
    QPushButton:hover, QToolButton:hover {{
        background-color: {c.bg_card_hover};
        border-color: {c.border_strong};
    }}
    QPushButton:pressed, QToolButton:pressed {{
        background-color: {c.bg_card_selected};
    }}
    QPushButton:checked, QToolButton:checked {{
        background-color: {c.accent};
        border-color: {c.accent};
        color: {c.accent_text};
    }}
    QPushButton#primaryButton {{
        background-color: {c.accent};
        border-color: {c.accent};
        color: {c.accent_text};
        font-weight: 600;
    }}
    QPushButton#primaryButton:hover {{
        background-color: {c.accent_hover};
        border-color: {c.accent_hover};
    }}
    QMenu {{
        background-color: {c.bg_panel};
        border: 1px solid {c.border_strong};
        border-radius: 6px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 6px 24px 6px 12px;
        border-radius: 4px;
    }}
    QMenu::item:selected {{
        background-color: {c.bg_card_selected};
    }}
    QMenu::separator {{
        height: 1px;
        background-color: {c.border};
        margin: 4px 8px;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 0;
    }}
    QScrollBar::handle:vertical {{
        background: {c.border_strong};
        border-radius: 5px;
        min-height: 28px;
        margin: 2px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 10px;
        margin: 0;
    }}
    QScrollBar::handle:horizontal {{
        background: {c.border_strong};
        border-radius: 5px;
        min-width: 28px;
        margin: 2px;
    }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
        background: transparent;
        border: none;
    }}
    QLabel#sectionHeader {{
        color: {c.text_muted};
        font-size: 8.5pt;
        font-weight: 700;
        padding: 6px 8px 4px 8px;
    }}
    QFrame#panelFrame {{
        background-color: {c.bg_panel};
    }}
    QFrame#metaCard {{
        background-color: {c.bg_surface};
        border-top: 1px solid {c.border};
    }}
    QSlider::groove:horizontal {{
        height: 4px;
        background: {c.border};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        background: {c.accent};
        width: 12px;
        height: 12px;
        margin: -4px 0;
        border-radius: 6px;
    }}
    """


def apply_app_theme(app: QApplication, topbar_accent: str = "#e6a825") -> ThemeColors:
    colors = get_theme_colors(app)
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(colors.bg_window))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(colors.text_primary))
    pal.setColor(QPalette.ColorRole.Base, QColor(colors.bg_panel))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(colors.bg_surface))
    pal.setColor(QPalette.ColorRole.Text, QColor(colors.text_primary))
    pal.setColor(QPalette.ColorRole.Button, QColor(colors.bg_card))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(colors.text_primary))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(colors.accent))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(colors.accent_text))
    app.setPalette(pal)
    app.setStyleSheet(build_stylesheet(colors, topbar_accent=topbar_accent))
    return colors
