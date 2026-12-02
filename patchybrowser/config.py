"""Configuration, persistence, editor auto-detection, and launching."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional

if sys.platform == "win32":
    import winreg


APP_WORKING_NAME = "PatchDeck"
LOCAL_CACHE_DIR_NAME = ".patchdeck_thumbs"
DEFAULT_FOLDER_COLOR = "#efd077"
DEFAULT_TOPBAR_COLOR = "#d97719"


@dataclass
class EditorEntry:
    id: str
    name: str
    path: str
    args: str = ""

    def exists(self) -> bool:
        return bool(self.path) and Path(self.path).is_file()


@dataclass
class AppConfig:
    editors: List[EditorEntry] = field(default_factory=list)
    default_editor_id: str = ""
    last_folder: str = ""
    favorites: List[str] = field(default_factory=list)
    thumb_size: int = 160
    show_preview: bool = True
    always_on_top: bool = False
    file_filter: str = "all"  # all, images, psd, tiff, pdf, layered
    sort_by: str = "name"  # name, modified, size, type
    sort_desc: bool = False
    cache_mode: str = "folder"  # "folder" (portable .patchdeck_thumbs) or "appdata"
    remember_last_folder: bool = True
    check_updates_on_startup: bool = True
    folder_color: str = DEFAULT_FOLDER_COLOR
    topbar_accent_color: str = DEFAULT_TOPBAR_COLOR
    window_geometry: str = ""
    splitter_sizes: List[int] = field(default_factory=lambda: [270, 720, 330])

    def get_default_editor(self) -> Optional[EditorEntry]:
        for ed in self.editors:
            if ed.id == self.default_editor_id:
                return ed
        return self.editors[0] if self.editors else None


def get_app_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path.home() / ".config"
    path = base / "PatchyBrowser"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_cache_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path.home() / ".cache"
    path = base / "PatchyBrowser" / "thumbcache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_config_path() -> Path:
    return get_app_data_dir() / "config.json"


def _find_patchy_from_registry() -> Optional[str]:
    if sys.platform != "win32":
        return None
    roots = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hkey, subkey_path in roots:
        try:
            with winreg.OpenKey(hkey, subkey_path) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        sub_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, sub_name) as sub:
                            display_name, _ = winreg.QueryValueEx(sub, "DisplayName")
                            if "patchy" in str(display_name).lower():
                                try:
                                    loc, _ = winreg.QueryValueEx(sub, "InstallLocation")
                                    exe = Path(str(loc)) / "patchy.exe"
                                    if exe.is_file():
                                        return str(exe)
                                except OSError:
                                    pass
                    except OSError:
                        continue
        except OSError:
            continue
    return None


def detect_patchy_exe() -> Optional[str]:
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    prog_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    prog_files_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))

    candidates = [
        local_app / "Programs" / "Patchy" / "patchy.exe",
        local_app / "Patchy" / "patchy.exe",
        prog_files / "Patchy" / "patchy.exe",
        prog_files_x86 / "Patchy" / "patchy.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)

    which = shutil.which("patchy")
    if which:
        return which

    return _find_patchy_from_registry()


def detect_installed_editors() -> List[EditorEntry]:
    """Scan common Windows locations for Patchy and other free creative tools."""
    found: List[EditorEntry] = []
    seen_paths: set[str] = set()

    def add_if_found(name: str, path_str: Optional[str]) -> None:
        if not path_str:
            return
        p = Path(path_str)
        if not p.is_file():
            return
        norm = str(p.resolve()).lower()
        if norm in seen_paths:
            return
        seen_paths.add(norm)
        found.append(EditorEntry(id=str(uuid.uuid4())[:8], name=name, path=str(p)))

    add_if_found("Patchy", detect_patchy_exe())

    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    prog_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    prog_files_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))

    known: list[tuple[str, list[Path]]] = [
        ("Krita", [prog_files / "Krita (x64)" / "bin" / "krita.exe", prog_files / "Krita" / "bin" / "krita.exe"]),
        ("Inkscape", [prog_files / "Inkscape" / "bin" / "inkscape.exe"]),
        ("Paint.NET", [prog_files / "paint.net" / "paintdotnet.exe", local_app / "paint.net" / "paintdotnet.exe"]),
        ("GIMP", [
            prog_files / "GIMP 3" / "bin" / "gimp-3.exe",
            prog_files / "GIMP 2" / "bin" / "gimp-2.10.exe",
            local_app / "Programs" / "GIMP 3" / "bin" / "gimp-3.exe",
            local_app / "Programs" / "GIMP 2" / "bin" / "gimp-2.10.exe",
        ]),
        ("Blender", [
            prog_files / "Blender Foundation" / "Blender 4.3" / "blender.exe",
            prog_files / "Blender Foundation" / "Blender 4.2" / "blender.exe",
        ]),
        ("XnView MP", [prog_files / "XnViewMP" / "xnviewmp.exe"]),
        ("IrfanView", [prog_files / "IrfanView" / "i_view64.exe", prog_files_x86 / "IrfanView" / "i_view32.exe"]),
        ("Affinity Photo", [prog_files / "Affinity" / "Photo 2" / "Photo.exe"]),
    ]

    for name, paths in known:
        for candidate in paths:
            if candidate.is_file():
                add_if_found(name, str(candidate))
                break

    return found


def default_favorites() -> List[str]:
    home = Path.home()
    candidates = [
        home / "Pictures",
        home / "Desktop",
        home / "Documents",
        home / "Downloads",
    ]
    return [str(p) for p in candidates if p.is_dir()]


def load_config() -> AppConfig:
    cfg_path = get_config_path()
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            editors = [
                EditorEntry(
                    id=e.get("id", str(uuid.uuid4())[:8]),
                    name=e.get("name", "Editor"),
                    path=e.get("path", ""),
                    args=e.get("args", ""),
                )
                for e in raw.get("editors", [])
            ]
            cfg = AppConfig(
                editors=editors,
                default_editor_id=raw.get("default_editor_id", ""),
                last_folder=raw.get("last_folder", ""),
                favorites=raw.get("favorites", default_favorites()),
                thumb_size=int(raw.get("thumb_size", 160)),
                show_preview=bool(raw.get("show_preview", True)),
                always_on_top=bool(raw.get("always_on_top", False)),
                file_filter=raw.get("file_filter", "all"),
                sort_by=raw.get("sort_by", "name"),
                sort_desc=bool(raw.get("sort_desc", False)),
                cache_mode=raw.get("cache_mode", "folder"),
                remember_last_folder=bool(raw.get("remember_last_folder", True)),
                check_updates_on_startup=bool(raw.get("check_updates_on_startup", True)),
                folder_color=str(raw.get("folder_color", DEFAULT_FOLDER_COLOR) or DEFAULT_FOLDER_COLOR),
                topbar_accent_color=str(raw.get("topbar_accent_color", DEFAULT_TOPBAR_COLOR) or DEFAULT_TOPBAR_COLOR),
                window_geometry=raw.get("window_geometry", ""),
                splitter_sizes=raw.get("splitter_sizes", [270, 720, 330]),
            )
            if not cfg.editors:
                cfg.editors = detect_installed_editors()
            if cfg.editors and not any(e.id == cfg.default_editor_id for e in cfg.editors):
                cfg.default_editor_id = cfg.editors[0].id
            return cfg
        except Exception:
            pass

    # First run defaults
    detected = detect_installed_editors()
    default_id = detected[0].id if detected else ""
    pics = Path.home() / "Pictures"
    start_dir = str(pics) if pics.is_dir() else str(Path.home())
    cfg = AppConfig(
        editors=detected,
        default_editor_id=default_id,
        last_folder=start_dir,
        favorites=default_favorites(),
    )
    save_config(cfg)
    return cfg


def save_config(cfg: AppConfig) -> None:
    cfg_path = get_config_path()
    data = asdict(cfg)
    tmp = cfg_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(cfg_path)


def launch_in_editor(editor: EditorEntry, file_paths: List[str]) -> tuple[bool, str]:
    """Open one or more files in the given editor.

    For Patchy, passing multiple file arguments forwards them over Patchy's
    single-instance named pipe so all files open as tabs in the running window.
    """
    if not file_paths:
        return False, "No files selected."
    if not editor.exists():
        return False, f"Editor executable not found:\n{editor.path}"

    cmd: List[str] = [editor.path]
    if editor.args.strip():
        try:
            cmd.extend(shlex.split(editor.args, posix=False))
        except ValueError:
            cmd.append(editor.args.strip())
    cmd.extend(file_paths)

    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )
        kwargs["close_fds"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
        return True, ""
    except OSError as exc:
        return False, f"Failed to launch {editor.name}:\n{exc}"


def reveal_in_explorer(file_path: str) -> None:
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(file_path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", file_path])
    else:
        subprocess.Popen(["xdg-open", str(Path(file_path).parent)])
