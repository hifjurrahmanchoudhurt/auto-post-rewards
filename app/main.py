from __future__ import annotations

import logging
import mimetypes
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import SUPPORTED_PLATFORMS, VIDEO_EXTENSIONS, Settings, load_settings
from .db import QueueDB
from .notifier import submit_rewards_webhook
from .worker import QueueWorker

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")


class CreateJobRequest(BaseModel):
    file_id: str
    title: str = Field(..., min_length=1, max_length=200)
    caption: str = Field(default="", max_length=2200)
    hashtags: str = Field(default="", max_length=500)
    platforms: list[str] = Field(default_factory=list)
    campaign_name: str = Field(default="", max_length=200)
    rewards_url: str = Field(default="", max_length=1000)
    dry_run: bool | None = None


class UpdateRewardsRequest(BaseModel):
    status: str  # pending | submitted | skipped
    note: str = Field(default="", max_length=500)


def create_app(settings: Settings | None = None, start_worker: bool = True) -> FastAPI:
    cfg = settings or load_settings()
    db = QueueDB(cfg.db_path, cfg.links_json_path, cfg.links_csv_path)
    worker = QueueWorker(cfg, db)
    static_dir = Path(__file__).resolve().parent.parent / "static"

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_worker:
            worker.start()
        try:
            yield
        finally:
            if start_worker:
                worker.stop()

    app = FastAPI(title="Auto-Post & Content Rewards Hub", version="1.0.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.db = db
    app.state.worker = worker

    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(str(static_dir / "index.html"))

    @app.get("/api/status")
    def get_status() -> dict[str, Any]:
        return {
            "online": worker.online,
            "dry_run": cfg.dry_run,
            "last_scan_at": worker.last_scan_at,
            "watch_folder": str(cfg.watch_folder),
            "default_platforms": cfg.default_platforms,
            "default_hashtags": cfg.default_hashtags,
            "default_campaign_name": cfg.default_campaign_name,
            "default_rewards_url": cfg.default_rewards_url,
            "platforms": cfg.platform_status(),
            "notifications": cfg.notification_status(),
            "stats": db.stats(),
        }

    @app.post("/api/files")
    async def upload_file(
        request: Request,
        filename: str = Query(..., min_length=1, max_length=255),
    ) -> dict[str, Any]:
        safe_name = Path(filename).name
        ext = Path(safe_name).suffix.lower() or ".mp4"
        if ext not in VIDEO_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported video format '{ext}'. Allowed: {', '.join(sorted(VIDEO_EXTENSIONS))}",
            )

        file_id = uuid.uuid4().hex
        dest_path = cfg.upload_dir / f"{file_id}{ext}"
        total = 0
        try:
            with dest_path.open("wb") as fh:
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    fh.write(chunk)
                    total += len(chunk)
        except Exception as exc:
            if dest_path.exists():
                dest_path.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"Failed to save upload: {exc}") from exc

        if total == 0:
            dest_path.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")

        ctype = request.headers.get("content-type") or mimetypes.guess_type(safe_name)[0] or "video/mp4"
        return db.register_file(
            original_name=safe_name,
            stored_path=dest_path,
            size_bytes=total,
            content_type=ctype,
            file_id=file_id,
        )

    @app.get("/media/{file_id}")
    def serve_media(file_id: str) -> FileResponse:
        file_row = db.get_file(file_id)
        if not file_row:
            raise HTTPException(status_code=404, detail="Video not found")
        path = Path(file_row["stored_path"])
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Video file missing on disk")
        return FileResponse(str(path), media_type=file_row["content_type"], filename=file_row["original_name"])

    @app.post("/api/jobs")
    def create_job(payload: CreateJobRequest) -> dict[str, Any]:
        platforms = [p.strip().lower() for p in payload.platforms if p.strip().lower() in SUPPORTED_PLATFORMS]
        if not platforms:
            platforms = list(cfg.default_platforms)

        dry_run = cfg.dry_run if payload.dry_run is None else bool(payload.dry_run)
        try:
            job = db.create_job(
                file_id=payload.file_id,
                title=payload.title,
                caption=payload.caption,
                hashtags=payload.hashtags,
                platforms=platforms,
                campaign_name=payload.campaign_name,
                rewards_url=payload.rewards_url,
                source="web",
                dry_run=dry_run,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        worker.wake()
        return job

    @app.get("/api/jobs")
    def list_jobs(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        return {"jobs": db.list_jobs(limit=limit)}

    @app.get("/api/links")
    def list_links(pending_only: bool = False) -> dict[str, Any]:
        return {"links": db.list_posted_links(include_submitted=not pending_only)}

    @app.get("/api/links/export.json")
    def export_links_json() -> FileResponse:
        db.export_links()
        return FileResponse(str(cfg.links_json_path), media_type="application/json", filename="posted_links.json")

    @app.get("/api/links/export.csv")
    def export_links_csv() -> FileResponse:
        db.export_links()
        return FileResponse(str(cfg.links_csv_path), media_type="text/csv", filename="posted_links.csv")

    @app.post("/api/tasks/{task_id}/retry")
    def retry_task(task_id: str) -> dict[str, Any]:
        ok = db.retry_task(task_id)
        if not ok:
            raise HTTPException(status_code=400, detail="Task not found or not in a retryable state.")
        worker.wake()
        return {"ok": True, "task_id": task_id}

    @app.post("/api/tasks/{task_id}/rewards")
    def update_rewards(task_id: str, payload: UpdateRewardsRequest) -> dict[str, Any]:
        try:
            updated = db.update_rewards_status(task_id, payload.status, payload.note)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Task not found")
        return {"ok": True, "task": updated}

    @app.post("/api/tasks/{task_id}/rewards/webhook")
    def send_rewards_webhook(task_id: str) -> JSONResponse:
        task = db.get_task_with_context(task_id)
        if not task or task["status"] != "posted":
            raise HTTPException(status_code=404, detail="Posted task not found")
        if not cfg.rewards_webhook_url:
            raise HTTPException(status_code=400, detail="REWARDS_WEBHOOK_URL is not configured in .env")

        payload = {
            "task_id": task["id"],
            "job_id": task["job_id"],
            "platform": task["platform"],
            "mode": task["mode"],
            "title": task["title"],
            "caption": task["caption"],
            "hashtags": task["hashtags"],
            "post_id": task["post_id"],
            "post_url": task["post_url"],
            "campaign_name": task["campaign_name"],
            "rewards_url": task["rewards_url"],
        }
        ok, msg = submit_rewards_webhook(cfg, payload)
        if ok:
            db.update_rewards_status(task_id, "submitted", note=msg)
            return JSONResponse({"ok": True, "message": msg})
        return JSONResponse({"ok": False, "message": msg}, status_code=502)

    @app.post("/api/worker/tick")
    def manual_tick() -> dict[str, Any]:
        processed = worker.tick()
        return {"ok": True, "processed": processed, "online": worker.online}

    return app


app = create_app()
