from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


def project_root() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        return exe_dir.parent if exe_dir.name.lower() == "dist" else exe_dir
    return Path(__file__).resolve().parents[2]


PROJECT_ROOT = project_root()


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8765
    runtime_bin: str = str(PROJECT_ROOT / "server" / "runtime" / "bin")
    model_dir: str = str(PROJECT_ROOT / "server" / "runtime" / "bin" / "_models")
    work_dir: str = str(PROJECT_ROOT / "server" / "data" / "jobs")
    key_file: str = str(PROJECT_ROOT / "server" / "config" / "keys.txt")
    cert_dir: str = str(PROJECT_ROOT / "server" / "cert")
    debug_retain_failed_media: bool = False
    chunk_size: int = 4 * 1024 * 1024

    @property
    def executable_path(self) -> Path:
        return Path(self.runtime_bin) / "faster-whisper-xxl.exe"

    @property
    def ffmpeg_path(self) -> Path:
        return Path(self.runtime_bin) / "ffmpeg.exe"


def default_config_path() -> Path:
    return PROJECT_ROOT / "server" / "config" / "server.json"


def load_config(path: str | Path | None = None) -> ServerConfig:
    config_path = Path(path) if path else default_config_path()
    config = ServerConfig()
    if config_path.exists():
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        for key, value in payload.items():
            if hasattr(config, key):
                setattr(config, key, value)
    return config


def save_config(config: ServerConfig, path: str | Path | None = None) -> Path:
    config_path = Path(path) if path else default_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")
    return config_path


def ensure_server_dirs(config: ServerConfig) -> None:
    for path in (config.work_dir, config.key_file, config.cert_dir):
        target = Path(path)
        if target.suffix:
            target.parent.mkdir(parents=True, exist_ok=True)
        else:
            target.mkdir(parents=True, exist_ok=True)
