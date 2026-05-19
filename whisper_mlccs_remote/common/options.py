from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .protocol import UNSAFE_EXTRA_FLAGS


class UnsafeExtraArgsError(ValueError):
    pass


@dataclass
class AudioPreprocessOptions:
    enabled: bool = False
    convert_to_mp3: bool = False
    keep_preprocessed: bool = False
    gain_db: float = 0.0
    normalize_loudness: bool = False
    target_lufs: float = -16.0
    limit_true_peak: bool = True
    true_peak_db: float = -1.5
    target_lra: float = 11.0


@dataclass
class DiarizationOptions:
    enabled: bool = False
    backend: str = "pyannote_v3.1"
    device: str = "auto"
    num_speakers: int = 0
    min_speakers: int = 0
    max_speakers: int = 0
    diarize_only: bool = False
    return_embeddings: bool = False


@dataclass
class VadOptions:
    enabled: bool = False
    method: str = "silero_v4_fw"
    device: str = "auto"
    threshold: float = 0.5
    min_speech_duration_ms: int = 250


@dataclass
class TranscriptionOptions:
    model: str = "large-v3-turbo"
    task: str = "transcribe"
    language: str = "auto"
    compute_type: str = "float16"
    device: str = "cuda"
    temperature: float = 0.0
    beam_size: int = 5
    best_of: int = 5
    patience: float = 1.0
    initial_prompt: str = ""
    output_formats: list[str] = field(default_factory=lambda: ["srt"])
    word_timestamps: bool = False
    highlight_words: bool = False
    vad: VadOptions = field(default_factory=VadOptions)
    diarization: DiarizationOptions = field(default_factory=DiarizationOptions)
    audio: AudioPreprocessOptions = field(default_factory=AudioPreprocessOptions)
    extra_cli_args: str = ""

    @classmethod
    def from_mapping(cls, payload: dict[str, Any] | None) -> "TranscriptionOptions":
        payload = payload or {}
        vad = VadOptions(**{k: v for k, v in (payload.get("vad") or {}).items() if k in VadOptions.__dataclass_fields__})
        diarization = DiarizationOptions(**{
            k: v for k, v in (payload.get("diarization") or {}).items() if k in DiarizationOptions.__dataclass_fields__
        })
        audio = AudioPreprocessOptions(**{
            k: v for k, v in (payload.get("audio") or {}).items() if k in AudioPreprocessOptions.__dataclass_fields__
        })
        allowed = {k for k in cls.__dataclass_fields__ if k not in {"vad", "diarization", "audio"}}
        values = {k: v for k, v in payload.items() if k in allowed}
        values["vad"] = vad
        values["diarization"] = diarization
        values["audio"] = audio
        return cls(**values)

    def to_mapping(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "task": self.task,
            "language": self.language,
            "compute_type": self.compute_type,
            "device": self.device,
            "temperature": self.temperature,
            "beam_size": self.beam_size,
            "best_of": self.best_of,
            "patience": self.patience,
            "initial_prompt": self.initial_prompt,
            "output_formats": list(self.output_formats),
            "word_timestamps": self.word_timestamps,
            "highlight_words": self.highlight_words,
            "vad": self.vad.__dict__.copy(),
            "diarization": self.diarization.__dict__.copy(),
            "audio": self.audio.__dict__.copy(),
            "extra_cli_args": self.extra_cli_args,
        }


def parse_extra_args(extra_cli_args: str) -> list[str]:
    if not extra_cli_args.strip():
        return []
    tokens = shlex.split(extra_cli_args, posix=False)
    unsafe = []
    for token in tokens:
        name = token.split("=", 1)[0]
        if name in UNSAFE_EXTRA_FLAGS:
            unsafe.append(name)
    if unsafe:
        joined = ", ".join(sorted(set(unsafe)))
        raise UnsafeExtraArgsError(f"Extra CLI args cannot override managed options: {joined}")
    return tokens


def normalize_output_formats(formats: list[str] | tuple[str, ...] | None) -> tuple[list[str], list[str]]:
    selected = list(formats or ["srt"])
    if "all" in selected:
        return ["all"], ["all"]
    cli_formats: list[str] = []
    display_formats: list[str] = []
    for fmt in selected:
        if fmt == "txt (with timestamps)":
            cli_formats.append("txt")
            display_formats.append(fmt)
        elif fmt == "txt (sentences only)":
            cli_formats.append("txt")
            display_formats.append(fmt)
        elif fmt:
            cli_formats.append(fmt)
            display_formats.append(fmt)
    if not cli_formats:
        cli_formats = ["srt"]
        display_formats = ["srt"]
    return cli_formats, display_formats


def build_whisper_command(
    executable_path: str | Path,
    input_path: str | Path,
    output_dir: str | Path,
    model_dir: str | Path,
    options: TranscriptionOptions,
) -> list[str]:
    device = options.device or "cuda"
    compute_type = options.compute_type or "float16"
    if device == "cpu" and compute_type in {"float16", "int8_float16", "int8_bfloat16", "bfloat16"}:
        compute_type = "float32"

    command = [str(executable_path), str(input_path)]
    managed: list[tuple[str, str | None]] = [
        ("-m", options.model or "large-v3-turbo"),
        ("--task", options.task or "transcribe"),
        ("-l", None if options.language in {"", "auto", None} else options.language),
        ("--compute_type", compute_type),
        ("--device", device),
        ("--temperature", str(options.temperature) if float(options.temperature or 0) > 0 else None),
        ("--beam_size", str(options.beam_size) if int(options.beam_size or 5) != 5 else None),
        ("--best_of", str(options.best_of) if int(options.best_of or 5) != 5 else None),
        ("--patience", str(options.patience) if float(options.patience or 1.0) != 1.0 else None),
        ("--initial_prompt", options.initial_prompt or None),
        ("--model_dir", str(model_dir)),
        ("--output_dir", str(output_dir)),
    ]

    if options.vad.enabled:
        managed.extend([
            ("--vad_method", options.vad.method or "silero_v4_fw"),
            ("--vad_device", None if options.vad.device in {"", "auto", None} else options.vad.device),
            ("--vad_threshold", str(options.vad.threshold)),
            ("--vad_min_speech_duration_ms", str(options.vad.min_speech_duration_ms)),
        ])

    if options.diarization.enabled:
        diar = options.diarization
        managed.append(("--diarize", diar.backend or "pyannote_v3.1"))
        if diar.device and diar.device != "auto":
            managed.append(("--diarize_device", diar.device))
        if int(diar.num_speakers or 0) > 0:
            managed.append(("--num_speakers", str(diar.num_speakers)))
        else:
            if int(diar.min_speakers or 0) > 0:
                managed.append(("--min_speakers", str(diar.min_speakers)))
            if int(diar.max_speakers or 0) > 0:
                managed.append(("--max_speakers", str(diar.max_speakers)))

    for option, value in managed:
        if value is not None:
            command.extend([option, str(value)])

    if options.audio.convert_to_mp3:
        command.append("--ff_mp3")
    if options.diarization.enabled and options.diarization.diarize_only:
        command.append("--diarize_only")
    if options.diarization.enabled and options.diarization.return_embeddings:
        command.append("--return_embeddings")

    cli_formats, _ = normalize_output_formats(options.output_formats)
    if options.diarization.enabled and "all" not in cli_formats and "json" in cli_formats and not {"srt", "txt"} & set(cli_formats):
        cli_formats.append("srt")
    if options.word_timestamps and ("lrc" in cli_formats or "all" in cli_formats) and "json" not in cli_formats and "all" not in cli_formats:
        cli_formats.append("json")
    command.extend(["--output_format", *cli_formats])
    if options.word_timestamps:
        command.extend(["--word_timestamps", "True"])
    if options.highlight_words:
        command.extend(["--highlight_words", "True"])
    command.extend(parse_extra_args(options.extra_cli_args))
    return command


def build_ffmpeg_preprocess_command(ffmpeg_path: str | Path, input_path: str | Path, output_path: str | Path, audio: AudioPreprocessOptions) -> list[str]:
    filters: list[str] = []
    if abs(float(audio.gain_db or 0.0)) > 0.01:
        filters.append(f"volume={float(audio.gain_db):.1f}dB")
    if audio.normalize_loudness:
        peak = f":TP={float(audio.true_peak_db):.1f}" if audio.limit_true_peak else ""
        filters.append(f"loudnorm=I={float(audio.target_lufs):.1f}:LRA={float(audio.target_lra):.1f}{peak}")
    command = [str(ffmpeg_path), "-y", "-i", str(input_path), "-vn"]
    if filters:
        command.extend(["-af", ",".join(filters)])
    command.extend(["-ar", "16000", "-ac", "1", str(output_path)])
    return command

