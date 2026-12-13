"""Main Adobe Bridge-style 3-pane window for PatchyBrowser."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QByteArray, QDir, QEvent, QMimeData, QModelIndex, QObject, QPoint, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QActionGroup, QColor, QGuiApplication, QLinearGradient, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFileSystemModel,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSlider,
    QSplitter,
    QStatusBar,
    QToolBar,
    QToolButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .batch_rename import BatchRenameDialog
from .config import (
    APP_WORKING_NAME,
    DEFAULT_FOLDER_COLOR,
    DEFAULT_TOPBAR_COLOR,
    LOCAL_CACHE_DIR_NAME,
    AppConfig,
    EditorEntry,
    launch_in_editor,
    load_config,
    reveal_in_explorer,
    save_config,
)
from .editors_dialog import EditorsDialog
from .grid_view import ThumbnailGridView, scan_folder
from .hotkey import GlobalHotkeyManager
from .metadata_store import COLOR_LABELS, FolderMetadataStore
from .preview_panel import PreviewPanel
from .theme import ThemeColors, apply_app_theme, apply_windows_titlebar_theme
from .thumbnails import ThumbnailManager, clear_folder_cache
from .updater import ReleaseInfo, UpdateCheckThread, UpdateDialog


class _AccentEdgeContainer(QWidget):
    """Wraps toolbar + workspace and paints left/right borders fading from titlebar accent into window bg."""

    BORDER_W = 3

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._accent_hex: str = DEFAULT_TOPBAR_COLOR
        self._bg_hex: str = "#1b1b1d"
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(self.BORDER_W, 0, self.BORDER_W, 0)
        self._layout.setSpacing(0)

    def set_colors(self, accent_hex: str, bg_hex: str) -> None:
        self._accent_hex = accent_hex
        self._bg_hex = bg_hex
        enabled = bool(accent_hex and accent_hex.lower() != "default" and QColor(accent_hex).isValid())
        m = self.BORDER_W if enabled else 0
        self._layout.setContentsMargins(m, 0, m, 0)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        bg = QColor(self._bg_hex)
        painter.fillRect(self.rect(), bg)

        if self._accent_hex and self._accent_hex.lower() != "default":
            accent = QColor(self._accent_hex)
            if accent.isValid():
                w = self.width()
                h = self.height()
                fade_h = max(180, int(h * 0.48))
                grad = QLinearGradient(0, 0, 0, fade_h)
                grad.setColorAt(0.0, accent)
                grad.setColorAt(0.65, QColor(accent.red(), accent.green(), accent.blue(), 80))
                grad.setColorAt(1.0, bg)
                bw = self.BORDER_W
                painter.fillRect(0, 0, bw, h, grad)
                painter.fillRect(w - bw, 0, bw, h, grad)
        painter.end()


class MainWindow(QMainWindow):
    def __init__(self, app: QApplication):
        super().__init__()
        self._app = app
        self._config: AppConfig = load_config()
        self._thumb_mgr = ThumbnailManager(cache_mode=self._config.cache_mode, parent=self)
        self._meta_store = FolderMetadataStore(cache_mode=self._config.cache_mode)
        self._hotkey = GlobalHotkeyManager(app, self)
        self._hotkey.triggered.connect(self._toggle_window_visibility)

        self._history: List[str] = []
        self._history_idx: int = -1
        self._current_folder: str = ""
        self._syncing_tree: bool = False
        self._clipboard_files: List[str] = []
        self._clipboard_mode: str = ""  # "copy" or "move"
        self._update_thread: Optional[UpdateCheckThread] = None
        self._available_release: Optional[ReleaseInfo] = None
        self._update_pulse_state: bool = False
        self._update_pulse_timer = QTimer(self)
        self._update_pulse_timer.setInterval(750)
        self._update_pulse_timer.timeout.connect(self._tick_update_pulse)

        self.setWindowTitle(APP_WORKING_NAME)
        self.resize(1320, 820)

        self._root_container = _AccentEdgeContainer(self)
        self.setCentralWidget(self._root_container)

        self._build_toolbar()
        self._build_body()
        self._build_statusbar()

        # Restore persisted UI state
        self._restore_state()
        self._app.installEventFilter(self)
        self._hotkey.register()
        if self._hotkey.is_registered:
            self.hotkey_hint.setText(f"Hotkey: {self._hotkey.shortcut_label}")

        # Apply initial Windows OS theme & hook live OS theme switching
        self._apply_theme()
        try:
            self._app.styleHints().colorSchemeChanged.connect(lambda _scheme: self._apply_theme())
        except Exception:
            pass

        # Navigate to starting folder
        if self._config.remember_last_folder and self._config.last_folder and Path(self._config.last_folder).is_dir():
            start = self._config.last_folder
        else:
            pics = Path.home() / "Pictures"
            start = str(pics) if pics.is_dir() else str(Path.home())
        self.navigate_to(start, push_history=True)

        if self._config.check_updates_on_startup:
            QTimer.singleShot(1500, lambda: self._check_for_updates(manual=False))

    # ------------------------------------------------------------------ UI setup

    def _build_toolbar(self) -> None:
        tb = QToolBar("Navigation", self._root_container)
        tb.setMovable(False)
        self._root_container._layout.addWidget(tb)

        self.btn_back = QPushButton("◀")
        self.btn_back.setFixedWidth(30)
        self.btn_back.setToolTip("Back (Mouse Back / Alt+Left)")
        self.btn_back.clicked.connect(self._go_back)

        self.btn_forward = QPushButton("▶")
        self.btn_forward.setFixedWidth(30)
        self.btn_forward.setToolTip("Forward (Mouse Forward / Alt+Right)")
        self.btn_forward.clicked.connect(self._go_forward)

        self.btn_up = QPushButton("▲")
        self.btn_up.setFixedWidth(30)
        self.btn_up.setToolTip("Parent Folder (Backspace)")
        self.btn_up.clicked.connect(self._go_up)

        self.btn_refresh = QPushButton("↻")
        self.btn_refresh.setFixedWidth(30)
        self.btn_refresh.setToolTip("Refresh (F5)")
        self.btn_refresh.clicked.connect(self._refresh_current_folder)

        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Enter folder path...")
        self.path_edit.returnPressed.connect(self._on_path_entered)

        self.btn_fav = QPushButton("☆")
        self.btn_fav.setFixedWidth(32)
        self.btn_fav.setToolTip("Pin / Unpin current folder to Favorites")
        self.btn_fav.clicked.connect(self._toggle_current_favorite)

        tb.addWidget(self.btn_back)
        tb.addWidget(self.btn_forward)
        tb.addWidget(self.btn_up)
        tb.addWidget(self.btn_refresh)
        tb.addWidget(self.path_edit)
        tb.addWidget(self.btn_fav)
        tb.addSeparator()

        # Default editor picker + Manage Editors
        tb.addWidget(QLabel(" Default: "))
        self.default_editor_combo = QComboBox()
        self.default_editor_combo.setMinimumWidth(135)
        self.default_editor_combo.setToolTip("Default program used on double-click or Enter")
        self.default_editor_combo.currentIndexChanged.connect(self._on_default_editor_changed)
        tb.addWidget(self.default_editor_combo)

        self.btn_editors = QPushButton("Editors...")
        self.btn_editors.setToolTip("Add, edit, or remove external editors")
        self.btn_editors.clicked.connect(self._open_editors_dialog)
        tb.addWidget(self.btn_editors)

        # Settings menu button (Remember Last Folder, Folder Color, Thumbnail Cache)
        self.btn_settings = QToolButton()
        self.btn_settings.setText("Settings")
        self.btn_settings.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_settings.setToolTip("Startup folder, folder color, and thumbnail cache settings")
        settings_menu = QMenu(self.btn_settings)

        self.act_remember_folder = QAction("Remember Last Folder on Startup", self)
        self.act_remember_folder.setCheckable(True)
        self.act_remember_folder.setChecked(self._config.remember_last_folder)
        self.act_remember_folder.toggled.connect(self._on_toggle_remember_folder)
        settings_menu.addAction(self.act_remember_folder)
        settings_menu.addSeparator()

        act_topbar_color = QAction("Title Bar Color...", self)
        act_topbar_color.triggered.connect(self._choose_topbar_color)
        settings_menu.addAction(act_topbar_color)

        act_reset_topbar = QAction("Reset Title Bar Color (Orange)", self)
        act_reset_topbar.triggered.connect(self._reset_topbar_color)
        settings_menu.addAction(act_reset_topbar)

        act_os_topbar = QAction("Use Windows Default Title Bar", self)
        act_os_topbar.triggered.connect(self._use_os_topbar_color)
        settings_menu.addAction(act_os_topbar)
        settings_menu.addSeparator()

        act_folder_color = QAction("Folder Color...", self)
        act_folder_color.triggered.connect(self._choose_folder_color)
        settings_menu.addAction(act_folder_color)

        act_reset_color = QAction("Reset Folder Color", self)
        act_reset_color.triggered.connect(self._reset_folder_color)
        settings_menu.addAction(act_reset_color)
        settings_menu.addSeparator()

        cache_menu = settings_menu.addMenu("Thumbnail Cache")
        cache_group = QActionGroup(self)
        cache_group.setExclusive(True)

        self.act_cache_folder = QAction(f"Store in Each Folder ({LOCAL_CACHE_DIR_NAME})", self)
        self.act_cache_folder.setCheckable(True)
        self.act_cache_folder.setChecked(self._config.cache_mode == "folder")
        self.act_cache_folder.triggered.connect(lambda: self._set_cache_mode("folder"))

        self.act_cache_appdata = QAction("Central AppData Cache Only", self)
        self.act_cache_appdata.setCheckable(True)
        self.act_cache_appdata.setChecked(self._config.cache_mode == "appdata")
        self.act_cache_appdata.triggered.connect(lambda: self._set_cache_mode("appdata"))

        cache_group.addAction(self.act_cache_folder)
        cache_group.addAction(self.act_cache_appdata)
        cache_menu.addAction(self.act_cache_folder)
        cache_menu.addAction(self.act_cache_appdata)
        cache_menu.addSeparator()

        act_clear_folder_cache = QAction("Clear This Folder's Cache", self)
        act_clear_folder_cache.triggered.connect(self._clear_current_folder_cache)
        cache_menu.addAction(act_clear_folder_cache)

        settings_menu.addSeparator()
        self.act_auto_update = QAction("Check for Updates on Startup", self)
        self.act_auto_update.setCheckable(True)
        self.act_auto_update.setChecked(self._config.check_updates_on_startup)
        self.act_auto_update.toggled.connect(self._on_toggle_auto_update)
        settings_menu.addAction(self.act_auto_update)

        act_check_updates = QAction(f"Check for Updates... (v{__version__})", self)
        act_check_updates.triggered.connect(lambda: self._check_for_updates(manual=True))
        settings_menu.addAction(act_check_updates)

        self.btn_settings.setMenu(settings_menu)
        tb.addWidget(self.btn_settings)

        # Appears automatically in toolbar when a newer GitHub release is detected
        self.btn_update = QPushButton("Update Available")
        self.btn_update.setObjectName("primaryButton")
        self.btn_update.setVisible(False)
        self.btn_update.clicked.connect(self._open_update_dialog)
        tb.addWidget(self.btn_update)
        tb.addSeparator()

        # Preview & Always on Top toggles
        self.btn_toggle_preview = QPushButton("Preview")
        self.btn_toggle_preview.setCheckable(True)
        self.btn_toggle_preview.setChecked(self._config.show_preview)
        self.btn_toggle_preview.toggled.connect(self._on_toggle_preview)
        tb.addWidget(self.btn_toggle_preview)

        self.btn_pin_top = QPushButton("On Top")
        self.btn_pin_top.setCheckable(True)
        self.btn_pin_top.setToolTip("Keep PatchyBrowser floating above Patchy")
        self.btn_pin_top.toggled.connect(self._on_toggle_always_on_top)
        tb.addWidget(self.btn_pin_top)

        # F5 refresh & Alt+Left / Alt+Right navigation shortcuts
        refresh_act = QAction(self)
        refresh_act.setShortcut("F5")
        refresh_act.triggered.connect(self._refresh_current_folder)
        self.addAction(refresh_act)

        back_act = QAction(self)
        back_act.setShortcut("Alt+Left")
        back_act.triggered.connect(self._go_back)
        self.addAction(back_act)

        fwd_act = QAction(self)
        fwd_act.setShortcut("Alt+Right")
        fwd_act.triggered.connect(self._go_forward)
        self.addAction(fwd_act)

    def _build_body(self) -> None:
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal, self._root_container)
        self._root_container._layout.addWidget(self.main_splitter, 1)

        # ---- Left pane: Favorites + Folder Tree ----
        left_pane = QFrame(self)
        left_pane.setObjectName("panelFrame")
        left_pane.setMinimumWidth(220)
        left_layout = QVBoxLayout(left_pane)
        left_layout.setContentsMargins(4, 4, 4, 4)
        left_layout.setSpacing(4)

        left_splitter = QSplitter(Qt.Orientation.Vertical, left_pane)

        fav_box = QWidget()
        fav_lay = QVBoxLayout(fav_box)
        fav_lay.setContentsMargins(0, 0, 0, 0)
        fav_lay.setSpacing(2)
        fav_hdr = QLabel("FAVORITES")
        fav_hdr.setObjectName("sectionHeader")
        fav_lay.addWidget(fav_hdr)
        self.fav_list = QListWidget()
        self.fav_list.itemClicked.connect(self._on_favorite_clicked)
        self.fav_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.fav_list.customContextMenuRequested.connect(self._on_favorite_context_menu)
        fav_lay.addWidget(self.fav_list, 1)

        tree_box = QWidget()
        tree_lay = QVBoxLayout(tree_box)
        tree_lay.setContentsMargins(0, 0, 0, 0)
        tree_lay.setSpacing(2)
        tree_hdr = QLabel("FOLDERS")
        tree_hdr.setObjectName("sectionHeader")
        tree_lay.addWidget(tree_hdr)

        self.fs_model = QFileSystemModel(self)
        self.fs_model.setFilter(QDir.Filter.AllDirs | QDir.Filter.NoDotAndDotDot | QDir.Filter.Drives)
        self.fs_model.setRootPath("")

        self.folder_tree = QTreeView()
        self.folder_tree.setModel(self.fs_model)
        self.folder_tree.setHeaderHidden(True)
        for col in (1, 2, 3):
            self.folder_tree.hideColumn(col)
        self.folder_tree.header().setStretchLastSection(False)
        self.folder_tree.header().setSectionResizeMode(0, self.folder_tree.header().ResizeMode.ResizeToContents)
        self.folder_tree.setAnimated(False)
        self.folder_tree.setIndentation(16)
        self.folder_tree.clicked.connect(self._on_tree_clicked)
        self.folder_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.folder_tree.customContextMenuRequested.connect(self._on_tree_context_menu)
        tree_lay.addWidget(self.folder_tree, 1)

        left_splitter.addWidget(fav_box)
        left_splitter.addWidget(tree_box)
        left_splitter.setSizes([150, 500])
        left_layout.addWidget(left_splitter)

        # ---- Center pane: Filter Bar + Thumbnail Grid ----
        center_pane = QWidget(self)
        center_pane.setMinimumWidth(420)
        center_layout = QVBoxLayout(center_pane)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(0)

        filter_bar = QFrame(center_pane)
        filter_bar.setObjectName("panelFrame")
        fb_lay = QHBoxLayout(filter_bar)
        fb_lay.setContentsMargins(8, 6, 8, 6)
        fb_lay.setSpacing(6)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter by filename...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMaximumWidth(240)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._refresh_current_folder)
        self.search_edit.textChanged.connect(lambda _: self._search_timer.start())
        fb_lay.addWidget(self.search_edit)

        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self._filter_buttons: dict[str, QPushButton] = {}
        for key, label in [
            ("all", "All"),
            ("images", "Images"),
            ("raw", "RAW"),
            ("psd", "PSD"),
            ("tiff", "TIF"),
            ("pdf", "PDF"),
            ("layered", "Layered"),
        ]:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked, k=key: self._set_file_filter(k))
            self.filter_group.addButton(btn)
            self._filter_buttons[key] = btn
            fb_lay.addWidget(btn)

        fb_lay.addStretch(1)

        self.rating_filter_combo = QComboBox()
        self.rating_filter_combo.addItem("Any ★", 0)
        self.rating_filter_combo.addItem("1+ ★", 1)
        self.rating_filter_combo.addItem("2+ ★", 2)
        self.rating_filter_combo.addItem("3+ ★", 3)
        self.rating_filter_combo.addItem("4+ ★", 4)
        self.rating_filter_combo.addItem("5 ★", 5)
        self.rating_filter_combo.setToolTip("Filter by minimum star rating (keys 0–5)")
        self.rating_filter_combo.currentIndexChanged.connect(self._refresh_current_folder)
        fb_lay.addWidget(self.rating_filter_combo)

        self.label_filter_combo = QComboBox()
        self.label_filter_combo.addItem("All Labels", "")
        self.label_filter_combo.addItem("Any Label", "__any__")
        for key, (disp, _hex) in COLOR_LABELS.items():
            self.label_filter_combo.addItem(disp, key)
        self.label_filter_combo.setToolTip("Filter by color label (keys 6–9)")
        self.label_filter_combo.currentIndexChanged.connect(self._refresh_current_folder)
        fb_lay.addWidget(self.label_filter_combo)

        fb_lay.addWidget(QLabel("Sort:"))
        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Name", "name")
        self.sort_combo.addItem("Modified", "modified")
        self.sort_combo.addItem("Size", "size")
        self.sort_combo.addItem("Type", "type")
        self.sort_combo.addItem("Rating", "rating")
        self.sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        fb_lay.addWidget(self.sort_combo)

        self.btn_sort_dir = QPushButton("↑")
        self.btn_sort_dir.setFixedWidth(28)
        self.btn_sort_dir.setToolTip("Toggle ascending / descending sort")
        self.btn_sort_dir.clicked.connect(self._toggle_sort_dir)
        fb_lay.addWidget(self.btn_sort_dir)

        center_layout.addWidget(filter_bar)

        self.grid = ThumbnailGridView(self._thumb_mgr, center_pane)
        self.grid.folder_activated.connect(lambda p: self.navigate_to(p, push_history=True))
        self.grid.files_activated.connect(self._open_files_in_default_editor)
        self.grid.selection_files_changed.connect(self._on_selection_changed)
        self.grid.quick_look_requested.connect(self._on_quick_look)
        self.grid.go_up_requested.connect(self._go_up)
        self.grid.context_menu_requested.connect(self._show_grid_context_menu)
        self.grid.rating_requested.connect(self._apply_rating_to_selected)
        self.grid.label_requested.connect(self._apply_label_to_selected)
        self.grid.rename_requested.connect(self._open_batch_rename)
        self.grid.copy_files_requested.connect(lambda: self._stage_clipboard("copy"))
        self.grid.cut_files_requested.connect(lambda: self._stage_clipboard("move"))
        self.grid.paste_files_requested.connect(self._paste_into_current_folder)
        center_layout.addWidget(self.grid, 1)

        # ---- Right pane: Preview & Metadata ----
        self.preview_panel = PreviewPanel(self._thumb_mgr, self)
        self.preview_panel.setMinimumWidth(260)
        self.preview_panel.open_requested.connect(self._open_files_in_default_editor)
        self.preview_panel.pin_folder_requested.connect(self._toggle_favorite_path)

        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.addWidget(left_pane)
        self.main_splitter.addWidget(center_pane)
        self.main_splitter.addWidget(self.preview_panel)
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setStretchFactor(2, 0)

    def _build_statusbar(self) -> None:
        sb = QStatusBar(self)
        self.setStatusBar(sb)

        self.status_info = QLabel("Ready")
        sb.addWidget(self.status_info, 1)

        # Eye-catching pulsing Update Available pill button in the status bar (never clipped!)
        self.btn_update_status = QPushButton("  !  Update Available  ")
        self.btn_update_status.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update_status.setVisible(False)
        self.btn_update_status.clicked.connect(self._open_update_dialog)
        sb.addPermanentWidget(self.btn_update_status)

        self.hotkey_hint = QLabel("")
        self.hotkey_hint.setToolTip("Press Ctrl+Alt+B anywhere to show or hide PatchDeck")
        sb.addPermanentWidget(self.hotkey_hint)
        sb.addPermanentWidget(QLabel("  |  Thumbnail Size: "))
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(96, 300)
        self.size_slider.setSingleStep(16)
        self.size_slider.setFixedWidth(140)
        self.size_slider.valueChanged.connect(self._on_thumb_size_changed)
        sb.addPermanentWidget(self.size_slider)

    # ------------------------------------------------------------------ State & Theme

    def _restore_state(self) -> None:
        if self._config.window_geometry:
            try:
                self.restoreGeometry(QByteArray.fromBase64(self._config.window_geometry.encode("ascii")))
            except Exception:
                pass

        self.size_slider.setValue(self._config.thumb_size)
        self.grid.set_thumb_size(self._config.thumb_size)
        self.grid.set_folder_color(self._config.folder_color)

        filt = self._config.file_filter
        if filt in self._filter_buttons:
            self._filter_buttons[filt].setChecked(True)
        else:
            self._filter_buttons["all"].setChecked(True)

        idx = self.sort_combo.findData(self._config.sort_by)
        if idx >= 0:
            self.sort_combo.setCurrentIndex(idx)
        self.btn_sort_dir.setText("↓" if self._config.sort_desc else "↑")

        self.preview_panel.setVisible(self._config.show_preview)
        self.btn_toggle_preview.setChecked(self._config.show_preview)

        if self._config.splitter_sizes and len(self._config.splitter_sizes) == 3:
            left_w, center_w, right_w = self._config.splitter_sizes
            left_w = max(240, left_w)
            center_w = max(420, center_w)
            right_w = max(280, right_w)
            self.main_splitter.setSizes([left_w, center_w, right_w])
        else:
            self.main_splitter.setSizes([270, 720, 330])

        self._refresh_favorites_list()
        self._refresh_editors_ui()

        if self._config.always_on_top:
            self.btn_pin_top.setChecked(True)

    def _apply_theme(self) -> None:
        accent = self._config.topbar_accent_color
        colors: ThemeColors = apply_app_theme(self._app, topbar_accent=accent)
        apply_windows_titlebar_theme(self, colors.is_dark, accent_hex=accent)
        self._root_container.set_colors(accent, colors.bg_window)
        self.grid.set_theme(colors)
        self.preview_panel.set_theme(colors)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Re-apply DWM titlebar/border theme once HWND is guaranteed created
        accent = self._config.topbar_accent_color
        colors = apply_app_theme(self._app, topbar_accent=accent)
        apply_windows_titlebar_theme(self, colors.is_dark, accent_hex=accent)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and isinstance(event, QMouseEvent)
            and QApplication.activeModalWidget() is None
            and isinstance(watched, QWidget)
            and watched.window() is self
        ):
            btn = event.button()
            if btn == Qt.MouseButton.BackButton:
                self._go_back()
                return True
            if btn == Qt.MouseButton.ForwardButton:
                self._go_forward()
                return True
        return super().eventFilter(watched, event)

    def closeEvent(self, event) -> None:
        self._app.removeEventFilter(self)
        self._update_pulse_timer.stop()
        self._hotkey.unregister()
        self._config.last_folder = self._current_folder
        self._config.thumb_size = self.size_slider.value()
        self._config.show_preview = self.btn_toggle_preview.isChecked()
        self._config.always_on_top = self.btn_pin_top.isChecked()
        self._config.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
        self._config.splitter_sizes = self.main_splitter.sizes()
        save_config(self._config)
        super().closeEvent(event)

    # ------------------------------------------------------------------ Navigation

    def navigate_to(self, folder: str, push_history: bool = True) -> None:
        p = Path(folder)
        if not p.is_dir():
            return
        resolved = str(p.resolve())

        if push_history:
            if self._history_idx < len(self._history) - 1:
                self._history = self._history[: self._history_idx + 1]
            if not self._history or self._history[-1].lower() != resolved.lower():
                self._history.append(resolved)
                self._history_idx = len(self._history) - 1

        self._current_folder = resolved
        if self._config.remember_last_folder and self._config.last_folder != resolved:
            self._config.last_folder = resolved
            save_config(self._config)
        self.path_edit.setText(resolved)
        self.setWindowTitle(f"{p.name or resolved} — {APP_WORKING_NAME}")
        self._update_nav_buttons()
        self._update_favorite_star()
        self._sync_tree_to_folder(resolved)
        self._refresh_current_folder()

    def _refresh_current_folder(self) -> None:
        if not self._current_folder:
            return
        self._thumb_mgr.reset_folder()
        self._meta_store.load_folder(self._current_folder)
        items = scan_folder(
            self._current_folder,
            file_filter=self._config.file_filter,
            search_text=self.search_edit.text(),
            sort_by=self._config.sort_by,
            sort_desc=self._config.sort_desc,
            meta_store=self._meta_store,
            min_rating=int(self.rating_filter_combo.currentData() or 0),
            label_filter=str(self.label_filter_combo.currentData() or ""),
        )
        self.grid.load_items(items)
        self.preview_panel.set_selection([])
        self.preview_panel.set_folder_context(
            self._current_folder,
            self._is_favorite(self._current_folder),
            is_selected_folder=False,
        )
        dir_count = sum(1 for it in items if it.is_dir)
        file_count = len(items) - dir_count
        self._update_status_bar(file_count, dir_count, 0)

    def _update_status_bar(self, file_count: int, dir_count: int, selected_count: int) -> None:
        parts = []
        if dir_count:
            parts.append(f"{dir_count} folder{'s' if dir_count != 1 else ''}")
        parts.append(f"{file_count} item{'s' if file_count != 1 else ''}")
        if selected_count:
            parts.append(f"{selected_count} selected")
        self.status_info.setText("  ·  ".join(parts))

    def _update_nav_buttons(self) -> None:
        self.btn_back.setEnabled(self._history_idx > 0)
        self.btn_forward.setEnabled(0 <= self._history_idx < len(self._history) - 1)
        p = Path(self._current_folder)
        self.btn_up.setEnabled(p.parent != p)

    def _go_back(self) -> None:
        if self._history_idx > 0:
            self._history_idx -= 1
            self.navigate_to(self._history[self._history_idx], push_history=False)

    def _go_forward(self) -> None:
        if self._history_idx < len(self._history) - 1:
            self._history_idx += 1
            self.navigate_to(self._history[self._history_idx], push_history=False)

    def _go_up(self) -> None:
        if not self._current_folder:
            return
        p = Path(self._current_folder)
        if p.parent != p:
            self.navigate_to(str(p.parent), push_history=True)

    def _on_path_entered(self) -> None:
        target = self.path_edit.text().strip().strip('"')
        if Path(target).is_dir():
            self.navigate_to(target, push_history=True)
        else:
            QMessageBox.warning(self, "Folder Not Found", f"Folder does not exist:\n{target}")
            self.path_edit.setText(self._current_folder)

    def _sync_tree_to_folder(self, folder: str) -> None:
        self._syncing_tree = True
        try:
            idx = self.fs_model.index(folder)
            if idx.isValid():
                self.folder_tree.setCurrentIndex(idx)
                self.folder_tree.scrollTo(idx)
                self.folder_tree.expand(idx)
        finally:
            self._syncing_tree = False

    def _on_tree_clicked(self, index: QModelIndex) -> None:
        if self._syncing_tree:
            return
        path = self.fs_model.filePath(index)
        if path and Path(path).is_dir():
            self.navigate_to(path, push_history=True)

    def _on_tree_context_menu(self, pos: QPoint) -> None:
        idx = self.folder_tree.indexAt(pos)
        if not idx.isValid():
            return
        path = self.fs_model.filePath(idx)
        if not path or not Path(path).is_dir():
            return
        menu = QMenu(self)
        act_open = menu.addAction("Open Folder")
        is_fav = self._is_favorite(path)
        act_pin = menu.addAction("Remove from Favorites" if is_fav else "Pin to Favorites")
        act_exp = menu.addAction("Show in File Explorer")
        chosen = menu.exec(self.folder_tree.viewport().mapToGlobal(pos))
        if chosen == act_open:
            self.navigate_to(path, push_history=True)
        elif chosen == act_pin:
            self._toggle_favorite_path(path)
        elif chosen == act_exp:
            reveal_in_explorer(path)

    # ------------------------------------------------------------------ Favorites

    def _is_favorite(self, folder_path: str) -> bool:
        if not folder_path:
            return False
        target = os.path.normcase(os.path.abspath(folder_path))
        return any(os.path.normcase(os.path.abspath(f)) == target for f in self._config.favorites)

    def _refresh_favorites_list(self) -> None:
        self.fav_list.clear()
        for fav in self._config.favorites:
            p = Path(fav)
            label = p.name or fav
            item = QListWidgetItem(f"★  {label}")
            item.setData(Qt.ItemDataRole.UserRole, fav)
            item.setToolTip(fav)
            self.fav_list.addItem(item)
        self._update_favorite_star()
        self._sync_preview_folder_context()

    def _update_favorite_star(self) -> None:
        self.btn_fav.setText("★" if self._is_favorite(self._current_folder) else "☆")

    def _toggle_favorite_path(self, folder_path: str) -> None:
        if not folder_path:
            return
        target = os.path.normcase(os.path.abspath(folder_path))
        if self._is_favorite(folder_path):
            self._config.favorites = [
                f for f in self._config.favorites if os.path.normcase(os.path.abspath(f)) != target
            ]
            self.status_info.setText(f"Removed {Path(folder_path).name or folder_path} from Favorites")
        else:
            self._config.favorites.append(folder_path)
            self.status_info.setText(f"Pinned {Path(folder_path).name or folder_path} to Favorites")
        save_config(self._config)
        self._refresh_favorites_list()

    def _toggle_current_favorite(self) -> None:
        self._toggle_favorite_path(self._current_folder)

    def _sync_preview_folder_context(self) -> None:
        selected_items = self.grid.selected_items()
        selected_files = [it.path for it in selected_items if not it.is_dir]
        if selected_files:
            return
        selected_dirs = [it.path for it in selected_items if it.is_dir]
        if len(selected_dirs) == 1:
            folder = selected_dirs[0]
            self.preview_panel.set_folder_context(folder, self._is_favorite(folder), is_selected_folder=True)
        elif self._current_folder:
            self.preview_panel.set_folder_context(
                self._current_folder, self._is_favorite(self._current_folder), is_selected_folder=False
            )

    def _on_favorite_clicked(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.ItemDataRole.UserRole)
        if path and Path(path).is_dir():
            self.navigate_to(path, push_history=True)

    def _on_favorite_context_menu(self, pos: QPoint) -> None:
        item = self.fav_list.itemAt(pos)
        if not item:
            return
        menu = QMenu(self)
        act_remove = menu.addAction("Remove from Favorites")
        chosen = menu.exec(self.fav_list.mapToGlobal(pos))
        if chosen == act_remove:
            path = item.data(Qt.ItemDataRole.UserRole)
            self._config.favorites = [f for f in self._config.favorites if f != path]
            save_config(self._config)
            self._refresh_favorites_list()

    # ------------------------------------------------------------------ Filters & Layout

    def _set_file_filter(self, key: str) -> None:
        self._config.file_filter = key
        self._refresh_current_folder()

    def _on_sort_changed(self) -> None:
        self._config.sort_by = str(self.sort_combo.currentData() or "name")
        self._refresh_current_folder()

    def _toggle_sort_dir(self) -> None:
        self._config.sort_desc = not self._config.sort_desc
        self.btn_sort_dir.setText("↓" if self._config.sort_desc else "↑")
        self._refresh_current_folder()

    def _on_thumb_size_changed(self, value: int) -> None:
        self.grid.set_thumb_size(value)

    def _on_toggle_preview(self, checked: bool) -> None:
        self.preview_panel.setVisible(checked)

    def _on_toggle_always_on_top(self, checked: bool) -> None:
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, checked)
        self.show()
        self._apply_theme()

    def _on_selection_changed(self, files: List[str]) -> None:
        self.preview_panel.set_selection(files)
        if not files:
            self._sync_preview_folder_context()
        total = self.grid.model().rowCount()
        # Count folders vs files quickly
        dir_count = sum(
            1 for r in range(total)
            if self.grid._model.item_at(r) and self.grid._model.item_at(r).is_dir
        )
        self._update_status_bar(total - dir_count, dir_count, len(files))

    def _on_quick_look(self) -> None:
        self.preview_panel.open_quick_look()

    def _set_cache_mode(self, mode: str) -> None:
        self._config.cache_mode = mode
        save_config(self._config)
        self._thumb_mgr.set_cache_mode(mode)
        self._meta_store.set_cache_mode(mode)
        label = f"Per-folder ({LOCAL_CACHE_DIR_NAME})" if mode == "folder" else "Central AppData"
        self.status_info.setText(f"Thumbnail cache mode: {label}")

    def _on_toggle_remember_folder(self, checked: bool) -> None:
        self._config.remember_last_folder = checked
        if checked and self._current_folder:
            self._config.last_folder = self._current_folder
        save_config(self._config)

    def _on_toggle_auto_update(self, checked: bool) -> None:
        self._config.check_updates_on_startup = checked
        save_config(self._config)

    def _check_for_updates(self, manual: bool = False) -> None:
        if self._update_thread is not None and self._update_thread.isRunning():
            return
        if manual:
            self.status_info.setText("Checking for updates...")
        thread = UpdateCheckThread(current_version=__version__, parent=self)
        thread.update_available.connect(lambda rel: self._on_update_found(rel, manual))
        thread.up_to_date.connect(lambda ver: self._on_up_to_date(ver, manual))
        thread.check_failed.connect(lambda err: self._on_update_error(err, manual))
        thread.finished.connect(thread.deleteLater)
        self._update_thread = thread
        thread.start()

    def _tick_update_pulse(self) -> None:
        if not self._available_release:
            self._update_pulse_timer.stop()
            return
        self._update_pulse_state = not self._update_pulse_state
        tag = self._available_release.tag
        if self._update_pulse_state:
            bg, border, fg = "#f59e0b", "#fbbf24", "#111827"
            prefix = "● !"
        else:
            bg, border, fg = "#d97706", "#f59e0b", "#ffffff"
            prefix = "○ !"
        style = (
            f"QPushButton {{ background-color: {bg}; color: {fg}; "
            f"border: 1px solid {border}; border-radius: 5px; "
            f"font-weight: 700; padding: 2px 10px; }}"
            f"QPushButton:hover {{ background-color: #fbbf24; color: #111827; }}"
        )
        self.btn_update_status.setText(f"{prefix}  Update {tag} Available — Click to Install")
        self.btn_update_status.setStyleSheet(style)
        self.btn_update.setText(f"! Update {tag}")
        self.btn_update.setStyleSheet(style)

    def _on_update_found(self, release: ReleaseInfo, manual: bool) -> None:
        self._available_release = release
        self.btn_update.setToolTip(f"{release.name} is available — click to download & install")
        self.btn_update.setVisible(True)
        self.btn_update_status.setToolTip(f"{release.name} is available — click to download & install")
        self.btn_update_status.setVisible(True)
        self._update_pulse_state = False
        self._tick_update_pulse()
        self._update_pulse_timer.start()
        self.status_info.setText(f"Update available: {release.name}")
        if manual:
            self._open_update_dialog()

    def _on_up_to_date(self, version: str, manual: bool) -> None:
        if manual:
            self.status_info.setText(f"PatchDeck v{version} is up to date")
            QMessageBox.information(
                self,
                "Up to Date",
                f"You're running the latest version of {APP_WORKING_NAME} (v{version}).",
            )

    def _on_update_error(self, err: str, manual: bool) -> None:
        if manual:
            self.status_info.setText("Update check failed")
            QMessageBox.warning(
                self,
                "Update Check Failed",
                f"Could not check GitHub for updates:\n{err}",
            )

    def _open_update_dialog(self) -> None:
        if self._available_release is None:
            return
        dlg = UpdateDialog(self._available_release, self)
        dlg.install_started.connect(self.close)
        dlg.exec()

    def _choose_topbar_color(self) -> None:
        cur = self._config.topbar_accent_color
        initial = QColor(DEFAULT_TOPBAR_COLOR if cur == "default" else cur)
        chosen = QColorDialog.getColor(initial, self, "Choose Title Bar Color")
        if chosen.isValid():
            hex_color = chosen.name()
            self._config.topbar_accent_color = hex_color
            save_config(self._config)
            self._apply_theme()
            self.status_info.setText(f"Title bar color set to {hex_color}")

    def _reset_topbar_color(self) -> None:
        self._config.topbar_accent_color = DEFAULT_TOPBAR_COLOR
        save_config(self._config)
        self._apply_theme()
        self.status_info.setText("Title bar color reset to default orange")

    def _use_os_topbar_color(self) -> None:
        self._config.topbar_accent_color = "default"
        save_config(self._config)
        self._apply_theme()
        self.status_info.setText("Title bar set to Windows OS default")

    def _choose_folder_color(self) -> None:
        initial = QColor(self._config.folder_color)
        chosen = QColorDialog.getColor(initial, self, "Choose Folder Icon Color")
        if chosen.isValid():
            hex_color = chosen.name()
            self._config.folder_color = hex_color
            save_config(self._config)
            self.grid.set_folder_color(hex_color)
            self.status_info.setText(f"Folder color set to {hex_color}")

    def _reset_folder_color(self) -> None:
        self._config.folder_color = DEFAULT_FOLDER_COLOR
        save_config(self._config)
        self.grid.set_folder_color(DEFAULT_FOLDER_COLOR)
        self.status_info.setText("Folder color reset to default")

    def _toggle_window_visibility(self) -> None:
        if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
            self.showMinimized()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def _apply_rating_to_selected(self, rating: int) -> None:
        files = self.grid.selected_file_paths()
        if not files:
            return
        self._meta_store.set_rating(files, rating)
        self.grid.refresh_tags(self._meta_store)
        msg = f"Set {rating}★ on {len(files)} file(s)" if rating > 0 else f"Cleared rating on {len(files)} file(s)"
        self.status_info.setText(msg)

    def _apply_label_to_selected(self, label: str) -> None:
        files = self.grid.selected_file_paths()
        if not files:
            return
        # Toggle off if every selected file already has this label
        if label and all(self._meta_store.get(f).label == label for f in files):
            label = ""
        self._meta_store.set_label(files, label)
        self.grid.refresh_tags(self._meta_store)
        if label in COLOR_LABELS:
            self.status_info.setText(f"Labeled {len(files)} file(s) {COLOR_LABELS[label][0]}")
        else:
            self.status_info.setText(f"Cleared color label on {len(files)} file(s)")

    def _open_batch_rename(self) -> None:
        files = self.grid.selected_file_paths()
        if not files:
            return
        dlg = BatchRenameDialog(files, self)
        if dlg.exec() == BatchRenameDialog.DialogCode.Accepted and dlg.renamed_pairs:
            for old_name, new_name in dlg.renamed_pairs:
                self._meta_store.rename_entry(old_name, new_name)
            self._thumb_mgr.clear_memory_cache()
            self._refresh_current_folder()
            self.status_info.setText(f"Renamed {len(dlg.renamed_pairs)} file(s)")

    # ------------------------------------------------------------------ Copy / Move

    def _stage_clipboard(self, mode: str, files: Optional[List[str]] = None) -> None:
        targets = files if files is not None else self.grid.selected_file_paths()
        if not targets:
            return
        self._clipboard_files = list(targets)
        self._clipboard_mode = mode
        # Also populate OS clipboard with file URLs so pasting into Explorer works
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in targets])
        QGuiApplication.clipboard().setMimeData(mime)
        verb = "Cut" if mode == "move" else "Copied"
        self.status_info.setText(f"{verb} {len(targets)} file{'s' if len(targets) != 1 else ''}")

    def _paste_into_current_folder(self) -> None:
        if not self._current_folder:
            return
        files = [f for f in self._clipboard_files if Path(f).is_file()]
        mode = self._clipboard_mode or "copy"
        if not files:
            # Fallback: check OS clipboard for files copied from File Explorer
            mime = QGuiApplication.clipboard().mimeData()
            if mime and mime.hasUrls():
                files = [u.toLocalFile() for u in mime.urls() if u.isLocalFile() and Path(u.toLocalFile()).is_file()]
                mode = "copy"
        if not files:
            return
        moved_or_copied = self._transfer_files(files, self._current_folder, move=(mode == "move"))
        if mode == "move" and moved_or_copied > 0:
            self._clipboard_files = []
            self._clipboard_mode = ""

    def _prompt_and_transfer(self, files: List[str], move: bool) -> None:
        title = "Move Files to Folder" if move else "Copy Files to Folder"
        dest = QFileDialog.getExistingDirectory(self, title, self._current_folder)
        if dest:
            self._transfer_files(files, dest, move=move)

    def _unique_dest_path(self, dest_dir: Path, name: str) -> Path:
        candidate = dest_dir / name
        if not candidate.exists():
            return candidate
        stem = Path(name).stem
        ext = Path(name).suffix
        n = 1
        while True:
            cand = dest_dir / f"{stem} ({n}){ext}"
            if not cand.exists():
                return cand
            n += 1

    def _transfer_files(self, files: List[str], dest_folder: str, move: bool) -> int:
        dest_dir = Path(dest_folder)
        if not dest_dir.is_dir():
            QMessageBox.warning(self, "Folder Not Found", f"Destination folder does not exist:\n{dest_folder}")
            return 0

        dest_norm = os.path.normcase(os.path.abspath(str(dest_dir)))
        dest_meta = FolderMetadataStore(cache_mode=self._config.cache_mode)
        dest_meta.load_folder(str(dest_dir))

        conflict_policy: Optional[str] = None  # "rename", "overwrite", "skip"
        transferred = 0
        moved_from_current: List[str] = []
        errors: List[str] = []

        for fp in files:
            src = Path(fp)
            if not src.is_file():
                continue
            src_parent_norm = os.path.normcase(os.path.abspath(str(src.parent)))
            same_dir = src_parent_norm == dest_norm
            if move and same_dir:
                continue

            target = dest_dir / src.name
            if target.exists():
                if same_dir:
                    target = self._unique_dest_path(dest_dir, src.name)
                else:
                    if conflict_policy is None:
                        box = QMessageBox(self)
                        box.setWindowTitle("File Already Exists")
                        box.setText(f'"{src.name}" already exists in:\n{dest_dir}')
                        btn_rename = box.addButton("Keep Both (Auto-Rename)", QMessageBox.ButtonRole.AcceptRole)
                        btn_over = box.addButton("Overwrite", QMessageBox.ButtonRole.DestructiveRole)
                        btn_skip = box.addButton("Skip", QMessageBox.ButtonRole.RejectRole)
                        btn_cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
                        box.exec()
                        clicked = box.clickedButton()
                        if clicked == btn_cancel:
                            break
                        if clicked == btn_rename:
                            conflict_policy = "rename"
                        elif clicked == btn_over:
                            conflict_policy = "overwrite"
                        else:
                            conflict_policy = "skip"

                    if conflict_policy == "skip":
                        continue
                    if conflict_policy == "rename":
                        target = self._unique_dest_path(dest_dir, src.name)

            # Read tag from source folder before moving/copying
            src_tag = self._meta_store.get(str(src))
            try:
                if move:
                    shutil.move(str(src), str(target))
                    if src_parent_norm == os.path.normcase(os.path.abspath(self._current_folder)):
                        moved_from_current.append(src.name)
                else:
                    shutil.copy2(str(src), str(target))
                if src_tag.rating > 0 or src_tag.label:
                    dest_meta.set_tag(target.name, src_tag)
                transferred += 1
            except OSError as exc:
                errors.append(f"{src.name}: {exc}")

        if moved_from_current:
            self._meta_store.remove_entries(moved_from_current)

        if errors:
            QMessageBox.warning(self, "Some Files Failed", "\n".join(errors[:8]))

        if transferred > 0:
            self._thumb_mgr.clear_memory_cache()
            if move or dest_norm == os.path.normcase(os.path.abspath(self._current_folder)):
                self._refresh_current_folder()
            verb = "Moved" if move else "Copied"
            self.status_info.setText(
                f"{verb} {transferred} file{'s' if transferred != 1 else ''} to {dest_dir.name or dest_dir}"
            )
        return transferred

    def _clear_current_folder_cache(self) -> None:
        if not self._current_folder:
            return
        removed = clear_folder_cache(self._current_folder)
        self._thumb_mgr.clear_memory_cache()
        self._refresh_current_folder()
        if removed:
            self.status_info.setText(f"Cleared {LOCAL_CACHE_DIR_NAME} in current folder")
        else:
            self.status_info.setText(f"No {LOCAL_CACHE_DIR_NAME} folder found here")

    # ------------------------------------------------------------------ Editors & Opening

    def _refresh_editors_ui(self) -> None:
        self.default_editor_combo.blockSignals(True)
        self.default_editor_combo.clear()
        for ed in self._config.editors:
            self.default_editor_combo.addItem(ed.name, ed.id)
        idx = self.default_editor_combo.findData(self._config.default_editor_id)
        if idx >= 0:
            self.default_editor_combo.setCurrentIndex(idx)
        elif self.default_editor_combo.count() > 0:
            self.default_editor_combo.setCurrentIndex(0)
            self._config.default_editor_id = str(self.default_editor_combo.currentData() or "")
        self.default_editor_combo.blockSignals(False)

        default_ed = self._config.get_default_editor()
        self.preview_panel.set_default_editor_name(default_ed.name if default_ed else "Default Editor")

    def _on_default_editor_changed(self) -> None:
        ed_id = str(self.default_editor_combo.currentData() or "")
        if ed_id:
            self._config.default_editor_id = ed_id
            save_config(self._config)
            default_ed = self._config.get_default_editor()
            self.preview_panel.set_default_editor_name(default_ed.name if default_ed else "Default Editor")

    def _open_editors_dialog(self) -> None:
        dlg = EditorsDialog(self._config, self)
        if dlg.exec() == EditorsDialog.DialogCode.Accepted:
            dlg.apply_to_config(self._config)
            save_config(self._config)
            self._refresh_editors_ui()

    def _open_files_in_default_editor(self, files: List[str]) -> None:
        if not files:
            return
        editor = self._config.get_default_editor()
        if editor is None:
            QMessageBox.information(
                self,
                "No Editor Configured",
                "Please add an editor (such as Patchy) in Manage Editors first.",
            )
            self._open_editors_dialog()
            return
        self._open_files_in_editor(editor, files)

    def _open_files_in_editor(self, editor: EditorEntry, files: List[str]) -> None:
        ok, err = launch_in_editor(editor, files)
        if not ok:
            QMessageBox.warning(self, f"Could Not Open in {editor.name}", err)
        else:
            count = len(files)
            self.status_info.setText(
                f"Opened {count} file{'s' if count != 1 else ''} in {editor.name}"
            )

    def _show_grid_context_menu(self, global_pos: QPoint) -> None:
        items = self.grid.selected_items()
        menu = QMenu(self)

        if not items:
            if self._current_folder:
                act_paste_cur: Optional[QAction] = None
                if self._clipboard_files:
                    verb = "Move" if self._clipboard_mode == "move" else "Paste"
                    act_paste_cur = menu.addAction(
                        f"{verb} {len(self._clipboard_files)} File(s) Here (Ctrl+V)"
                    )
                    menu.addSeparator()
                is_fav = self._is_favorite(self._current_folder)
                act_pin_cur = menu.addAction(
                    "Remove Current Folder from Favorites" if is_fav else "Pin Current Folder to Favorites"
                )
                act_exp_cur = menu.addAction("Show Current Folder in File Explorer")
                chosen = menu.exec(global_pos)
                if act_paste_cur is not None and chosen == act_paste_cur:
                    self._paste_into_current_folder()
                elif chosen == act_pin_cur:
                    self._toggle_favorite_path(self._current_folder)
                elif chosen == act_exp_cur:
                    reveal_in_explorer(self._current_folder)
            return

        # Single folder selected
        if len(items) == 1 and items[0].is_dir:
            folder_path = items[0].path
            act_open_dir = menu.addAction("Open Folder")
            is_fav = self._is_favorite(folder_path)
            act_pin_dir = menu.addAction("Remove from Favorites" if is_fav else "Pin to Favorites")
            act_exp = menu.addAction("Show in File Explorer")
            chosen = menu.exec(global_pos)
            if chosen == act_open_dir:
                self.navigate_to(folder_path, push_history=True)
            elif chosen == act_pin_dir:
                self._toggle_favorite_path(folder_path)
            elif chosen == act_exp:
                reveal_in_explorer(folder_path)
            return

        files = [it.path for it in items if not it.is_dir]
        if not files:
            return

        count_suffix = f" ({len(files)} files)" if len(files) > 1 else ""
        default_ed = self._config.get_default_editor()

        act_default: Optional[QAction] = None
        if default_ed is not None:
            act_default = menu.addAction(f"Open in {default_ed.name}{count_suffix}")
            f = act_default.font()
            f.setBold(True)
            act_default.setFont(f)

        # Open With submenu
        open_with_menu = menu.addMenu(f"Open With{count_suffix}")
        editor_actions: dict[QAction, EditorEntry] = {}
        for ed in self._config.editors:
            label = f"{ed.name} (Default)" if (default_ed and ed.id == default_ed.id) else ed.name
            act = open_with_menu.addAction(label)
            editor_actions[act] = ed
        open_with_menu.addSeparator()
        act_manage = open_with_menu.addAction("Manage Editors...")

        # Change Default Editor submenu
        set_default_menu = menu.addMenu("Set Default Editor")
        default_actions: dict[QAction, EditorEntry] = {}
        for ed in self._config.editors:
            act = set_default_menu.addAction(ed.name)
            act.setCheckable(True)
            act.setChecked(bool(default_ed and ed.id == default_ed.id))
            default_actions[act] = ed

        menu.addSeparator()

        # Rating submenu
        rating_menu = menu.addMenu("Rating")
        rating_actions: dict[QAction, int] = {}
        act_no_rating = rating_menu.addAction("No Rating (0)")
        rating_actions[act_no_rating] = 0
        for r in range(1, 6):
            act_r = rating_menu.addAction(f"{'★' * r} ({r})")
            rating_actions[act_r] = r

        # Color Label submenu
        label_menu = menu.addMenu("Color Label")
        label_actions: dict[QAction, str] = {}
        act_no_label = label_menu.addAction("None")
        label_actions[act_no_label] = ""
        key_hints = {"red": "6", "yellow": "7", "green": "8", "blue": "9"}
        for key, (disp, _hex) in COLOR_LABELS.items():
            hint = f" ({key_hints[key]})" if key in key_hints else ""
            act_l = label_menu.addAction(f"{disp}{hint}")
            label_actions[act_l] = key

        menu.addSeparator()
        act_copy_files = menu.addAction(f"Copy{count_suffix} (Ctrl+C)")
        act_cut_files = menu.addAction(f"Cut{count_suffix} (Ctrl+X)")

        # Copy to Folder / Move to Folder submenus (with Favorites quick targets!)
        copy_to_menu = menu.addMenu(f"Copy{count_suffix} to Folder")
        move_to_menu = menu.addMenu(f"Move{count_suffix} to Folder")
        copy_to_actions: dict[QAction, str] = {}
        move_to_actions: dict[QAction, str] = {}
        for fav in self._config.favorites:
            if Path(fav).is_dir():
                lbl = f"★  {Path(fav).name or fav}"
                a_cp = copy_to_menu.addAction(lbl)
                a_mv = move_to_menu.addAction(lbl)
                copy_to_actions[a_cp] = fav
                move_to_actions[a_mv] = fav
        if copy_to_actions:
            copy_to_menu.addSeparator()
            move_to_menu.addSeparator()
        act_copy_choose = copy_to_menu.addAction("Choose Folder...")
        act_move_choose = move_to_menu.addAction("Choose Folder...")

        act_rename = menu.addAction(
            f"Batch Rename ({len(files)} files)... (F2)" if len(files) > 1 else "Rename... (F2)"
        )
        act_preview = menu.addAction("Quick Preview (Space)")
        act_reveal = menu.addAction("Show in File Explorer")
        act_copy = menu.addAction("Copy File Path" if len(files) == 1 else "Copy File Paths")

        chosen = menu.exec(global_pos)
        if chosen is None:
            return
        if chosen == act_default and default_ed is not None:
            self._open_files_in_editor(default_ed, files)
        elif chosen in editor_actions:
            self._open_files_in_editor(editor_actions[chosen], files)
        elif chosen == act_manage:
            self._open_editors_dialog()
        elif chosen in default_actions:
            self._config.default_editor_id = default_actions[chosen].id
            save_config(self._config)
            self._refresh_editors_ui()
        elif chosen in rating_actions:
            self._apply_rating_to_selected(rating_actions[chosen])
        elif chosen in label_actions:
            self._apply_label_to_selected(label_actions[chosen])
        elif chosen == act_copy_files:
            self._stage_clipboard("copy", files)
        elif chosen == act_cut_files:
            self._stage_clipboard("move", files)
        elif chosen in copy_to_actions:
            self._transfer_files(files, copy_to_actions[chosen], move=False)
        elif chosen in move_to_actions:
            self._transfer_files(files, move_to_actions[chosen], move=True)
        elif chosen == act_copy_choose:
            self._prompt_and_transfer(files, move=False)
        elif chosen == act_move_choose:
            self._prompt_and_transfer(files, move=True)
        elif chosen == act_rename:
            self._open_batch_rename()
        elif chosen == act_preview:
            self._on_quick_look()
        elif chosen == act_reveal:
            reveal_in_explorer(files[0])
        elif chosen == act_copy:
            QGuiApplication.clipboard().setText("\n".join(files))
