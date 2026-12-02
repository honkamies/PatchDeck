"""Adobe Bridge-style multi-select thumbnail grid with drag-and-drop and format badges."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import (
    QAbstractListModel,
    QMimeData,
    QModelIndex,
    QPoint,
    QRect,
    QSize,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from .metadata_store import COLOR_LABELS, FolderMetadataStore
from .theme import DARK_THEME, ThemeColors
from .thumbnails import FILTER_GROUPS, RAW_EXTS, SUPPORTED_EXTS, ThumbnailManager


PATH_ROLE = Qt.ItemDataRole.UserRole + 1
IS_DIR_ROLE = Qt.ItemDataRole.UserRole + 2
EXT_ROLE = Qt.ItemDataRole.UserRole + 3
SIZE_ROLE = Qt.ItemDataRole.UserRole + 4
MTIME_ROLE = Qt.ItemDataRole.UserRole + 5
RATING_ROLE = Qt.ItemDataRole.UserRole + 6
LABEL_ROLE = Qt.ItemDataRole.UserRole + 7


@dataclass
class GridItem:
    name: str
    path: str
    is_dir: bool
    ext: str
    size: int
    mtime: float
    rating: int = 0
    label: str = ""


class MediaListModel(QAbstractListModel):
    def __init__(self, thumb_mgr: ThumbnailManager, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._thumb_mgr = thumb_mgr
        self._items: List[GridItem] = []
        self._path_to_row: Dict[str, int] = {}
        self._thumb_mgr.thumbnail_ready.connect(self._on_thumbnail_ready)

    def set_items(self, items: List[GridItem]) -> None:
        self.beginResetModel()
        self._items = items
        self._path_to_row = {it.path: idx for idx, it in enumerate(items) if not it.is_dir}
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._items)

    def item_at(self, row: int) -> Optional[GridItem]:
        if 0 <= row < len(self._items):
            return self._items[row]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        it = self._items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return it.name
        if role == Qt.ItemDataRole.ToolTipRole:
            return it.path
        if role == PATH_ROLE:
            return it.path
        if role == IS_DIR_ROLE:
            return it.is_dir
        if role == EXT_ROLE:
            return it.ext
        if role == SIZE_ROLE:
            return it.size
        if role == MTIME_ROLE:
            return it.mtime
        if role == RATING_ROLE:
            return it.rating
        if role == LABEL_ROLE:
            return it.label
        return None

    def refresh_tags(self, meta_store: FolderMetadataStore) -> None:
        if not self._items:
            return
        for it in self._items:
            if not it.is_dir:
                tag = meta_store.get(it.path)
                it.rating = tag.rating
                it.label = tag.label
        self.dataChanged.emit(
            self.index(0, 0),
            self.index(len(self._items) - 1, 0),
            [RATING_ROLE, LABEL_ROLE],
        )

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        base = super().flags(index)
        if not index.isValid():
            return base
        it = self._items[index.row()]
        if not it.is_dir:
            return base | Qt.ItemFlag.ItemIsDragEnabled
        return base

    def mimeTypes(self) -> List[str]:
        return ["text/uri-list"]

    def mimeData(self, indexes: List[QModelIndex]) -> QMimeData:
        mime = QMimeData()
        urls: List[QUrl] = []
        seen: set[str] = set()
        for idx in indexes:
            it = self.item_at(idx.row())
            if it and not it.is_dir and it.path not in seen:
                seen.add(it.path)
                urls.append(QUrl.fromLocalFile(it.path))
        mime.setUrls(urls)
        return mime

    def _on_thumbnail_ready(self, path: str, image: QImage) -> None:
        row = self._path_to_row.get(path)
        if row is not None and 0 <= row < len(self._items):
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DecorationRole])


def _badge_color_for_ext(ext: str, theme: ThemeColors) -> tuple[QColor, QColor]:
    e = ext.upper()
    if e in ("PSD", "PSB"):
        return QColor("#1d4ed8"), QColor("#ffffff")
    if e == "PDF":
        return QColor("#dc2626"), QColor("#ffffff")
    if e in ("TIF", "TIFF"):
        return QColor("#7c3aed"), QColor("#ffffff")
    if e == "SVG":
        return QColor("#0d9488"), QColor("#ffffff")
    if e in ("KRA", "ORA"):
        return QColor("#c2410c"), QColor("#ffffff")
    if f".{e.lower()}" in RAW_EXTS:
        return QColor("#059669"), QColor("#ffffff")
    return QColor(theme.badge_bg), QColor(theme.badge_text)


class ThumbnailDelegate(QStyledItemDelegate):
    """Draws Adobe Bridge-style cards with lazy thumbnail decoding & format badges."""

    def __init__(self, thumb_mgr: ThumbnailManager, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._thumb_mgr = thumb_mgr
        self._thumb_size = 160
        self._theme: ThemeColors = DARK_THEME
        self._folder_color: QColor = QColor("#efd077")

    def set_thumb_size(self, size: int) -> None:
        self._thumb_size = max(84, min(320, size))

    def set_theme(self, colors: ThemeColors) -> None:
        self._theme = colors

    def set_folder_color(self, hex_color: str) -> None:
        c = QColor(hex_color)
        if c.isValid():
            self._folder_color = c

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(self._thumb_size + 24, self._thumb_size + 44)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = option.rect.adjusted(5, 5, -5, -5)
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        # Card background
        if is_selected:
            bg = QColor(self._theme.bg_card_selected)
            border = QColor(self._theme.accent)
        elif is_hovered:
            bg = QColor(self._theme.bg_card_hover)
            border = QColor(self._theme.border_strong)
        else:
            bg = QColor(self._theme.bg_card)
            border = QColor(self._theme.border)

        painter.setPen(QPen(border, 1.5 if is_selected else 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 7, 7)

        name = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        path = str(index.data(PATH_ROLE) or "")
        is_dir = bool(index.data(IS_DIR_ROLE))
        ext = str(index.data(EXT_ROLE) or "").lstrip(".").upper()
        rating = int(index.data(RATING_ROLE) or 0)
        label = str(index.data(LABEL_ROLE) or "")

        label_h = 26
        img_box = QRect(
            rect.x() + 8,
            rect.y() + 8,
            rect.width() - 16,
            rect.height() - label_h - 12,
        )

        if is_dir:
            self._draw_folder_icon(painter, img_box)
        else:
            self._draw_media_thumbnail(painter, img_box, path, ext)
            if rating > 0:
                self._draw_rating_badge(painter, img_box, rating)

        # Color label accent strip along bottom edge of card
        if not is_dir and label in COLOR_LABELS:
            _, hex_color = COLOR_LABELS[label]
            bar_rect = QRect(rect.x() + 6, rect.bottom() - 4, rect.width() - 12, 3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(hex_color))
            painter.drawRoundedRect(bar_rect, 1.5, 1.5)

        # Filename label
        text_rect = QRect(rect.x() + 6, rect.bottom() - label_h - 2, rect.width() - 12, label_h - 4)
        painter.setPen(QColor(self._theme.text_primary))
        fm = QFontMetrics(painter.font())
        elided = fm.elidedText(name, Qt.TextElideMode.ElideMiddle, text_rect.width())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, elided)

        painter.restore()

    def _draw_rating_badge(self, painter: QPainter, box: QRect, rating: int) -> None:
        stars = "★" * rating
        star_font = QFont(painter.font())
        star_font.setPointSizeF(8.5)
        painter.setFont(star_font)
        fm = QFontMetrics(star_font)
        tw = fm.horizontalAdvance(stars) + 10
        th = fm.height() + 2
        pill = QRect(box.left() + 2, box.bottom() - th - 2, tw, th)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 170))
        painter.drawRoundedRect(pill, 4, 4)
        painter.setPen(QColor("#facc15"))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, stars)

    def _draw_folder_icon(self, painter: QPainter, box: QRect) -> None:
        side = min(box.width(), box.height(), 84)
        cx = box.x() + (box.width() - side) // 2
        cy = box.y() + (box.height() - side) // 2 + 4

        tab_rect = QRect(cx, cy - int(side * 0.14), int(side * 0.44), int(side * 0.22))
        body_rect = QRect(cx, cy, side, int(side * 0.72))

        folder_fill = QColor(self._folder_color)
        folder_tab = folder_fill.darker(114)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(folder_tab)
        painter.drawRoundedRect(tab_rect, 4, 4)
        painter.setBrush(folder_fill)
        painter.drawRoundedRect(body_rect, 6, 6)

    def _draw_media_thumbnail(self, painter: QPainter, box: QRect, path: str, ext: str) -> None:
        qimg = self._thumb_mgr.get_cached(path)
        if qimg is None:
            # Trigger async decode (cache at 256px so resizing up stays sharp)
            self._thumb_mgr.request_thumbnail(path, max_dim=256)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self._theme.bg_surface))
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(QColor(self._theme.text_muted))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, ext or "...")
        elif qimg.isNull():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self._theme.bg_surface))
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(QColor(self._theme.text_muted))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, ext or "FILE")
        else:
            scaled = qimg.scaled(
                box.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            tx = box.x() + (box.width() - scaled.width()) // 2
            ty = box.y() + (box.height() - scaled.height()) // 2
            target = QRect(tx, ty, scaled.width(), scaled.height())

            if qimg.hasAlphaChannel():
                tile = 7
                c_a = QColor(self._theme.checker_a)
                c_b = QColor(self._theme.checker_b)
                painter.save()
                painter.setClipRect(target)
                for py in range(target.top(), target.bottom() + 1, tile):
                    r_i = (py - target.top()) // tile
                    for px in range(target.left(), target.right() + 1, tile):
                        c_i = (px - target.left()) // tile
                        painter.fillRect(px, py, tile, tile, c_a if (r_i + c_i) % 2 == 0 else c_b)
                painter.restore()

            painter.drawImage(target, scaled)

        # Format badge pill in top-right corner
        if ext:
            badge_bg, badge_fg = _badge_color_for_ext(ext, self._theme)
            badge_font = QFont(painter.font())
            badge_font.setPointSizeF(7.5)
            badge_font.setBold(True)
            painter.setFont(badge_font)
            fm = QFontMetrics(badge_font)
            tw = fm.horizontalAdvance(ext) + 10
            th = fm.height() + 4
            badge_rect = QRect(box.right() - tw - 2, box.top() + 2, tw, th)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(badge_bg)
            painter.drawRoundedRect(badge_rect, 4, 4)
            painter.setPen(badge_fg)
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, ext)


class ThumbnailGridView(QListView):
    """Multi-select icon grid with keyboard shortcuts, drag-out, and context menu."""

    folder_activated = Signal(str)
    files_activated = Signal(list)
    selection_files_changed = Signal(list)
    quick_look_requested = Signal()
    go_up_requested = Signal()
    context_menu_requested = Signal(QPoint)
    rating_requested = Signal(int)
    label_requested = Signal(str)
    rename_requested = Signal()
    copy_files_requested = Signal()
    cut_files_requested = Signal()
    paste_files_requested = Signal()

    def __init__(self, thumb_mgr: ThumbnailManager, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("thumbnailGrid")
        self._model = MediaListModel(thumb_mgr, self)
        self._delegate = ThumbnailDelegate(thumb_mgr, self)

        self.setModel(self._model)
        self.setItemDelegate(self._delegate)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setWrapping(True)
        self.setSpacing(6)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self.doubleClicked.connect(self._on_double_click)
        self.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.customContextMenuRequested.connect(self._on_context_menu)

    def set_theme(self, colors: ThemeColors) -> None:
        self._delegate.set_theme(colors)
        self.viewport().update()

    def set_folder_color(self, hex_color: str) -> None:
        self._delegate.set_folder_color(hex_color)
        self.viewport().update()

    def set_thumb_size(self, size: int) -> None:
        self._delegate.set_thumb_size(size)
        self.setGridSize(QSize(size + 28, size + 48))
        self.doItemsLayout()
        self.viewport().update()

    def load_items(self, items: List[GridItem]) -> None:
        self._model.set_items(items)
        self.selection_files_changed.emit([])

    def selected_items(self) -> List[GridItem]:
        items: List[GridItem] = []
        for idx in self.selectionModel().selectedIndexes():
            it = self._model.item_at(idx.row())
            if it is not None:
                items.append(it)
        return items

    def selected_file_paths(self) -> List[str]:
        return [it.path for it in self.selected_items() if not it.is_dir]

    def _on_double_click(self, index: QModelIndex) -> None:
        it = self._model.item_at(index.row())
        if it is None:
            return
        if it.is_dir:
            self.folder_activated.emit(it.path)
            return
        # If multiple files are selected and one of them is double-clicked, open all selected!
        selected = self.selected_file_paths()
        if it.path in selected and len(selected) > 1:
            self.files_activated.emit(selected)
        else:
            self.files_activated.emit([it.path])

    def _on_selection_changed(self, *_args) -> None:
        self.selection_files_changed.emit(self.selected_file_paths())

    def _on_context_menu(self, pos: QPoint) -> None:
        idx = self.indexAt(pos)
        if idx.isValid() and not self.selectionModel().isSelected(idx):
            self.selectionModel().select(
                idx,
                self.selectionModel().SelectionFlag.ClearAndSelect,
            )
        self.context_menu_requested.emit(self.viewport().mapToGlobal(pos))

    def refresh_tags(self, meta_store: FolderMetadataStore) -> None:
        self._model.refresh_tags(meta_store)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            items = self.selected_items()
            if len(items) == 1 and items[0].is_dir:
                self.folder_activated.emit(items[0].path)
                return
            files = [it.path for it in items if not it.is_dir]
            if files:
                self.files_activated.emit(files)
                return
        elif key == Qt.Key.Key_Space:
            if self.selected_file_paths():
                self.quick_look_requested.emit()
                return
        elif key == Qt.Key.Key_Backspace:
            self.go_up_requested.emit()
            return
        elif key == Qt.Key.Key_F2:
            if self.selected_file_paths():
                self.rename_requested.emit()
                return
        elif mods == Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_C:
            if self.selected_file_paths():
                self.copy_files_requested.emit()
                return
        elif mods == Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_X:
            if self.selected_file_paths():
                self.cut_files_requested.emit()
                return
        elif mods == Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_V:
            self.paste_files_requested.emit()
            return
        elif mods in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier):
            if Qt.Key.Key_0 <= key <= Qt.Key.Key_5 and self.selected_file_paths():
                self.rating_requested.emit(int(key - Qt.Key.Key_0))
                return
            label_keys = {
                Qt.Key.Key_6: "red",
                Qt.Key.Key_7: "yellow",
                Qt.Key.Key_8: "green",
                Qt.Key.Key_9: "blue",
            }
            if key in label_keys and self.selected_file_paths():
                self.label_requested.emit(label_keys[key])
                return
        super().keyPressEvent(event)


def scan_folder(
    folder: str,
    file_filter: str = "all",
    search_text: str = "",
    sort_by: str = "name",
    sort_desc: bool = False,
    meta_store: Optional[FolderMetadataStore] = None,
    min_rating: int = 0,
    label_filter: str = "",
) -> List[GridItem]:
    """Scan folder for subfolders + supported media files matching filters."""
    allowed_exts = FILTER_GROUPS.get(file_filter, SUPPORTED_EXTS) or SUPPORTED_EXTS
    needle = search_text.strip().lower()
    dirs: List[GridItem] = []
    files: List[GridItem] = []

    try:
        with os.scandir(folder) as it:
            for entry in it:
                name = entry.name
                if name.startswith("."):
                    continue
                if needle and needle not in name.lower():
                    continue
                try:
                    is_dir = entry.is_dir()
                    st = entry.stat()
                except OSError:
                    continue

                if is_dir:
                    if min_rating == 0 and not label_filter:
                        dirs.append(
                            GridItem(
                                name=name,
                                path=entry.path,
                                is_dir=True,
                                ext="",
                                size=0,
                                mtime=st.st_mtime,
                            )
                        )
                else:
                    ext = Path(name).suffix.lower()
                    if ext in allowed_exts:
                        tag = meta_store.get(entry.path) if meta_store is not None else None
                        rating = tag.rating if tag else 0
                        label = tag.label if tag else ""
                        if min_rating > 0 and rating < min_rating:
                            continue
                        if label_filter == "__any__" and not label:
                            continue
                        if label_filter and label_filter != "__any__" and label != label_filter:
                            continue
                        files.append(
                            GridItem(
                                name=name,
                                path=entry.path,
                                is_dir=False,
                                ext=ext,
                                size=st.st_size,
                                mtime=st.st_mtime,
                                rating=rating,
                                label=label,
                            )
                        )
    except OSError:
        return []

    dirs.sort(key=lambda d: d.name.lower())

    if sort_by == "modified":
        files.sort(key=lambda f: f.mtime, reverse=sort_desc)
    elif sort_by == "size":
        files.sort(key=lambda f: f.size, reverse=sort_desc)
    elif sort_by == "type":
        files.sort(key=lambda f: (f.ext, f.name.lower()), reverse=sort_desc)
    elif sort_by == "rating":
        files.sort(key=lambda f: (f.rating, f.name.lower()), reverse=not sort_desc)
    else:
        files.sort(key=lambda f: f.name.lower(), reverse=sort_desc)

    return dirs + files
