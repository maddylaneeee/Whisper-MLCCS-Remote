import pytest

from whisper_mlccs_remote.common.options import TranscriptionOptions, UnsafeExtraArgsError, build_whisper_command


def test_build_command_maps_reference_options(tmp_path):
    opts = TranscriptionOptions.from_mapping({
        "model": "large-v3-turbo",
        "language": "zh",
        "output_formats": ["srt", "txt (with timestamps)"],
        "word_timestamps": True,
        "highlight_words": True,
        "vad": {"enabled": True, "method": "silero_v4_fw", "threshold": 0.4},
        "diarization": {"enabled": True, "backend": "pyannote_v3.1", "num_speakers": 2},
    })
    cmd = build_whisper_command("fw.exe", "input.mp4", tmp_path, tmp_path / "_models", opts)
    assert cmd[:2] == ["fw.exe", "input.mp4"]
    assert "-m" in cmd and "large-v3-turbo" in cmd
    assert "-l" in cmd and "zh" in cmd
    assert "--output_format" in cmd
    assert "srt" in cmd and "txt" in cmd
    assert "--word_timestamps" in cmd
    assert "--highlight_words" in cmd
    assert "--vad_method" in cmd
    assert "--diarize" in cmd
    assert "--num_speakers" in cmd


def test_blocks_unsafe_extra_args(tmp_path):
    opts = TranscriptionOptions(extra_cli_args="--output_dir C:\\bad")
    with pytest.raises(UnsafeExtraArgsError):
        build_whisper_command("fw.exe", "input.mp4", tmp_path, tmp_path / "_models", opts)


def test_cpu_float16_becomes_float32(tmp_path):
    opts = TranscriptionOptions(device="cpu", compute_type="float16")
    cmd = build_whisper_command("fw.exe", "input.mp4", tmp_path, tmp_path / "_models", opts)
    idx = cmd.index("--compute_type")
    assert cmd[idx + 1] == "float32"

