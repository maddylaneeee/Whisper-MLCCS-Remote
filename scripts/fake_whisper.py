from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("input")
    parser.add_argument("-m", "--model", default="tiny")
    parser.add_argument("--output_dir", required=True)
    parser.add_argument("--output_format", nargs="+", default=["srt"])
    parser.add_argument("--model_dir")
    parser.add_argument("--task")
    parser.add_argument("-l", "--language")
    parser.add_argument("--compute_type")
    parser.add_argument("--device")
    parser.add_argument("--temperature")
    parser.add_argument("--beam_size")
    parser.add_argument("--best_of")
    parser.add_argument("--patience")
    parser.add_argument("--initial_prompt")
    parser.add_argument("--vad_method")
    parser.add_argument("--vad_device")
    parser.add_argument("--vad_threshold")
    parser.add_argument("--vad_min_speech_duration_ms")
    parser.add_argument("--diarize")
    parser.add_argument("--diarize_device")
    parser.add_argument("--num_speakers")
    parser.add_argument("--min_speakers")
    parser.add_argument("--max_speakers")
    parser.add_argument("--diarize_only", action="store_true")
    parser.add_argument("--return_embeddings", action="store_true")
    parser.add_argument("--ff_mp3", action="store_true")
    parser.add_argument("--word_timestamps")
    parser.add_argument("--highlight_words")
    _args, _unknown = parser.parse_known_args()
    for line in (
        "[00:00.000 --> 00:01.000] hello",
        "[00:01.000 --> 00:02.000] world",
    ):
        print(line, flush=True)
        time.sleep(0.05)
    output_dir = Path(_args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    formats = ["srt", "vtt", "json", "lrc", "txt", "tsv"] if "all" in _args.output_format else _args.output_format
    for fmt in formats:
        path = output_dir / f"{Path(_args.input).stem}.{fmt}"
        path.write_text("fake transcript\n", encoding="utf-8")
        print(f"Subtitles are written to {path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

