"""Multi-format thumbnail and preview decoding engine with disk cache & worker pool.

Supports:
- Standard images: PNG, JPG/JPEG, WebP, GIF, BMP, ICO, TGA, DDS, etc.
- Vector: SVG (rendered via QtSvg)
- Photoshop: PSD, PSB (ultra-fast embedded JPEG thumbnail extraction + psd-tools fallback)
- TIFF: TIF, TIFF (including 16-bit, CMYK, and multi-page)
- PDF: PDF (page 1 via pypdfium2, plus page count & page navigation for preview)
- Layered open formats: KRA (Krita), ORA (OpenRaster) via ZIP preview extraction
"""

from __future__ import annotations

import ctypes
import hashlib
import io
import os
import shutil
import struct
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

from PIL import Image, ImageOps
from PySide6.QtCore import QByteArray, QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from .config import LOCAL_CACHE_DIR_NAME, get_cache_dir

try:
    import pypdfium2 as pdfium
except Exception:
    pdfium = None

try:
    from psd_tools import PSDImage
except Exception:
    PSDImage = None

try:
    import rawpy
except Exception:
    rawpy = None


IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".jfif", ".webp", ".gif", ".bmp", ".ico",
    ".tga", ".dds", ".svg", ".avif", ".heic", ".heif",
}
RAW_EXTS = {
    ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng",
    ".raf", ".orf", ".rw2", ".pef", ".srw", ".rwl", ".3fr", ".iiq",
    ".erf", ".kdc", ".dcr", ".mrw", ".x3f",
}
PSD_EXTS = {".psd", ".psb"}
TIFF_EXTS = {".tif", ".tiff"}
PDF_EXTS = {".pdf"}
LAYERED_OTHER_EXTS = {".kra", ".ora"}

SUPPORTED_EXTS = IMAGE_EXTS | RAW_EXTS | PSD_EXTS | TIFF_EXTS | PDF_EXTS | LAYERED_OTHER_EXTS

FILTER_GROUPS: Dict[str, Optional[set[str]]] = {
    "all": SUPPORTED_EXTS,
    "images": IMAGE_EXTS,
    "raw": RAW_EXTS,
    "psd": PSD_EXTS,
    "tiff": TIFF_EXTS,
    "pdf": PDF_EXTS,
    "layered": PSD_EXTS | LAYERED_OTHER_EXTS | TIFF_EXTS,
}


@dataclass
class MediaMetadata:
    width: int = 0
    height: int = 0
    format_label: str = ""
    color_mode: str = ""
    page_count: int = 1
    layer_count: Optional[int] = None


def _pil_to_qimage(pil_img: Image.Image) -> QImage:
    """Convert any PIL Image (including 16-bit, CMYK, palette, RGBA) to QImage."""
    img = pil_img
    if img.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        # Normalize 16-bit / float grayscale to 8-bit
        if img.mode == "F":
            img = img.point(lambda p: max(0, min(255, int(p * 255)))).convert("L")
        else:
            img = img.point(lambda p: p >> 8).convert("L")
    if img.mode == "CMYK":
        img = img.convert("RGB")
    elif img.mode == "P":
        img = img.convert("RGBA")
    elif img.mode == "LA":
        img = img.convert("RGBA")
    elif img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA")

    if img.mode == "RGBA":
        data = img.tobytes("raw", "RGBA")
        qimg = QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888)
    else:
        data = img.tobytes("raw", "RGB")
        qimg = QImage(data, img.width, img.height, img.width * 3, QImage.Format.Format_RGB888)
    return qimg.copy()


def _extract_psd_embedded_thumbnail(path: str) -> Tuple[Optional[Image.Image], MediaMetadata]:
    """Fast binary scan of PSD/PSB header + Image Resources for Resource ID 1036/1033.

    Avoids parsing layer trees, decoding huge PSD thumbnails in ~1-3 ms.
    """
    meta = MediaMetadata(format_label="PSD")
    try:
        with open(path, "rb") as f:
            header = f.read(26)
            if len(header) < 26 or header[:4] != b"8BPS":
                return None, meta
            version, = struct.unpack(">H", header[4:6])
            channels, height, width, depth, color_mode = struct.unpack(">HIIHH", header[12:26])
            meta.width = width
            meta.height = height
            meta.format_label = "PSB" if version == 2 else "PSD"
            mode_names = {0: "Bitmap", 1: "Grayscale", 2: "Indexed", 3: "RGB", 4: "CMYK", 7: "Multichannel", 8: "Duotone", 9: "Lab"}
            meta.color_mode = f"{mode_names.get(color_mode, str(color_mode))} {depth}-bit"

            # Skip Color Mode Data section
            cm_len_bytes = f.read(4)
            if len(cm_len_bytes) < 4:
                return None, meta
            cm_len, = struct.unpack(">I", cm_len_bytes)
            f.seek(cm_len, os.SEEK_CUR)

            # Read Image Resources section length
            ir_len_bytes = f.read(4)
            if len(ir_len_bytes) < 4:
                return None, meta
            ir_len, = struct.unpack(">I", ir_len_bytes)
            ir_end = f.tell() + ir_len

            while f.tell() + 12 <= ir_end:
                sig = f.read(4)
                if sig != b"8BIM":
                    break
                res_id, = struct.unpack(">H", f.read(2))
                name_len_b = f.read(1)
                if not name_len_b:
                    break
                name_len = name_len_b[0]
                # Pascal string padded to even total length (including length byte)
                skip_name = name_len + (0 if (name_len + 1) % 2 == 0 else 1)
                f.seek(skip_name, os.SEEK_CUR)

                size_b = f.read(4)
                if len(size_b) < 4:
                    break
                data_size, = struct.unpack(">I", size_b)
                padded_size = data_size + (data_size % 2)

                if res_id in (1036, 1033) and data_size > 28:
                    res_data = f.read(data_size)
                    # 28-byte thumbnail header followed by raw JPEG bytes
                    fmt, = struct.unpack(">I", res_data[0:4])
                    if fmt == 1:  # kJpegRGB
                        jpeg_bytes = res_data[28:]
                        img = Image.open(io.BytesIO(jpeg_bytes))
                        img.load()
                        if res_id == 1033 and img.mode == "RGB":
                            # Legacy 1033 stores BGR channel order
                            b, g, r = img.split()
                            img = Image.merge("RGB", (r, g, b))
                        return img, meta
                    if padded_size > data_size:
                        f.seek(padded_size - data_size, os.SEEK_CUR)
                else:
                    f.seek(padded_size, os.SEEK_CUR)
    except Exception:
        pass
    return None, meta


def _decode_psd(path: str, max_dim: int, high_quality: bool = False) -> Tuple[Optional[QImage], MediaMetadata]:
    emb_img, meta = _extract_psd_embedded_thumbnail(path)

    # For grid thumbnails, embedded thumbnail is usually 128-256px and instantaneous!
    if not high_quality and emb_img is not None:
        emb_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        return _pil_to_qimage(emb_img), meta

    # High quality preview OR no embedded thumbnail: use psd-tools
    if PSDImage is not None:
        try:
            psd = PSDImage.open(path)
            meta.width = psd.width
            meta.height = psd.height
            meta.layer_count = len(list(psd))
            # topil() returns the pre-composited image if present (fast!), else falls back to composite()
            pil_img = psd.topil()
            if pil_img is None:
                pil_img = psd.composite()
            if pil_img is not None:
                pil_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                return _pil_to_qimage(pil_img), meta
        except Exception:
            pass

    if emb_img is not None:
        emb_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        return _pil_to_qimage(emb_img), meta

    return None, meta


def _decode_pdf(path: str, max_dim: int, page_index: int = 0) -> Tuple[Optional[QImage], MediaMetadata]:
    meta = MediaMetadata(format_label="PDF")
    if pdfium is None:
        return None, meta
    doc = None
    try:
        doc = pdfium.PdfDocument(path)
        meta.page_count = len(doc)
        if meta.page_count == 0:
            return None, meta
        idx = max(0, min(page_index, meta.page_count - 1))
        page = doc[idx]
        pw, ph = page.get_size()
        meta.width = int(round(pw))
        meta.height = int(round(ph))
        scale = max_dim / max(pw, ph, 1.0)
        scale = max(0.1, min(scale, 4.0))
        bitmap = page.render(scale=scale)
        pil_img = bitmap.to_pil()
        page.close()
        return _pil_to_qimage(pil_img), meta
    except Exception:
        return None, meta
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


def _decode_svg(path: str, max_dim: int) -> Tuple[Optional[QImage], MediaMetadata]:
    meta = MediaMetadata(format_label="SVG", color_mode="Vector")
    try:
        data = Path(path).read_bytes()
        renderer = QSvgRenderer(QByteArray(data))
        if not renderer.isValid():
            return None, meta
        sz = renderer.defaultSize()
        w, h = sz.width(), sz.height()
        if w <= 0 or h <= 0:
            w, h = max_dim, max_dim
        meta.width = w
        meta.height = h
        scale = max_dim / max(w, h)
        tw = max(1, int(round(w * scale)))
        th = max(1, int(round(h * scale)))
        qimg = QImage(tw, th, QImage.Format.Format_RGBA8888)
        qimg.fill(Qt.GlobalColor.transparent)
        painter = QPainter(qimg)
        renderer.render(painter)
        painter.end()
        return qimg, meta
    except Exception:
        return None, meta


def _decode_zip_layered(path: str, max_dim: int, ext: str) -> Tuple[Optional[QImage], MediaMetadata]:
    meta = MediaMetadata(format_label=ext.lstrip(".").upper())
    candidates = (
        ["mergedimage.png", "preview.png"] if ext == ".kra"
        else ["mergedimage.png", "Thumbnails/thumbnail.png"]
    )
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            for cand in candidates:
                if cand in names:
                    with zf.open(cand) as member:
                        pil_img = Image.open(member)
                        pil_img.load()
                        meta.width, meta.height = pil_img.size
                        meta.color_mode = pil_img.mode
                        pil_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                        return _pil_to_qimage(pil_img), meta
    except Exception:
        pass
    return None, meta


def _decode_pillow(path: str, max_dim: int, page_index: int = 0) -> Tuple[Optional[QImage], MediaMetadata]:
    ext = Path(path).suffix.lower()
    meta = MediaMetadata(format_label=ext.lstrip(".").upper())
    try:
        with Image.open(path) as img:
            n_frames = getattr(img, "n_frames", 1)
            meta.page_count = int(n_frames) if n_frames else 1
            if page_index > 0 and meta.page_count > 1:
                try:
                    img.seek(min(page_index, meta.page_count - 1))
                except EOFError:
                    pass
            # Respect EXIF orientation for JPEG/TIFF
            try:
                img = ImageOps.exif_transpose(img)
            except Exception:
                pass
            meta.width, meta.height = img.size
            meta.color_mode = img.mode
            if img.format:
                meta.format_label = img.format
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            return _pil_to_qimage(img), meta
    except Exception:
        # Fallback to Qt native reader (e.g. if OS codecs exist)
        qimg = QImage(path)
        if not qimg.isNull():
            meta.width = qimg.width()
            meta.height = qimg.height()
            return (
                qimg.scaled(
                    max_dim, max_dim,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                ),
                meta,
            )
    return None, meta


def _decode_raw(path: str, max_dim: int, high_quality: bool = False) -> Tuple[Optional[QImage], MediaMetadata]:
    """Decode Camera RAW files via LibRaw (rawpy): fast embedded JPEG preview + demosaic fallback."""
    ext = Path(path).suffix.lstrip(".").upper()
    meta = MediaMetadata(format_label=f"RAW ({ext})", color_mode="Camera RAW")
    if rawpy is None:
        return None, meta
    try:
        with rawpy.imread(path) as raw:
            sizes = raw.sizes
            meta.width = int(getattr(sizes, "iwidth", 0) or getattr(sizes, "width", 0))
            meta.height = int(getattr(sizes, "iheight", 0) or getattr(sizes, "height", 0))

            # Fast path: extract embedded camera JPEG/bitmap preview (~2-5 ms)
            thumb_img: Optional[Image.Image] = None
            try:
                thumb = raw.extract_thumb()
                if thumb.format == rawpy.ThumbFormat.JPEG:
                    im = Image.open(io.BytesIO(thumb.data))
                    im.load()
                    try:
                        im = ImageOps.exif_transpose(im)
                    except Exception:
                        pass
                    thumb_img = im
                elif thumb.format == rawpy.ThumbFormat.BITMAP:
                    thumb_img = Image.fromarray(thumb.data)
            except Exception:
                thumb_img = None

            # Use embedded preview whenever it's available (and large enough for preview pane)
            if thumb_img is not None and (not high_quality or max(thumb_img.size) >= 600):
                thumb_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                return _pil_to_qimage(thumb_img), meta

            # Fallback: demosaic RAW sensor data with camera white balance
            rgb = raw.postprocess(
                use_camera_wb=True,
                half_size=not high_quality,
                no_auto_bright=False,
            )
            im = Image.fromarray(rgb)
            im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            return _pil_to_qimage(im), meta
    except Exception:
        return None, meta


def decode_media(
    path: str,
    max_dim: int = 256,
    high_quality: bool = False,
    page_index: int = 0,
) -> Tuple[Optional[QImage], MediaMetadata]:
    """Decode a thumbnail or high-res preview for any supported format."""
    ext = Path(path).suffix.lower()
    if ext in RAW_EXTS:
        return _decode_raw(path, max_dim, high_quality=high_quality)
    if ext in PSD_EXTS:
        return _decode_psd(path, max_dim, high_quality=high_quality)
    if ext in PDF_EXTS:
        return _decode_pdf(path, max_dim, page_index=page_index)
    if ext == ".svg":
        return _decode_svg(path, max_dim)
    if ext in LAYERED_OTHER_EXTS:
        return _decode_zip_layered(path, max_dim, ext)
    return _decode_pillow(path, max_dim, page_index=page_index)


def _hide_folder_windows(folder: Path) -> None:
    if sys.platform != "win32":
        return
    try:
        FILE_ATTRIBUTE_HIDDEN = 0x02
        ctypes.windll.kernel32.SetFileAttributesW(str(folder), FILE_ATTRIBUTE_HIDDEN)
    except Exception:
        pass


def _appdata_cache_file_for(path: str, mtime_ns: int, size: int, max_dim: int) -> Path:
    key = f"{os.path.normcase(os.path.abspath(path))}|{mtime_ns}|{size}|{max_dim}"
    digest = hashlib.sha1(key.encode("utf-8", errors="replace")).hexdigest()
    sub = get_cache_dir() / digest[:2]
    sub.mkdir(parents=True, exist_ok=True)
    return sub / f"{digest}.png"


def _local_cache_file_for(path: str, mtime_ns: int, size: int, max_dim: int, create_dir: bool = False) -> Optional[Path]:
    """Portable per-folder cache file keyed by filename + mtime + size (independent of drive/path)."""
    p = Path(path)
    cache_dir = p.parent / LOCAL_CACHE_DIR_NAME
    if create_dir and not cache_dir.exists():
        try:
            cache_dir.mkdir(exist_ok=True)
            _hide_folder_windows(cache_dir)
        except OSError:
            return None
    elif not cache_dir.is_dir():
        return None
    key = f"{p.name.lower()}|{mtime_ns}|{size}|{max_dim}"
    digest = hashlib.sha1(key.encode("utf-8", errors="replace")).hexdigest()
    return cache_dir / f"{digest}.png"


def clear_folder_cache(folder: str) -> bool:
    """Remove the portable thumbnail cache directory inside `folder`, if present."""
    cache_dir = Path(folder) / LOCAL_CACHE_DIR_NAME
    if not cache_dir.is_dir():
        return False
    try:
        shutil.rmtree(cache_dir)
        return True
    except OSError:
        return False


class _ThumbSignals(QObject):
    finished = Signal(int, str, QImage)  # generation, path, image


class _ThumbTask(QRunnable):
    def __init__(self, generation: int, path: str, max_dim: int, cache_mode: str, signals: _ThumbSignals):
        super().__init__()
        self.generation = generation
        self.path = path
        self.max_dim = max_dim
        self.cache_mode = cache_mode
        self.signals = signals

    def run(self) -> None:
        try:
            st = os.stat(self.path)
            local_cache = (
                _local_cache_file_for(self.path, st.st_mtime_ns, st.st_size, self.max_dim, create_dir=False)
                if self.cache_mode == "folder"
                else None
            )
            if local_cache is not None and local_cache.is_file():
                cached = QImage(str(local_cache))
                if not cached.isNull():
                    self.signals.finished.emit(self.generation, self.path, cached)
                    return

            appdata_cache = _appdata_cache_file_for(self.path, st.st_mtime_ns, st.st_size, self.max_dim)
            if appdata_cache.is_file():
                cached = QImage(str(appdata_cache))
                if not cached.isNull():
                    # If user switched to folder mode, mirror into folder cache opportunistically
                    if self.cache_mode == "folder":
                        target = _local_cache_file_for(self.path, st.st_mtime_ns, st.st_size, self.max_dim, create_dir=True)
                        if target is not None:
                            try:
                                cached.save(str(target), "PNG")
                            except Exception:
                                pass
                    self.signals.finished.emit(self.generation, self.path, cached)
                    return

            qimg, _ = decode_media(self.path, max_dim=self.max_dim, high_quality=False)
            if qimg is not None and not qimg.isNull():
                saved_local = False
                if self.cache_mode == "folder":
                    target = _local_cache_file_for(self.path, st.st_mtime_ns, st.st_size, self.max_dim, create_dir=True)
                    if target is not None:
                        try:
                            saved_local = bool(qimg.save(str(target), "PNG"))
                        except Exception:
                            saved_local = False
                if not saved_local:
                    try:
                        qimg.save(str(appdata_cache), "PNG")
                    except Exception:
                        pass
                self.signals.finished.emit(self.generation, self.path, qimg)
            else:
                self.signals.finished.emit(self.generation, self.path, QImage())
        except Exception:
            self.signals.finished.emit(self.generation, self.path, QImage())


class _PreviewSignals(QObject):
    finished = Signal(int, str, int, QImage, object)  # token, path, page_index, image, MediaMetadata


class _PreviewTask(QRunnable):
    def __init__(self, token: int, path: str, max_dim: int, page_index: int, signals: _PreviewSignals):
        super().__init__()
        self.token = token
        self.path = path
        self.max_dim = max_dim
        self.page_index = page_index
        self.signals = signals

    def run(self) -> None:
        try:
            qimg, meta = decode_media(self.path, max_dim=self.max_dim, high_quality=True, page_index=self.page_index)
            self.signals.finished.emit(
                self.token,
                self.path,
                self.page_index,
                qimg if qimg is not None else QImage(),
                meta,
            )
        except Exception:
            self.signals.finished.emit(self.token, self.path, self.page_index, QImage(), MediaMetadata())


class ThumbnailManager(QObject):
    """Manages asynchronous thumbnail and preview generation."""

    thumbnail_ready = Signal(str, QImage)
    preview_ready = Signal(str, int, QImage, object)

    def __init__(self, cache_mode: str = "folder", parent: Optional[QObject] = None):
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(2, min(8, (os.cpu_count() or 4))))
        self._cache_mode = cache_mode
        self._generation = 0
        self._preview_token = 0
        self._in_flight: set[str] = set()
        self._mem_cache: Dict[str, QImage] = {}
        self._max_mem_items = 600

        self._thumb_signals = _ThumbSignals()
        self._thumb_signals.finished.connect(self._on_thumb_finished)

        self._preview_signals = _PreviewSignals()
        self._preview_signals.finished.connect(self._on_preview_finished)

    def set_cache_mode(self, mode: str) -> None:
        self._cache_mode = mode if mode in ("folder", "appdata") else "folder"

    def clear_memory_cache(self) -> None:
        self._mem_cache.clear()

    def reset_folder(self) -> None:
        """Invalidate pending thumbnail tasks when switching folders."""
        self._generation += 1
        self._in_flight.clear()
        self._pool.clear()

    def get_cached(self, path: str) -> Optional[QImage]:
        return self._mem_cache.get(path)

    def request_thumbnail(self, path: str, max_dim: int = 256) -> None:
        if path in self._mem_cache or path in self._in_flight:
            return
        self._in_flight.add(path)
        task = _ThumbTask(self._generation, path, max_dim, self._cache_mode, self._thumb_signals)
        self._pool.start(task)

    def request_preview(self, path: str, max_dim: int = 1200, page_index: int = 0) -> None:
        self._preview_token += 1
        task = _PreviewTask(self._preview_token, path, max_dim, page_index, self._preview_signals)
        self._pool.start(task)

    def _on_thumb_finished(self, generation: int, path: str, image: QImage) -> None:
        if generation != self._generation:
            return
        self._in_flight.discard(path)
        if len(self._mem_cache) >= self._max_mem_items:
            # Drop oldest quarter
            for k in list(self._mem_cache.keys())[: self._max_mem_items // 4]:
                self._mem_cache.pop(k, None)
        self._mem_cache[path] = image
        self.thumbnail_ready.emit(path, image)

    def _on_preview_finished(self, token: int, path: str, page_index: int, image: QImage, meta: object) -> None:
        if token != self._preview_token:
            return
        self.preview_ready.emit(path, page_index, image, meta)
