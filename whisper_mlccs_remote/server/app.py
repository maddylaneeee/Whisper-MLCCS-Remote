from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from whisper_mlccs_remote.common.auth import load_key_hashes, verify_key_hash
from whisper_mlccs_remote.common.options import TranscriptionOptions
from whisper_mlccs_remote.common.protocol import AUTH_HEADER

from .config import ServerConfig, ensure_server_dirs
from .job_queue import JobManager
from .runtime import list_models


class CreateJobRequest(BaseModel):
    filename: str
    total_size: int = 0
    sha256: str = ""
    options: dict[str, Any] = Field(default_factory=dict)


class LocalSubmitRequest(BaseModel):
    source: str
    source_kind: str
    options: dict[str, Any] = Field(default_factory=dict)


def create_app(config: ServerConfig | None = None) -> FastAPI:
    server_config = config or ServerConfig()
    ensure_server_dirs(server_config)
    manager = JobManager(server_config)

    def _allowed_hashes() -> set[str]:
        hashes = load_key_hashes(server_config.key_file)
        if not hashes:
            raise HTTPException(status_code=503, detail="No host keys are configured.")
        return hashes

    def require_auth(x_mlccs_key_hash: str | None = Header(default=None, alias=AUTH_HEADER)) -> None:
        if not verify_key_hash(x_mlccs_key_hash or "", _allowed_hashes()):
            raise HTTPException(status_code=401, detail="Invalid key hash.")

    async def require_ws_auth(websocket: WebSocket, key_hash: str | None = None) -> bool:
        candidate = key_hash or websocket.headers.get(AUTH_HEADER) or websocket.query_params.get("key_hash")
        try:
            allowed = _allowed_hashes()
        except HTTPException:
            return False
        return verify_key_hash(candidate or "", allowed)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        manager.start()
        yield
        await manager.stop()

    app = FastAPI(title="Whisper-MLCCS-Remote", version="0.1.0", lifespan=lifespan)
    app.state.config = server_config
    app.state.manager = manager

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "Whisper-MLCCS-Remote",
            "auth_configured": bool(load_key_hashes(server_config.key_file)),
            "status": manager.service_status()["state"],
        }

    @app.get("/api/status", dependencies=[Depends(require_auth)])
    async def service_status() -> dict[str, Any]:
        return manager.service_status()

    @app.get("/api/models", dependencies=[Depends(require_auth)])
    async def models() -> dict[str, Any]:
        return {"models": list_models(server_config.model_dir)}

    @app.post("/api/jobs", dependencies=[Depends(require_auth)])
    async def create_job(payload: CreateJobRequest) -> dict[str, Any]:
        options = TranscriptionOptions.from_mapping(payload.options)
        job = await manager.create_upload_job(payload.filename, payload.total_size, payload.sha256, options)
        return {"job": job.public_state(), "chunk_size": server_config.chunk_size}

    @app.get("/api/jobs/{job_id}", dependencies=[Depends(require_auth)])
    async def get_job(job_id: str) -> dict[str, Any]:
        try:
            job = manager.require_job(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"job": job.public_state()}

    @app.put("/api/jobs/{job_id}/upload", dependencies=[Depends(require_auth)])
    async def upload_chunk(job_id: str, request: Request, offset: int = Query(..., ge=0)) -> dict[str, Any]:
        try:
            data = await request.body()
            job = await manager.append_chunk(job_id, offset, data)
            return {"job": job.public_state()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/jobs/{job_id}/finalize", dependencies=[Depends(require_auth)])
    async def finalize_job(job_id: str) -> dict[str, Any]:
        try:
            job = await manager.finalize_upload(job_id)
            return {"job": job.public_state()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/jobs/{job_id}/cancel", dependencies=[Depends(require_auth)])
    async def cancel_job(job_id: str) -> dict[str, Any]:
        try:
            job = await manager.cancel(job_id)
            return {"job": job.public_state()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/jobs/{job_id}/cleanup", dependencies=[Depends(require_auth)])
    async def cleanup_job(job_id: str) -> dict[str, Any]:
        try:
            job = await manager.cleanup(job_id)
            return {"job": job.public_state()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/jobs/{job_id}/outputs/{name}", dependencies=[Depends(require_auth)])
    async def download_output(job_id: str, name: str) -> FileResponse:
        try:
            job = manager.require_job(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if name not in job.outputs:
            raise HTTPException(status_code=404, detail="Output not found.")
        path = (job.output_dir or job.work_dir) / name
        if not path.exists():
            raise HTTPException(status_code=404, detail="Output file missing.")
        return FileResponse(path, filename=name)

    @app.post("/api/local-submit", dependencies=[Depends(require_auth)])
    async def local_submit(payload: LocalSubmitRequest) -> dict[str, Any]:
        if payload.source_kind not in {"path", "url"}:
            raise HTTPException(status_code=400, detail="source_kind must be path or url.")
        if payload.source_kind == "path" and not Path(payload.source).exists():
            raise HTTPException(status_code=400, detail="Local path does not exist on the host.")
        options = TranscriptionOptions.from_mapping(payload.options)
        job = await manager.create_local_job(payload.source, payload.source_kind, options)
        return {"job": job.public_state()}

    @app.websocket("/api/jobs/{job_id}/events")
    async def job_events(websocket: WebSocket, job_id: str, key_hash: str | None = None) -> None:
        if not await require_ws_auth(websocket, key_hash):
            await websocket.close(code=1008)
            return
        try:
            queue = await manager.subscribe(job_id)
        except KeyError:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        try:
            while True:
                event = await queue.get()
                await websocket.send_json(event)
                if event.get("type") in {"completed", "failed", "cancelled", "cleaned"}:
                    await websocket.send_json({"type": "state", "job": manager.require_job(job_id).public_state()})
        except WebSocketDisconnect:
            pass
        finally:
            manager.unsubscribe(job_id, queue)

    return app
