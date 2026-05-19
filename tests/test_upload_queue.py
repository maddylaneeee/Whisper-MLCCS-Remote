import asyncio

import pytest

from whisper_mlccs_remote.common.options import TranscriptionOptions
from whisper_mlccs_remote.server.config import ServerConfig
from whisper_mlccs_remote.server.job_queue import JobManager


def test_chunk_upload_offset_and_finalize(tmp_path):
    async def scenario():
        config = ServerConfig(work_dir=str(tmp_path / "jobs"))
        manager = JobManager(config)
        job = await manager.create_upload_job("sample.mp4", 6, "", TranscriptionOptions())
        await manager.append_chunk(job.id, 0, b"abc")
        with pytest.raises(ValueError):
            await manager.append_chunk(job.id, 0, b"bad")
        await manager.append_chunk(job.id, 3, b"def")
        await manager.finalize_upload(job.id)
        assert job.input_path.exists()
        assert job.input_path.read_bytes() == b"abcdef"

    asyncio.run(scenario())
