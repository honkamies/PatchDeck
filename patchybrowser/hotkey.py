"""Native Windows global hotkey (RegisterHotKey) to toggle PatchDeck from anywhere."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Optional

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal
from PySide6.QtWidgets import QApplication


WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_B = 0x42  # Ctrl+Alt+B


class _WinHotKeyFilter(QAbstractNativeEventFilter):
    def __init__(self, hotkey_id: int, callback):
        super().__init__()
        self._hotkey_id = hotkey_id
        self._callback = callback

    def nativeEventFilter(self, eventType, message):
        if sys.platform != "win32":
            return False, 0
        try:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == self._hotkey_id:
                self._callback()
                return True, 0
        except Exception:
            pass
        return False, 0


class GlobalHotkeyManager(QObject):
    """Registers Ctrl+Alt+B system-wide on Windows to summon/hide PatchDeck."""

    triggered = Signal()

    def __init__(self, app: QApplication, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._app = app
        self._hotkey_id = 0x5044  # 'PD'
        self._registered = False
        self._filter: Optional[_WinHotKeyFilter] = None

    @property
    def is_registered(self) -> bool:
        return self._registered

    @property
    def shortcut_label(self) -> str:
        return "Ctrl+Alt+B"

    def register(self) -> bool:
        if sys.platform != "win32" or self._registered:
            return self._registered
        try:
            ok = ctypes.windll.user32.RegisterHotKey(
                None,
                self._hotkey_id,
                MOD_CONTROL | MOD_ALT | MOD_NOREPEAT,
                VK_B,
            )
            if ok:
                self._filter = _WinHotKeyFilter(self._hotkey_id, self.triggered.emit)
                self._app.installNativeEventFilter(self._filter)
                self._registered = True
        except Exception:
            self._registered = False
        return self._registered

    def unregister(self) -> None:
        if sys.platform != "win32" or not self._registered:
            return
        try:
            if self._filter is not None:
                self._app.removeNativeEventFilter(self._filter)
                self._filter = None
            ctypes.windll.user32.UnregisterHotKey(None, self._hotkey_id)
        except Exception:
            pass
        self._registered = False
