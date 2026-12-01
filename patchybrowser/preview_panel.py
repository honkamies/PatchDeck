"""Adobe Bridge-style right-hand Preview & Metadata panel + Spacebar Quick Look."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .theme import DARK_THEME, ThemeColors, apply_windows_titlebar_theme, is_os_dark_mode
from .thumbnails import MediaMetadata, ThumbnailManager


def format_file_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{num_bytes} B"


class PreviewCanvas(QWidget):
    """Paints a scaled preview image centered over a transparency checkerboard."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._image: Optional[QImage] = None
        self._message: str = "Select a file to preview"
        self._theme: ThemeColors = DARK_THEME
        self.setMinimumHeight(200)

    def set_theme(self, colors: ThemeColors) -> None:
        self._theme = colors
        self.update()

    def set_image(self, image: Optional[QImage], message: str = "") -> None:
        self._image = image if (image is not None and not image.isNull()) else None
        self._message = message
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = self.rect()
        painter.fillRect(rect, QColor(self._theme.bg_surface))

        if self._image is None:
            painter.setPen(QColor(self._theme.text_muted))
            painter.drawText(rect.adjusted(16, 16, -16, -16), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._message)
            painter.end()
            return

        pad = 12
        avail = rect.adjusted(pad, pad, -pad, -pad)
        if avail.width() <= 0 or avail.height() <= 0:
            painter.end()
            return

        scaled = self._image.scaled(
            avail.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = avail.x() + (avail.width() - scaled.width()) // 2
        y = avail.y() + (avail.height() - scaled.height()) // 2
        target = QRect(x, y, scaled.width(), scaled.height())

        # Subtle checkerboard behind transparent images
        if self._image.hasAlphaChannel():
            tile = 10
            c_a = QColor(self._theme.checker_a)
            c_b = QColor(self._theme.checker_b)
            painter.save()
            painter.setClipRect(target)
            for ty in range(target.top(), target.bottom() + 1, tile):
                row_idx = (ty - target.top()) // tile
                for tx in range(target.left(), target.right() + 1, tile):
                    col_idx = (tx - target.left()) // tile
                    painter.fillRect(tx, ty, tile, tile, c_a if (row_idx + col_idx) % 2 == 0 else c_b)
            painter.restore()

        painter.drawImage(target, scaled)
        painter.setPen(QColor(self._theme.border))
        painter.drawRect(target.adjusted(0, 0, -1, -1))
        painter.end()


class PreviewPanel(QFrame):
    """Bridge-style right inspector: large live preview, page controls, and metadata."""

    open_requested = Signal(list)
    pin_folder_requested = Signal(str)

    def __init__(self, thumb_mgr: ThumbnailManager, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("panelFrame")
        self._thumb_mgr = thumb_mgr
        self._current_path: str = ""
        self._selected_paths: List[str] = []
        self._target_folder: str = ""
        self._target_folder_pinned: bool = False
        self._page_index: int = 0
        self._page_count: int = 1

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Header
        header_row = QHBoxLayout()
        header_row.setContentsMargins(10, 6, 8, 6)
        self.header_label = QLabel("PREVIEW")
        self.header_label.setObjectName("sectionHeader")
        self.header_label.setContentsMargins(0, 0, 0, 0)
        header_row.addWidget(self.header_label)
        header_row.addStretch(1)

        self.btn_quick_look = QPushButton("Full Preview")
        self.btn_quick_look.setToolTip("Open larger preview (Space)")
        self.btn_quick_look.setEnabled(False)
        self.btn_quick_look.clicked.connect(self.open_quick_look)
        header_row.addWidget(self.btn_quick_look)
        layout.addLayout(header_row)

        # Preview canvas
        self.canvas = PreviewCanvas(self)
        layout.addWidget(self.canvas, 1)

        # Multi-page navigation bar (visible for multi-page PDF / TIFF)
        self.page_bar = QWidget(self)
        page_layout = QHBoxLayout(self.page_bar)
        page_layout.setContentsMargins(8, 4, 8, 4)
        self.btn_prev_page = QPushButton("◀")
        self.btn_prev_page.setFixedWidth(32)
        self.btn_prev_page.clicked.connect(self._prev_page)
        self.page_label = QLabel("Page 1 / 1")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_next_page = QPushButton("▶")
        self.btn_next_page.setFixedWidth(32)
        self.btn_next_page.clicked.connect(self._next_page)
        page_layout.addWidget(self.btn_prev_page)
        page_layout.addWidget(self.page_label, 1)
        page_layout.addWidget(self.btn_next_page)
        self.page_bar.setVisible(False)
        layout.addWidget(self.page_bar)

        # Metadata card
        self.meta_card = QFrame(self)
        self.meta_card.setObjectName("metaCard")
        meta_layout = QVBoxLayout(self.meta_card)
        meta_layout.setContentsMargins(10, 8, 10, 10)
        meta_layout.setSpacing(4)

        self.title_label = QLabel("No selection")
        self.title_label.setWordWrap(True)
        font = self.title_label.font()
        font.setBold(True)
        self.title_label.setFont(font)
        meta_layout.addWidget(self.title_label)

        self.meta_label = QLabel("")
        self.meta_label.setWordWrap(True)
        self.meta_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        meta_layout.addWidget(self.meta_label)

        self.btn_open = QPushButton("Open in Default Editor")
        self.btn_open.setObjectName("primaryButton")
        self.btn_open.setEnabled(False)
        self.btn_open.clicked.connect(lambda: self.open_requested.emit(self._selected_paths))
        meta_layout.addSpacing(6)
        meta_layout.addWidget(self.btn_open)

        self.btn_pin_folder = QPushButton("☆ Pin Folder to Favorites")
        self.btn_pin_folder.clicked.connect(
            lambda: self.pin_folder_requested.emit(self._target_folder) if self._target_folder else None
        )
        self.btn_pin_folder.setVisible(False)
        meta_layout.addWidget(self.btn_pin_folder)

        layout.addWidget(self.meta_card)

        self._thumb_mgr.preview_ready.connect(self._on_preview_ready)
        self._last_preview_image: Optional[QImage] = None
        self._default_editor_name = "Patchy"

    def set_theme(self, colors: ThemeColors) -> None:
        self.canvas.set_theme(colors)

    def set_default_editor_name(self, name: str) -> None:
        self._default_editor_name = name or "Default Editor"
        self._update_open_button()

    def _update_open_button(self) -> None:
        n = len(self._selected_paths)
        if n == 0:
            self.btn_open.setText(f"Open in {self._default_editor_name}")
            self.btn_open.setEnabled(False)
        elif n == 1:
            self.btn_open.setText(f"Open in {self._default_editor_name}")
            self.btn_open.setEnabled(True)
        else:
            self.btn_open.setText(f"Open {n} Files in {self._default_editor_name}")
            self.btn_open.setEnabled(True)

    def set_folder_context(self, folder_path: str, is_pinned: bool, is_selected_folder: bool = False) -> None:
        """Show folder info & Pin to Favorites button in the right panel when browsing folders."""
        self._target_folder = folder_path
        self._target_folder_pinned = is_pinned
        if not self._selected_paths and folder_path:
            p = Path(folder_path)
            self.title_label.setText(p.name or folder_path)
            kind = "Selected folder" if is_selected_folder else "Current folder"
            self.meta_label.setText(f"{kind}\n{folder_path}")
            self.canvas.set_image(None, f"📁  {p.name or folder_path}")
            self.btn_open.setVisible(False)
            self.btn_pin_folder.setVisible(True)
            self._update_pin_button()
        elif self._selected_paths:
            self.btn_open.setVisible(True)
            self.btn_pin_folder.setVisible(False)

    def _update_pin_button(self) -> None:
        if self._target_folder_pinned:
            self.btn_pin_folder.setText("★ Remove Folder from Favorites")
        else:
            self.btn_pin_folder.setText("☆ Pin Folder to Favorites")

    def set_selection(self, paths: List[str]) -> None:
        self._selected_paths = list(paths)
        self._update_open_button()

        if not paths:
            self._current_path = ""
            self._last_preview_image = None
            self.page_bar.setVisible(False)
            self.btn_quick_look.setEnabled(False)
            if self._target_folder:
                self.set_folder_context(self._target_folder, self._target_folder_pinned, False)
            else:
                self.title_label.setText("No selection")
                self.meta_label.setText("")
                self.canvas.set_image(None, "Select a file to preview")
                self.btn_open.setVisible(True)
                self.btn_pin_folder.setVisible(False)
            return

        self.btn_open.setVisible(True)
        self.btn_pin_folder.setVisible(False)

        primary = paths[-1]
        self._current_path = primary
        self._page_index = 0
        self._page_count = 1
        self.page_bar.setVisible(False)
        self.btn_quick_look.setEnabled(True)

        p = Path(primary)
        if len(paths) > 1:
            self.title_label.setText(f"{p.name}  (+{len(paths) - 1} more selected)")
        else:
            self.title_label.setText(p.name)

        # Show cached thumbnail immediately while full preview decodes
        cached = self._thumb_mgr.get_cached(primary)
        if cached is not None and not cached.isNull():
            self.canvas.set_image(cached)
        else:
            self.canvas.set_image(None, "Loading preview...")

        self._update_basic_metadata(primary)
        self._thumb_mgr.request_preview(primary, max_dim=1400, page_index=0)

    def _update_basic_metadata(self, path: str, meta: Optional[MediaMetadata] = None) -> None:
        try:
            st = os.stat(path)
            size_str = format_file_size(st.st_size)
            mtime_str = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
        except OSError:
            size_str = "?"
            mtime_str = "?"

        lines = []
        ext = Path(path).suffix.lstrip(".").upper()
        fmt = meta.format_label if (meta and meta.format_label) else ext
        if meta and meta.width and meta.height:
            unit = "pt" if ext == "PDF" else "px"
            lines.append(f"Dimensions: {meta.width} × {meta.height} {unit}")
        if fmt:
            mode_part = f" · {meta.color_mode}" if (meta and meta.color_mode) else ""
            lines.append(f"Format: {fmt}{mode_part}")
        if meta and meta.page_count > 1:
            lines.append(f"Pages: {meta.page_count}")
        if meta and meta.layer_count is not None:
            lines.append(f"Top-level layers: {meta.layer_count}")
        lines.append(f"Size: {size_str}")
        lines.append(f"Modified: {mtime_str}")
        self.meta_label.setText("\n".join(lines))

    def _on_preview_ready(self, path: str, page_index: int, image: QImage, meta: object) -> None:
        if path != self._current_path or page_index != self._page_index:
            return
        m = meta if isinstance(meta, MediaMetadata) else MediaMetadata()
        self._page_count = max(1, m.page_count)
        self._update_page_controls()
        self._update_basic_metadata(path, m)

        if not image.isNull():
            self._last_preview_image = image
            self.canvas.set_image(image)
        else:
            self._last_preview_image = None
            self.canvas.set_image(None, "Preview unavailable for this file")

    def _update_page_controls(self) -> None:
        multi = self._page_count > 1
        self.page_bar.setVisible(multi)
        if multi:
            self.page_label.setText(f"Page {self._page_index + 1} / {self._page_count}")
            self.btn_prev_page.setEnabled(self._page_index > 0)
            self.btn_next_page.setEnabled(self._page_index < self._page_count - 1)

    def _prev_page(self) -> None:
        if self._page_index > 0 and self._current_path:
            self._page_index -= 1
            self._update_page_controls()
            self._thumb_mgr.request_preview(self._current_path, max_dim=1400, page_index=self._page_index)

    def _next_page(self) -> None:
        if self._page_index < self._page_count - 1 and self._current_path:
            self._page_index += 1
            self._update_page_controls()
            self._thumb_mgr.request_preview(self._current_path, max_dim=1400, page_index=self._page_index)

    def open_quick_look(self) -> None:
        if not self._current_path:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Preview — {Path(self._current_path).name}")
        dlg.resize(980, 720)
        apply_windows_titlebar_theme(dlg, is_os_dark_mode())
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(0, 0, 0, 0)
        canvas = PreviewCanvas(dlg)
        canvas.set_theme(self.canvas._theme)
        canvas.set_image(self._last_preview_image, "Loading preview...")
        lay.addWidget(canvas, 1)
        dlg.exec()
