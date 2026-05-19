# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path


PROJECT_DIR = Path(SPECPATH).resolve().parents[0]
FFMPEG_PATH = PROJECT_DIR / "server" / "runtime" / "bin" / "ffmpeg.exe"
LOGO_DIR = PROJECT_DIR / "resources" / "logo"
ICON_PATH = LOGO_DIR / "MLCCS_audio_cloud_logo.ico"
DATAS = []
if FFMPEG_PATH.exists():
    DATAS.append((str(FFMPEG_PATH), "bin"))
if LOGO_DIR.exists():
    DATAS.append((str(LOGO_DIR), "resources/logo"))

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
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)
