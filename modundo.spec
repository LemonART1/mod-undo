# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Mod Undo."""
from pathlib import Path

root = Path(SPECPATH).resolve()

analysis = Analysis(
    [str(root / "packaging" / "modundo_entry.py")],
    pathex=[str(root / "src")],
    binaries=[],
    datas=[(str(root / "src" / "modundo" / "web"), "modundo/web")],
    hiddenimports=["tkinter", "tkinter.filedialog"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(analysis.pure, analysis.zipped_data)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="ModUndo",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    analysis.binaries,
    analysis.zipfiles,
    analysis.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ModUndo",
)
