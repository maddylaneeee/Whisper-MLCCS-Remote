from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from whisper_mlccs_remote.common.options import (
    TranscriptionOptions,
    build_ffmpeg_preprocess_command,
    build_whisper_command,
)
from whisper_mlccs_remote.common.protocol import (
    EVENT_CANCELLED,
    EVENT_CLEANED,
    EVENT_COMPLETED,
    EVENT_FAILED,
    EVENT_OUTPUT,
    EVENT_QUEUED,
    EVENT_STARTED,
    EVENT_STDERR,
    EVENT_STDOUT,
    EVENT_UPLOAD_PROGRESS,
)

from .config import ServerConfig


@dataclass
class Job:
    id: str
    source_kind: str
    filename: str
    options: TranscriptionOptions
    work_dir: Path
    total_size: int = 0
    expected_sha256: str = ""
    status: str = "created"
    upload_offset: int = 0
    input_path: Path | None = None
    output_dir: Path | None = None
    outputs: list[str] = field(default_factory=list)
    error: str = ""
    created_at: float = field(default_factory=time.time)
    process: asyncio.subprocess.Process | None = None
    subscribers: list[asyncio.Queue[dict[str, Any]]] = field(default_factory=list)

    @property
    def upload_path(self) -> Path:
        return self.work_dir / "upload.part"

    @property
    def metadata_path(self) -> Path:
        return self.work_dir / "job.json"

    def public_state(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "source_kind": self.source_kind,
            "filename": self.filename,
            "total_size": self.total_size,
            "upload_offset": self.upload_offset,
            "outputs": list(self.outputs),
            "error": self.error,
            "created_at": self.created_at,
        }


class JobManager:
    def __init__(self, config: ServerConfig) -> None:
        self.config = config
        self.jobs: dict[str, Job] = {}
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.worker_task: asyncio.Task | None = None
        self.lock = asyncio.Lock()

    def start(self) -> None:
        if self.worker_task is None or self.worker_task.done():
            self.worker_task = asyncio.create_task(self._worker_loop())

    async def stop(self) -> None:
        if self.worker_task:
            self.worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.worker_task

    async def create_upload_job(self, filename: str, total_size: int, expected_sha256: str, options: TranscriptionOptions) -> Job:
        job_id = uuid.uuid4().hex
        work_dir = Path(self.config.work_dir) / job_id
        work_dir.mkdir(parents=True, exist_ok=True)
        job = Job(
            id=job_id,
            source_kind="upload",
            filename=Path(filename).name,
            total_size=max(0, int(total_size or 0)),
            expected_sha256=expected_sha256 or "",
            options=options,
            work_dir=work_dir,
            output_dir=work_dir / "output",
        )
        job.output_dir.mkdir(parents=True, exist_ok=True)
        self.jobs[job_id] = job
        self._save_metadata(job)
        return job

    async def create_local_job(self, source: str, source_kind: str, options: TranscriptionOptions) -> Job:
        job_id = uuid.uuid4().hex
        work_dir = Path(self.config.work_dir) / job_id
        work_dir.mkdir(parents=True, exist_ok=True)
        name = Path(source).name if source_kind == "path" else "remote-url"
        job = Job(
            id=job_id,
            source_kind=source_kind,
            filename=name,
            options=options,
            work_dir=work_dir,
            input_path=Path(source) if source_kind == "path" else None,
            output_dir=work_dir / "output",
        )
        job.output_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / "source.txt").write_text(source, encoding="utf-8")
        self.jobs[job_id] = job
        self._save_metadata(job)
        await self.enqueue(job_id)
        return job

    async def append_chunk(self, job_id: str, offset: int, data: bytes) -> Job:
        job = self.require_job(job_id)
        if job.source_kind != "upload":
            raise ValueError("Job is not an upload job.")
        current = job.upload_path.stat().st_size if job.upload_path.exists() else 0
        if offset != current:
            raise ValueError(f"Upload offset mismatch. Expected {current}, got {offset}.")
        with job.upload_path.open("ab") as handle:
            handle.write(data)
        job.upload_offset = current + len(data)
        job.status = "uploading"
        self._save_metadata(job)
        await self.publish(job, EVENT_UPLOAD_PROGRESS, offset=job.upload_offset, total=job.total_size)
        return job

    async def finalize_upload(self, job_id: str) -> Job:
        job = self.require_job(job_id)
        if not job.upload_path.exists():
            raise FileNotFoundError("No uploaded data found.")
        actual_size = job.upload_path.stat().st_size
        if job.total_size and actual_size != job.total_size:
            raise ValueError(f"Upload incomplete. Expected {job.total_size}, got {actual_size}.")
        if job.expected_sha256:
            digest = self._sha256_path(job.upload_path)
            if digest.lower() != job.expected_sha256.lower():
                raise ValueError("Upload SHA-256 mismatch.")
        safe_name = Path(job.filename).name or "input.media"
        final_path = job.work_dir / safe_name
        if final_path.exists():
            final_path.unlink()
        job.upload_path.replace(final_path)
        job.input_path = final_path
        job.upload_offset = actual_size
        await self.enqueue(job_id)
        return job

    async def enqueue(self, job_id: str) -> None:
        job = self.require_job(job_id)
        job.status = "queued"
        self._save_metadata(job)
        await self.publish(job, EVENT_QUEUED, position=self.queue.qsize() + 1)
        await self.queue.put(job_id)

    async def subscribe(self, job_id: str) -> asyncio.Queue[dict[str, Any]]:
        job = self.require_job(job_id)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        job.subscribers.append(queue)
        await queue.put({"type": "state", "job": job.public_state()})
        return queue

    def unsubscribe(self, job_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        job = self.jobs.get(job_id)
        if job and queue in job.subscribers:
            job.subscribers.remove(queue)

    async def cancel(self, job_id: str) -> Job:
        job = self.require_job(job_id)
        job.status = "cancelled"
        if job.process and job.process.returncode is None:
            job.process.terminate()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(job.process.wait(), timeout=2)
            if job.process.returncode is None:
                job.process.kill()
        self._save_metadata(job)
        await self.publish(job, EVENT_CANCELLED)
        return job

    async def cleanup(self, job_id: str) -> Job:
        job = self.require_job(job_id)
        keep = job.metadata_path.read_text(encoding="utf-8") if job.metadata_path.exists() else json.dumps(job.public_state())
        for child in list(job.work_dir.iterdir()):
            if child.name == "job.json":
                continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        (job.work_dir / "job.json").write_text(keep, encoding="utf-8")
        job.status = "cleaned"
        job.input_path = None
        job.outputs.clear()
        self._save_metadata(job)
        await self.publish(job, EVENT_CLEANED)
        return job

    def require_job(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if not job:
            raise KeyError(f"Unknown job: {job_id}")
        return job

    def service_status(self) -> dict[str, Any]:
        running = [job for job in self.jobs.values() if job.status == "running"]
        queued = [job for job in self.jobs.values() if job.status == "queued"]
        uploading = [job for job in self.jobs.values() if job.status == "uploading"]
        return {
            "state": "busy" if running or queued else "idle",
            "busy": bool(running or queued),
            "running": len(running),
            "queued": len(queued),
            "uploading": len(uploading),
            "active_job_id": running[0].id if running else "",
        }

    async def publish(self, job: Job, event_type: str, **payload: Any) -> None:
        event = {"type": event_type, "job_id": job.id, "time": time.time(), **payload}
        for queue in list(job.subscribers):
            await queue.put(event)

    async def _worker_loop(self) -> None:
        while True:
            job_id = await self.queue.get()
            job = self.jobs.get(job_id)
            if not job or job.status == "cancelled":
                self.queue.task_done()
                continue
            try:
                await self._run_job(job)
            finally:
                self.queue.task_done()

    async def _run_job(self, job: Job) -> None:
        job.status = "running"
        self._save_metadata(job)
        await self.publish(job, EVENT_STARTED)
        try:
            input_path = await self._prepare_input(job)
            if job.options.audio.enabled:
                input_path = await self._preprocess_audio(job, input_path)
            command = build_whisper_command(
                self.config.executable_path,
                input_path,
                job.output_dir or job.work_dir,
                self.config.model_dir,
                job.options,
            )
            await self.publish(job, EVENT_STARTED, command=self._redact_command(command))
            await self._run_process(job, command)
            outputs = self._collect_outputs(job)
            job.outputs = outputs
            job.status = "completed"
            self._save_metadata(job)
            for output in outputs:
                await self.publish(job, EVENT_OUTPUT, name=output)
            await self.publish(job, EVENT_COMPLETED, outputs=outputs)
            self._delete_remote_input_after_success(job)
        except Exception as exc:
            job.status = "failed"
            job.error = str(exc)
            self._save_metadata(job)
            await self.publish(job, EVENT_FAILED, error=job.error)
            if not self.config.debug_retain_failed_media:
                self._delete_remote_input_after_success(job)

    async def _prepare_input(self, job: Job) -> Path:
        if job.source_kind == "path":
            if not job.input_path or not job.input_path.exists():
                raise FileNotFoundError(f"Input path not found: {job.input_path}")
            return job.input_path
        if job.source_kind == "upload":
            if not job.input_path or not job.input_path.exists():
                raise FileNotFoundError("Uploaded input is missing.")
            return job.input_path
        if job.source_kind == "url":
            source = (job.work_dir / "source.txt").read_text(encoding="utf-8").strip()
            return await self._download_url(job, source)
        raise ValueError(f"Unsupported source kind: {job.source_kind}")

    async def _download_url(self, job: Job, url: str) -> Path:
        try:
            import yt_dlp
        except ImportError as exc:
            raise RuntimeError("yt-dlp is required for URL submissions.") from exc
        target_template = str(job.work_dir / "downloaded.%(ext)s")

        def _download() -> str:
            with yt_dlp.YoutubeDL({
                "outtmpl": target_template,
                "format": "bestaudio/best",
                "quiet": True,
                "noplaylist": True,
            }) as ydl:
                info = ydl.extract_info(url, download=True)
                return ydl.prepare_filename(info)

        downloaded = await asyncio.to_thread(_download)
        path = Path(downloaded)
        if not path.exists():
            candidates = sorted(job.work_dir.glob("downloaded.*"), key=lambda p: p.stat().st_mtime, reverse=True)
            if not candidates:
                raise FileNotFoundError("yt-dlp completed but no downloaded file was found.")
            path = candidates[0]
        job.input_path = path
        return path

    async def _preprocess_audio(self, job: Job, input_path: Path) -> Path:
        output_path = job.work_dir / f"{input_path.stem}_preprocessed.wav"
        command = build_ffmpeg_preprocess_command(self.config.ffmpeg_path, input_path, output_path, job.options.audio)
        await self.publish(job, EVENT_STARTED, command=self._redact_command(command), phase="preprocess")
        await self._run_process(job, command)
        if not output_path.exists():
            raise FileNotFoundError("Audio preprocessing did not create an output file.")
        if not job.options.audio.keep_preprocessed and job.source_kind == "upload":
            input_path.unlink(missing_ok=True)
        return output_path

    async def _run_process(self, job: Job, command: list[str]) -> None:
        env = os.environ.copy()
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        job.process = process
        await asyncio.gather(
            self._stream_pipe(job, process.stdout, EVENT_STDOUT),
            self._stream_pipe(job, process.stderr, EVENT_STDERR),
        )
        code = await process.wait()
        job.process = None
        if job.status == "cancelled":
            raise RuntimeError("Job cancelled.")
        if code != 0:
            raise RuntimeError(f"Process exited with code {code}.")

    async def _stream_pipe(self, job: Job, pipe: asyncio.StreamReader | None, event_type: str) -> None:
        if pipe is None:
            return
        while True:
            raw = await pipe.readline()
            if not raw:
                break
            text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            await self.publish(job, event_type, text=text)

    def _collect_outputs(self, job: Job) -> list[str]:
        output_dir = job.output_dir or job.work_dir
        if not output_dir.exists():
            return []
        allowed = {".srt", ".vtt", ".json", ".lrc", ".txt", ".tsv"}
        return sorted(path.name for path in output_dir.iterdir() if path.is_file() and path.suffix.lower() in allowed)

    def _sha256_path(self, path: Path) -> str:
        hasher = hashlib.sha256()
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest()

    def _delete_remote_input_after_success(self, job: Job) -> None:
        if job.source_kind in {"upload", "url"} and job.input_path:
            with contextlib.suppress(FileNotFoundError):
                job.input_path.unlink()

    def _save_metadata(self, job: Job) -> None:
        job.metadata_path.write_text(json.dumps(job.public_state(), indent=2), encoding="utf-8")

    def _redact_command(self, command: list[str]) -> list[str]:
        redacted: list[str] = []
        for token in command:
            if "\\" in token or "/" in token:
                redacted.append("<path>")
            else:
                redacted.append(token)
        return redacted
