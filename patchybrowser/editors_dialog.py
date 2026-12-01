"""Dialog for managing configured external editors and choosing the default editor."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .config import AppConfig, EditorEntry, detect_installed_editors
from .theme import apply_windows_titlebar_theme, is_os_dark_mode


class _EditorEditDialog(QDialog):
    def __init__(self, parent: QWidget, entry: EditorEntry | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit Editor" if entry else "Add Editor")
        self.setMinimumWidth(460)
        apply_windows_titlebar_theme(self, is_os_dark_mode())

        self._id = entry.id if entry else str(uuid.uuid4())[:8]

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.name_edit = QLineEdit(entry.name if entry else "")
        self.name_edit.setPlaceholderText("e.g., Patchy, Inkscape, Krita, GIMP...")

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(entry.path if entry else "")
        self.path_edit.setPlaceholderText(r"C:\Path\To\editor.exe")
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse_btn)

        self.args_edit = QLineEdit(entry.args if entry else "")
        self.args_edit.setPlaceholderText("Optional extra arguments (usually blank)")

        form.addRow("Name:", self.name_edit)
        form.addRow("Executable:", path_row)
        form.addRow("Arguments:", self.args_edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse(self) -> None:
        start_dir = str(Path(self.path_edit.text()).parent) if self.path_edit.text() else ""
        exe, _ = QFileDialog.getOpenFileName(
            self,
            "Select Editor Executable",
            start_dir,
            "Executables (*.exe *.bat *.cmd);;All Files (*)",
        )
        if exe:
            self.path_edit.setText(exe)
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(exe).stem.capitalize())

    def _validate_and_accept(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Missing Name", "Please enter a name for the editor.")
            return
        if not self.path_edit.text().strip():
            QMessageBox.warning(self, "Missing Path", "Please select an executable path.")
            return
        self.accept()

    def result_entry(self) -> EditorEntry:
        return EditorEntry(
            id=self._id,
            name=self.name_edit.text().strip(),
            path=self.path_edit.text().strip(),
            args=self.args_edit.text().strip(),
        )


class EditorsDialog(QDialog):
    """Manage external editors list and default program."""

    def __init__(self, config: AppConfig, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Manage Editors")
        self.resize(620, 400)
        apply_windows_titlebar_theme(self, is_os_dark_mode())

        self._editors: List[EditorEntry] = [
            EditorEntry(e.id, e.name, e.path, e.args) for e in config.editors
        ]
        self._default_id = config.default_editor_id

        root = QVBoxLayout(self)
        hint = QLabel(
            "Configure programs available in the right-click 'Open With' menu. "
            "Double-clicking files opens them in the Default editor."
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        body = QHBoxLayout()
        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(lambda _: self._edit_selected())
        body.addWidget(self.list_widget, 1)

        btn_col = QVBoxLayout()
        self.btn_add = QPushButton("Add Editor...")
        self.btn_edit = QPushButton("Edit...")
        self.btn_remove = QPushButton("Remove")
        self.btn_default = QPushButton("Set as Default")
        self.btn_default.setObjectName("primaryButton")
        self.btn_detect = QPushButton("Auto-Detect Apps")

        self.btn_add.clicked.connect(self._add_editor)
        self.btn_edit.clicked.connect(self._edit_selected)
        self.btn_remove.clicked.connect(self._remove_selected)
        self.btn_default.clicked.connect(self._set_default)
        self.btn_detect.clicked.connect(self._auto_detect)

        btn_col.addWidget(self.btn_add)
        btn_col.addWidget(self.btn_edit)
        btn_col.addWidget(self.btn_remove)
        btn_col.addSpacing(12)
        btn_col.addWidget(self.btn_default)
        btn_col.addSpacing(12)
        btn_col.addWidget(self.btn_detect)
        btn_col.addStretch(1)
        body.addLayout(btn_col)
        root.addLayout(body, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._refresh_list()

    def _refresh_list(self) -> None:
        cur_row = self.list_widget.currentRow()
        self.list_widget.clear()
        for ed in self._editors:
            prefix = "★ [Default] " if ed.id == self._default_id else "   "
            missing = "  (missing)" if not ed.exists() else ""
            item = QListWidgetItem(f"{prefix}{ed.name}{missing}\n     {ed.path}")
            item.setData(Qt.ItemDataRole.UserRole, ed.id)
            self.list_widget.addItem(item)
        if self._editors:
            self.list_widget.setCurrentRow(max(0, min(cur_row, len(self._editors) - 1)))

    def _selected_index(self) -> int:
        return self.list_widget.currentRow()

    def _add_editor(self) -> None:
        dlg = _EditorEditDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            entry = dlg.result_entry()
            self._editors.append(entry)
            if not self._default_id:
                self._default_id = entry.id
            self._refresh_list()
            self.list_widget.setCurrentRow(len(self._editors) - 1)

    def _edit_selected(self) -> None:
        idx = self._selected_index()
        if idx < 0 or idx >= len(self._editors):
            return
        dlg = _EditorEditDialog(self, self._editors[idx])
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._editors[idx] = dlg.result_entry()
            self._refresh_list()

    def _remove_selected(self) -> None:
        idx = self._selected_index()
        if idx < 0 or idx >= len(self._editors):
            return
        removed = self._editors.pop(idx)
        if removed.id == self._default_id:
            self._default_id = self._editors[0].id if self._editors else ""
        self._refresh_list()

    def _set_default(self) -> None:
        idx = self._selected_index()
        if idx < 0 or idx >= len(self._editors):
            return
        self._default_id = self._editors[idx].id
        self._refresh_list()

    def _auto_detect(self) -> None:
        existing_paths = {str(Path(e.path).resolve()).lower() for e in self._editors if e.exists()}
        added = 0
        for candidate in detect_installed_editors():
            norm = str(Path(candidate.path).resolve()).lower()
            if norm not in existing_paths:
                self._editors.append(candidate)
                existing_paths.add(norm)
                if not self._default_id:
                    self._default_id = candidate.id
                added += 1
        self._refresh_list()
        if added:
            QMessageBox.information(self, "Auto-Detect", f"Added {added} detected editor(s).")
        else:
            QMessageBox.information(self, "Auto-Detect", "No additional installed editors were found.")

    def apply_to_config(self, config: AppConfig) -> None:
        config.editors = self._editors
        config.default_editor_id = self._default_id
