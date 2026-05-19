from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def settings_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    path = Path(base) / "Whisper-MLCCS-Remote"
    path.mkdir(parents=True, exist_ok=True)
    return path


def settings_path() -> Path:
    return settings_dir() / "client.json"


def load_settings() -> dict[str, Any]:
    path = settings_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(payload: dict[str, Any]) -> None:
    settings_path().write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

