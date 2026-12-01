"""Entry shim for PyInstaller so relative package imports work cleanly."""

from patchybrowser.main import main

if __name__ == "__main__":
    raise SystemExit(main())
