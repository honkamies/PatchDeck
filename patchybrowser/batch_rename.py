"""Adobe Bridge-style Batch Rename dialog with live before/after preview and collision checks."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .theme import apply_windows_titlebar_theme, is_os_dark_mode


def compute_batch_renames(
    file_paths: List[str],
    mode: str,
    base_name: str = "",
    start_num: int = 1,
    padding: int = 3,
    find_text: str = "",
    replace_text: str = "",
    case_sensitive: bool = False,
    prefix: str = "",
    suffix: str = "",
    case_mode: str = "keep",
) -> List[Tuple[str, str]]:
    """Return list of (old_path, new_filename) pairs."""
    results: List[Tuple[str, str]] = []
    for i, fp in enumerate(file_paths):
        p = Path(fp)
        stem = p.stem
        ext = p.suffix

        if mode == "sequence":
            num_str = str(start_num + i).zfill(max(1, padding))
            new_stem = f"{base_name}{num_str}" if base_name else f"{stem}_{num_str}"
        elif mode == "replace":
            if find_text:
                if case_sensitive:
                    new_stem = stem.replace(find_text, replace_text)
                else:
                    # Case-insensitive replace
                    lower_stem = stem.lower()
                    lower_find = find_text.lower()
                    out = []
                    pos = 0
                    while True:
                        idx = lower_stem.find(lower_find, pos)
                        if idx == -1:
                            out.append(stem[pos:])
                            break
                        out.append(stem[pos:idx])
                        out.append(replace_text)
                        pos = idx + len(find_text)
                    new_stem = "".join(out)
            else:
                new_stem = stem
        else:  # affix
            new_stem = f"{prefix}{stem}{suffix}"

        if case_mode == "lower":
            new_stem = new_stem.lower()
            ext = ext.lower()
        elif case_mode == "upper":
            new_stem = new_stem.upper()
            ext = ext.upper()

        results.append((fp, f"{new_stem}{ext}"))
    return results


class BatchRenameDialog(QDialog):
    """Rename one or many files with live preview and collision detection."""

    def __init__(self, file_paths: List[str], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._file_paths = list(file_paths)
        self.renamed_pairs: List[Tuple[str, str]] = []  # (old_name, new_name)

        self.setWindowTitle(
            f"Batch Rename ({len(file_paths)} files)" if len(file_paths) > 1 else "Rename File"
        )
        self.resize(680, 500)
        apply_windows_titlebar_theme(self, is_os_dark_mode())

        root = QVBoxLayout(self)

        # Mode selector
        mode_row = QHBoxLayout()
        self.rb_sequence = QRadioButton("New Name + Sequence")
        self.rb_replace = QRadioButton("Find & Replace")
        self.rb_affix = QRadioButton("Add Prefix / Suffix")
        if len(file_paths) > 1:
            self.rb_sequence.setChecked(True)
        else:
            self.rb_affix.setChecked(True)
        mode_row.addWidget(self.rb_sequence)
        mode_row.addWidget(self.rb_replace)
        mode_row.addWidget(self.rb_affix)
        mode_row.addStretch(1)
        root.addLayout(mode_row)

        # Options form
        form = QFormLayout()

        # Sequence controls
        self.base_edit = QLineEdit("Asset_")
        self.base_edit.setPlaceholderText("Base name (leave blank to keep original + number)")
        seq_row = QHBoxLayout()
        self.start_spin = QSpinBox()
        self.start_spin.setRange(0, 999999)
        self.start_spin.setValue(1)
        self.pad_spin = QSpinBox()
        self.pad_spin.setRange(1, 6)
        self.pad_spin.setValue(3)
        seq_row.addWidget(QLabel("Start:"))
        seq_row.addWidget(self.start_spin)
        seq_row.addSpacing(12)
        seq_row.addWidget(QLabel("Digits:"))
        seq_row.addWidget(self.pad_spin)
        seq_row.addStretch(1)

        # Replace controls
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Text to find in filename")
        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText("Replacement text")
        self.case_sens_chk = QCheckBox("Case sensitive")

        # Affix controls
        self.prefix_edit = QLineEdit()
        self.prefix_edit.setPlaceholderText("Prefix before filename")
        self.suffix_edit = QLineEdit()
        self.suffix_edit.setPlaceholderText("Suffix before extension")

        # Case transform
        self.case_combo = QComboBox()
        self.case_combo.addItem("Keep original case", "keep")
        self.case_combo.addItem("lowercase", "lower")
        self.case_combo.addItem("UPPERCASE", "upper")

        self._seq_widgets = [self.base_edit, self.start_spin, self.pad_spin]
        self._rep_widgets = [self.find_edit, self.replace_edit, self.case_sens_chk]
        self._aff_widgets = [self.prefix_edit, self.suffix_edit]

        self._row_base_lbl = QLabel("Base Name:")
        self._row_seq_lbl = QLabel("Sequence:")
        self._row_find_lbl = QLabel("Find:")
        self._row_rep_lbl = QLabel("Replace:")
        self._row_pref_lbl = QLabel("Prefix:")
        self._row_suff_lbl = QLabel("Suffix:")

        form.addRow(self._row_base_lbl, self.base_edit)
        form.addRow(self._row_seq_lbl, seq_row)
        form.addRow(self._row_find_lbl, self.find_edit)
        form.addRow(self._row_rep_lbl, self.replace_edit)
        form.addRow("", self.case_sens_chk)
        form.addRow(self._row_pref_lbl, self.prefix_edit)
        form.addRow(self._row_suff_lbl, self.suffix_edit)
        form.addRow("Case:", self.case_combo)
        root.addLayout(form)

        # Live preview table
        self.table = QTableWidget(len(file_paths), 2, self)
        self.table.setHorizontalHeaderLabels(["Current Name", "New Name"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        root.addWidget(self.table, 1)

        self.status_lbl = QLabel("")
        root.addWidget(self.status_lbl)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Rename")
        self.buttons.accepted.connect(self._execute_rename)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

        # Connect live updates
        for rb in (self.rb_sequence, self.rb_replace, self.rb_affix):
            rb.toggled.connect(self._on_mode_changed)
        for le in (self.base_edit, self.find_edit, self.replace_edit, self.prefix_edit, self.suffix_edit):
            le.textChanged.connect(self._update_preview)
        self.start_spin.valueChanged.connect(self._update_preview)
        self.pad_spin.valueChanged.connect(self._update_preview)
        self.case_sens_chk.toggled.connect(self._update_preview)
        self.case_combo.currentIndexChanged.connect(self._update_preview)

        self._on_mode_changed()

    def _current_mode(self) -> str:
        if self.rb_sequence.isChecked():
            return "sequence"
        if self.rb_replace.isChecked():
            return "replace"
        return "affix"

    def _on_mode_changed(self) -> None:
        m = self._current_mode()
        is_seq = m == "sequence"
        is_rep = m == "replace"
        is_aff = m == "affix"

        self._row_base_lbl.setVisible(is_seq)
        self._row_seq_lbl.setVisible(is_seq)
        for w in self._seq_widgets:
            w.setVisible(is_seq)

        self._row_find_lbl.setVisible(is_rep)
        self._row_rep_lbl.setVisible(is_rep)
        for w in self._rep_widgets:
            w.setVisible(is_rep)

        self._row_pref_lbl.setVisible(is_aff)
        self._row_suff_lbl.setVisible(is_aff)
        for w in self._aff_widgets:
            w.setVisible(is_aff)

        self._update_preview()

    def _compute_plan(self) -> List[Tuple[str, str]]:
        return compute_batch_renames(
            self._file_paths,
            mode=self._current_mode(),
            base_name=self.base_edit.text(),
            start_num=self.start_spin.value(),
            padding=self.pad_spin.value(),
            find_text=self.find_edit.text(),
            replace_text=self.replace_edit.text(),
            case_sensitive=self.case_sens_chk.isChecked(),
            prefix=self.prefix_edit.text(),
            suffix=self.suffix_edit.text(),
            case_mode=str(self.case_combo.currentData() or "keep"),
        )

    def _update_preview(self) -> None:
        plan = self._compute_plan()
        seen_targets: set[str] = set()
        source_norms = {os.path.normcase(os.path.abspath(fp)) for fp in self._file_paths}
        has_conflict = False
        changed_count = 0

        for row, (old_path, new_name) in enumerate(plan):
            p = Path(old_path)
            target = p.parent / new_name
            target_norm = os.path.normcase(os.path.abspath(str(target)))

            conflict = False
            if not new_name.strip() or any(ch in new_name for ch in r'\/:*?"<>|'):
                conflict = True
            elif target_norm in seen_targets:
                conflict = True
            elif target_norm not in source_norms and target.exists():
                conflict = True

            seen_targets.add(target_norm)
            if conflict:
                has_conflict = True
            if new_name != p.name:
                changed_count += 1

            old_item = QTableWidgetItem(p.name)
            new_item = QTableWidgetItem(new_name + ("  [CONFLICT]" if conflict else ""))
            if conflict:
                new_item.setForeground(QColor("#ef4444"))
            self.table.setItem(row, 0, old_item)
            self.table.setItem(row, 1, new_item)

        ok_btn = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if has_conflict:
            self.status_lbl.setText("Resolve filename conflicts before renaming.")
            ok_btn.setEnabled(False)
        elif changed_count == 0:
            self.status_lbl.setText("No filename changes yet.")
            ok_btn.setEnabled(False)
        else:
            self.status_lbl.setText(f"Ready to rename {changed_count} file(s).")
            ok_btn.setEnabled(True)

    def _execute_rename(self) -> None:
        plan = self._compute_plan()
        # Two-phase rename via temporary names to safely handle swaps & case-only renames on Windows
        temps: List[Tuple[Path, Path, str, str]] = []
        try:
            for i, (old_path, new_name) in enumerate(plan):
                src = Path(old_path)
                dst = src.parent / new_name
                if src.name == new_name:
                    continue
                tmp = src.parent / f".__patchdeck_rename_{os.getpid()}_{i}{src.suffix}"
                src.rename(tmp)
                temps.append((tmp, dst, src.name, new_name))

            for tmp, dst, old_name, new_name in temps:
                tmp.rename(dst)
                self.renamed_pairs.append((old_name, new_name))
        except OSError as exc:
            QMessageBox.critical(self, "Rename Failed", f"Error during rename:\n{exc}")
            return

        self.accept()
