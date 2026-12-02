<img src="patchybrowser/assets/patchdeck.png" width="84" height="84" alt="PatchDeck icon">

# PatchDeck

A fast, free, Adobe Bridge-style companion file & image browser built for working alongside **[Patchy Image Editor](https://github.com/SethRobinson/Patchy)** — created out of the need for an Adobe Bridge workflow without an Adobe subscription.

![PatchDeck screenshot](screenshot.png)

## Features

- **Multi-format Thumbnails & Live Preview:** Fast background-threaded thumbnails and high-resolution previews for **Camera RAW** (`.cr2`, `.cr3`, `.nef`, `.arw`, `.dng`, `.raf`, `.orf`, `.rw2`, `.pef`, etc. via `rawpy`/LibRaw), **PSD/PSB** (instant embedded-thumbnail extraction + `psd-tools` fallback), **TIF/TIFF** (16-bit, CMYK, multi-page), **PDF** (multi-page navigation via `pypdfium2`), **SVG**, **KRA**, **ORA**, and standard image formats (PNG, JPG, WebP, GIF, BMP, ICO, etc.).
- **Portable Per-Folder Cache (`.patchdeck_thumbs`):** Thumbnails, star ratings, and color labels are stored in a hidden `.patchdeck_thumbs` folder beside your images (with automatic AppData fallback for read-only folders), so they travel with your folders across drives and Windows installs.
- **Native Windows OS Theme:** Follows Windows Light/Dark mode automatically (including native Windows 10/11 titlebars) and switches live when your OS theme changes.
- **Multi-Select & Multiple Editors:** Double-click or press `Enter` to open one or many selected files straight into **Patchy** (or any default editor). Right-click for **Open With**, **Set Default Editor**, and **Manage Editors...** (with auto-detection for Patchy, GIMP, Krita, Inkscape, Paint.NET, Blender, etc.). Drag-and-drop thumbnails directly onto Patchy's canvas.
- **Bridge-Style Organization:**
  - **Favorites** sidebar + **Folder Tree** + **Remember Last Folder on Startup** + customizable **Folder Icon Color**.
  - **Star Ratings (`0`–`5`)** and **Color Labels (`6`–`9`)** with filter & sort support.
  - **Batch Rename (`F2`)** with live preview and collision detection.
  - **Copy / Move to Folder** (with 1-click Favorites targets) and **Cut / Copy / Paste (`Ctrl+X` / `Ctrl+C` / `Ctrl+V`)** that preserve ratings & color labels.
  - **Global Hotkey (`Ctrl+Alt+B`)** to summon or hide the browser from anywhere on Windows, plus an **Always on Top** toggle.

## Running from Source

Requires Python 3.11+ and [`uv`](https://docs.astral.sh/uv/) (or `pip`):

```powershell
uv venv --python 3.12
uv pip install PySide6 Pillow psd-tools pypdfium2
```

Then double-click **`run.bat`** (or run `.venv\Scripts\python.exe -m patchybrowser.main`).

## License

Licensed under the [MIT License](LICENSE).
