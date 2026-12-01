"""Portable per-folder star ratings (0-5) and color labels stored in .patchdeck_thumbs/meta.json."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

from .config import LOCAL_CACHE_DIR_NAME, get_app_data_dir


COLOR_LABELS: Dict[str, tuple[str, str]] = {
    # id -> (Display Name, Hex Color)
    "red": ("Red", "#ef4444"),
    "yellow": ("Yellow", "#eab308"),
    "green": ("Green", "#22c55e"),
    "blue": ("Blue", "#3b82f6"),
    "purple": ("Purple", "#a855f7"),
}


@dataclass
class FileTag:
    rating: int = 0   # 0..5
    label: str = ""   # "", "red", "yellow", "green", "blue", "purple"


def _hide_folder_windows(folder: Path) -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.kernel32.SetFileAttributesW(str(folder), 0x02)
    except Exception:
        pass


def _fallback_meta_path(folder: str) -> Path:
    norm = os.path.normcase(os.path.abspath(folder))
    digest = hashlib.sha1(norm.encode("utf-8", errors="replace")).hexdigest()
    meta_dir = get_app_data_dir() / "folder_meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    return meta_dir / f"{digest}.json"


def _local_meta_path(folder: str, create_dir: bool = False) -> Optional[Path]:
    cache_dir = Path(folder) / LOCAL_CACHE_DIR_NAME
    if create_dir and not cache_dir.exists():
        try:
            cache_dir.mkdir(exist_ok=True)
            _hide_folder_windows(cache_dir)
        except OSError:
            return None
    elif not cache_dir.is_dir():
        return None
    return cache_dir / "meta.json"


class FolderMetadataStore:
    """Loads and saves per-folder ratings & color labels (portable with AppData fallback)."""

    def __init__(self, cache_mode: str = "folder"):
        self._cache_mode = cache_mode
        self._folder: str = ""
        self._tags: Dict[str, FileTag] = {}

    def set_cache_mode(self, mode: str) -> None:
        self._cache_mode = mode if mode in ("folder", "appdata") else "folder"

    def load_folder(self, folder: str) -> None:
        self._folder = folder
        self._tags = {}

        candidates: list[Path] = []
        local_p = _local_meta_path(folder, create_dir=False)
        if local_p is not None and local_p.is_file():
            candidates.append(local_p)
        fb_p = _fallback_meta_path(folder)
        if fb_p.is_file():
            candidates.append(fb_p)

        for path in candidates:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                files_map = raw.get("files", {})
                if isinstance(files_map, dict):
                    for fname, entry in files_map.items():
                        if not isinstance(entry, dict):
                            continue
                        key = fname.lower()
                        if key in self._tags:
                            continue
                        rating = int(entry.get("rating", 0))
                        rating = max(0, min(5, rating))
                        label = str(entry.get("label", ""))
                        if label not in COLOR_LABELS:
                            label = ""
                        if rating > 0 or label:
                            self._tags[key] = FileTag(rating=rating, label=label)
            except Exception:
                continue

    def get(self, file_path: str) -> FileTag:
        name = Path(file_path).name.lower()
        return self._tags.get(name, FileTag())

    def set_rating(self, file_paths: list[str], rating: int) -> None:
        r = max(0, min(5, int(rating)))
        for fp in file_paths:
            key = Path(fp).name.lower()
            cur = self._tags.get(key, FileTag())
            cur.rating = r
            if cur.rating == 0 and not cur.label:
                self._tags.pop(key, None)
            else:
                self._tags[key] = cur
        self._save()

    def set_label(self, file_paths: list[str], label: str) -> None:
        lbl = label if label in COLOR_LABELS else ""
        for fp in file_paths:
            key = Path(fp).name.lower()
            cur = self._tags.get(key, FileTag())
            cur.label = lbl
            if cur.rating == 0 and not cur.label:
                self._tags.pop(key, None)
            else:
                self._tags[key] = cur
        self._save()

    def rename_entry(self, old_name: str, new_name: str) -> None:
        old_key = old_name.lower()
        new_key = new_name.lower()
        if old_key in self._tags:
            self._tags[new_key] = self._tags.pop(old_key)
            self._save()

    def set_tag(self, file_name: str, tag: FileTag) -> None:
        key = file_name.lower()
        if tag.rating > 0 or tag.label:
            self._tags[key] = FileTag(rating=tag.rating, label=tag.label)
        else:
            self._tags.pop(key, None)
        self._save()

    def remove_entries(self, file_names: list[str]) -> None:
        changed = False
        for name in file_names:
            if self._tags.pop(name.lower(), None) is not None:
                changed = True
        if changed:
            self._save()

    def _save(self) -> None:
        if not self._folder:
            return
        payload = {
            "version": 1,
            "files": {
                k: {"rating": v.rating, "label": v.label}
                for k, v in sorted(self._tags.items())
                if v.rating > 0 or v.label
            },
        }
        text = json.dumps(payload, indent=2)

        saved_local = False
        if self._cache_mode == "folder":
            local_p = _local_meta_path(self._folder, create_dir=True)
            if local_p is not None:
                try:
                    tmp = local_p.with_suffix(".json.tmp")
                    tmp.write_text(text, encoding="utf-8")
                    tmp.replace(local_p)
                    saved_local = True
                except OSError:
                    saved_local = False

        if not saved_local:
            try:
                fb_p = _fallback_meta_path(self._folder)
                tmp = fb_p.with_suffix(".json.tmp")
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(fb_p)
            except OSError:
                pass
