from __future__ import annotations

AUTH_HEADER = "X-MLCCS-Key-Hash"
CHUNK_SIZE = 4 * 1024 * 1024
SUPPORTED_FORMATS = ("json", "vtt", "srt", "lrc", "txt", "tsv", "all")
DISPLAY_FORMATS = (
    "json",
    "vtt",
    "srt",
    "lrc",
    "txt (with timestamps)",
    "txt (sentences only)",
    "tsv",
    "all",
)


UNSAFE_EXTRA_FLAGS = {
    "--model",
    "-m",
    "--model_dir",
    "--output_dir",
    "-o",
    "--output_format",
    "--ffmpeg_path",
    "--device_index",
    "--help",
    "-h",
    "--version",
}


EVENT_QUEUED = "queued"
EVENT_UPLOAD_PROGRESS = "upload_progress"
EVENT_STARTED = "started"
EVENT_STDOUT = "stdout"
EVENT_STDERR = "stderr"
EVENT_OUTPUT = "output"
EVENT_COMPLETED = "completed"
EVENT_FAILED = "failed"
EVENT_CANCELLED = "cancelled"
EVENT_CLEANED = "cleaned"

