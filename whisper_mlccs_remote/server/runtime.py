from __future__ import annotations

import shutil
from pathlib import Path


RUNTIME_ENTRIES = ("faster-whisper-xxl.exe", "ffmpeg.exe", "_xxl_data", "_models")


def copy_runtime(source_bin: str | Path, target_bin: str | Path, overwrite: bool = False) -> list[Path]:
    source = Path(source_bin)
    target = Path(target_bin)
    if not source.exists():
        raise FileNotFoundError(f"Runtime source does not exist: {source}")
    target.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for name in RUNTIME_ENTRIES:
        src = source / name
        dst = target / name
        if not src.exists():
            raise FileNotFoundError(f"Missing runtime entry: {src}")
        if dst.exists():
            if not overwrite:
                copied.append(dst)
                continue
            if dst.is_dir():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        copied.append(dst)
    return copied


def list_models(model_dir: str | Path) -> list[dict[str, str]]:
    root = Path(model_dir)
    if not root.exists():
        return []
    models: list[dict[str, str]] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "model.bin").exists():
            name = child.name
            if name.startswith("faster-whisper-"):
                name = name[len("faster-whisper-"):]
            models.append({"name": name, "path": str(child), "status": "ready"})
    return models


def import_model(source_dir: str | Path, model_dir: str | Path, name: str | None = None, overwrite: bool = False) -> Path:
    source = Path(source_dir)
    if not (source / "model.bin").exists():
        raise FileNotFoundError(f"model.bin not found in {source}")
    model_name = name or source.name
    if not model_name.startswith("faster-whisper-"):
        model_name = f"faster-whisper-{model_name}"
    target = Path(model_dir) / model_name
    if target.exists():
        if not overwrite:
            raise FileExistsError(f"Model already exists: {target}")
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target)
    return target

