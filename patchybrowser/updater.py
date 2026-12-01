"""Lightweight GitHub Releases update checker and one-click Windows installer downloader."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import QUrl

from . import __version__
from .theme import apply_windows_titlebar_theme, is_os_dark_mode


GITHUB_REPO = "honkamies/PatchDeck"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"


@dataclass
class ReleaseInfo:
    tag: str
    version: str
    name: str
    notes: str
    html_url: str
    installer_url: str = ""
    installer_name: str = ""


def parse_version(version_str: str) -> Tuple[int, ...]:
    """Parse semantic version strings like 'v0.2.1' or '0.3.0' into integer tuples."""
    cleaned = version_str.strip().lstrip("vV")
    nums = [int(n) for n in re.findall(r"\d+", cleaned)]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest: str, current: str = __version__) -> bool:
    a = parse_version(latest)
    b = parse_version(current)
    max_len = max(len(a), len(b))
    a_pad = a + (0,) * (max_len - len(a))
    b_pad = b + (0,) * (max_len - len(b))
    return a_pad > b_pad


def fetch_latest_release(timeout: float = 6.0) -> ReleaseInfo:
    req = urllib.request.Request(
        LATEST_RELEASE_API,
        headers={
            "User-Agent": f"PatchDeck/{__version__}",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    tag = str(data.get("tag_name", "")).strip()
    version = tag.lstrip("vV")
    name = str(data.get("name", "") or f"PatchDeck {tag}")
    notes = str(data.get("body", "") or "")
    html_url = str(data.get("html_url", "") or RELEASES_PAGE_URL)

    installer_url = ""
    installer_name = ""
    for asset in data.get("assets", []) or []:
        aname = str(asset.get("name", ""))
        url = str(asset.get("browser_download_url", ""))
        if aname.lower().endswith(".exe") and "setup" in aname.lower():
            installer_url = url
            installer_name = aname
            break

    return ReleaseInfo(
        tag=tag,
        version=version,
        name=name,
        notes=notes,
        html_url=html_url,
        installer_url=installer_url,
        installer_name=installer_name,
    )


class UpdateCheckThread(QThread):
    """Runs GitHub latest-release check off the UI thread."""

    update_available = Signal(object)  # ReleaseInfo
    up_to_date = Signal(str)           # current version
    check_failed = Signal(str)         # error message

    def __init__(self, current_version: str = __version__, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._current = current_version

    def run(self) -> None:
        try:
            info = fetch_latest_release()
            if info.version and is_newer_version(info.version, self._current):
                self.update_available.emit(info)
            else:
                self.up_to_date.emit(self._current)
        except Exception as exc:
            self.check_failed.emit(str(exc))


class _DownloadThread(QThread):
    progress = Signal(int, int)  # downloaded_bytes, total_bytes
    finished_ok = Signal(str)    # local file path
    failed = Signal(str)

    def __init__(self, url: str, dest_path: str, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._url = url
        self._dest_path = dest_path
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            req = urllib.request.Request(
                self._url,
                headers={"User-Agent": f"PatchDeck/{__version__}"},
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                total = int(resp.headers.get("Content-Length", "0") or 0)
                downloaded = 0
                with open(self._dest_path, "wb") as out:
                    while True:
                        if self._cancelled:
                            return
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out.write(chunk)
                        downloaded += len(chunk)
                        self.progress.emit(downloaded, total)
            if not self._cancelled:
                self.finished_ok.emit(self._dest_path)
        except Exception as exc:
            if not self._cancelled:
                self.failed.emit(str(exc))


class UpdateDialog(QDialog):
    """Shows release notes and supports 1-click download & install on Windows."""

    install_started = Signal()

    def __init__(self, release: ReleaseInfo, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._release = release
        self._dl_thread: Optional[_DownloadThread] = None

        self.setWindowTitle(f"Update Available — {release.name}")
        self.resize(520, 380)
        apply_windows_titlebar_theme(self, is_os_dark_mode())

        layout = QVBoxLayout(self)
        title = QLabel(f"<b>{release.name}</b> is available! (You have v{__version__})")
        title.setWordWrap(True)
        layout.addWidget(title)

        notes_box = QTextBrowser(self)
        notes_box.setOpenExternalLinks(True)
        if release.notes.strip():
            notes_box.setMarkdown(release.notes)
        else:
            notes_box.setPlainText(f"New release {release.tag} is ready on GitHub.")
        layout.addWidget(notes_box, 1)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        self.status_lbl = QLabel("")
        self.status_lbl.setVisible(False)
        layout.addWidget(self.status_lbl)

        btn_row = QHBoxLayout()
        self.btn_page = QPushButton("Open Release Page")
        self.btn_page.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self._release.html_url))
        )
        btn_row.addWidget(self.btn_page)
        btn_row.addStretch(1)

        self.btn_later = QPushButton("Later")
        self.btn_later.clicked.connect(self._on_cancel)
        btn_row.addWidget(self.btn_later)

        self.btn_install = QPushButton("Download && Install")
        self.btn_install.setObjectName("primaryButton")
        if not (sys.platform == "win32" and release.installer_url):
            self.btn_install.setVisible(False)
        self.btn_install.clicked.connect(self._start_download)
        btn_row.addWidget(self.btn_install)

        layout.addLayout(btn_row)

    def _start_download(self) -> None:
        self.btn_install.setEnabled(False)
        self.btn_later.setText("Cancel")
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self.status_lbl.setVisible(True)
        self.status_lbl.setText(f"Downloading {self._release.installer_name}...")

        dest = Path(tempfile.gettempdir()) / (self._release.installer_name or "PatchDeck-Windows-Setup.exe")
        self._dl_thread = _DownloadThread(self._release.installer_url, str(dest), self)
        self._dl_thread.progress.connect(self._on_progress)
        self._dl_thread.finished_ok.connect(self._on_download_done)
        self._dl_thread.failed.connect(self._on_download_failed)
        self._dl_thread.start()

    def _on_progress(self, downloaded: int, total: int) -> None:
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(downloaded)
            mb_done = downloaded / (1024 * 1024)
            mb_tot = total / (1024 * 1024)
            self.status_lbl.setText(f"Downloading... {mb_done:.1f} / {mb_tot:.1f} MB")

    def _on_download_done(self, file_path: str) -> None:
        self.status_lbl.setText("Launching installer...")
        try:
            subprocess.Popen(
                [file_path],
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                close_fds=True,
            )
            self.install_started.emit()
            self.accept()
        except OSError as exc:
            QMessageBox.warning(self, "Launch Failed", f"Downloaded installer but failed to start it:\n{exc}")
            self.btn_install.setEnabled(True)

    def _on_download_failed(self, err: str) -> None:
        self.progress_bar.setVisible(False)
        self.status_lbl.setText(f"Download failed: {err}")
        self.btn_install.setEnabled(True)
        self.btn_later.setText("Close")

    def _on_cancel(self) -> None:
        if self._dl_thread is not None and self._dl_thread.isRunning():
            self._dl_thread.cancel()
            self._dl_thread.wait(1000)
        self.reject()
