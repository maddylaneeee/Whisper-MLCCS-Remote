# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path


PROJECT_DIR = Path(SPECPATH).resolve().parents[0]
FFMPEG_PATH = PROJECT_DIR / "server" / "runtime" / "bin" / "ffmpeg.exe"
DATAS = [(str(FFMPEG_PATH), "bin")] if FFMPEG_PATH.exists() else []

a = Analysis(
    [str(PROJECT_DIR / "whisper_mlccs_remote" / "client" / "app.py")],
    pathex=[str(PROJECT_DIR)],
    binaries=[],
    datas=DATAS,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["fastapi", "uvicorn"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Whisper-MLCCS-Remote-Client",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)
