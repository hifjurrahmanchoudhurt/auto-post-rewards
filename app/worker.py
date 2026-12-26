from __future__ import annotations

import json
import logging
import mimetypes
import shutil
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .config import SUPPORTED_PLATFORMS, VIDEO_EXTENSIONS, Settings
from .db import QueueDB
from .notifier import send_notifications, submit_rewards_webhook
from .publishers import BasePublisher, PublisherError, PublishRequest, dry_run_publish
from .publishers.facebook import FacebookPublisher
from .publishers.instagram import InstagramPublisher
from .publishers.tiktok import TikTokPublisher
from .publishers.youtube import YouTubePublisher

logger = logging.getLogger("auto_post.worker")


def check_internet(timeout: float = 2.0) -> bool:
    """Fast TCP check to verify outbound internet connectivity."""
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def build_publishers(settings: Settings) -> dict[str, BasePublisher]:
    return {
        "youtube": YouTubePublisher(settings),
        "facebook": FacebookPublisher(settings),
        "instagram": InstagramPublisher(settings),
        "tiktok": TikTokPublisher(settings),
    }


class QueueWorker:
    def __init__(
        self,
        settings: Settings,
        db: QueueDB,
        connectivity_fn: Callable[[], bool] = check_internet,
    ) -> None:
        self.settings = settings
        self.db = db
        self.connectivity_fn = connectivity_fn
        self.publishers = build_publishers(settings)
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.online: bool = True
        self.last_scan_at: str | None = None
        self._processed_dir = settings.watch_folder / "_processed"
        self._seen_sizes: dict[Path, int] = {}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="queue-worker", daemon=True)
        self._thread.start()
        logger.info("Queue worker started (poll=%ss, dry_run=%s)", self.settings.poll_interval_seconds, self.settings.dry_run)

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread:
            self._thread.join(timeout=5)

    def wake(self) -> None:
        self._wake_event.set()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:
                logger.exception("Worker loop error: %s", exc)
            self._wake_event.wait(timeout=self.settings.poll_interval_seconds)
            self._wake_event.clear()

    def tick(self) -> int:
        """Runs one full scan: watch inbox folder, check connectivity, process queued tasks."""
        self.last_scan_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.scan_inbox()
        self.online = self.connectivity_fn()

        tasks = self.db.fetch_runnable_tasks(limit=10)
        processed = 0
        for task in tasks:
            if self._stop_event.is_set():
                break
            self._process_task(task)
            processed += 1
        return processed

    def scan_inbox(self) -> int:
        """Ingests videos dropped directly into WATCH_FOLDER (even while offline)."""
        ingested = 0
        if not self.settings.watch_folder.exists():
            return 0

        for path in sorted(self.settings.watch_folder.iterdir()):
            if not path.is_file():
                continue
            if path.name.startswith(".") or path.suffix.lower() not in VIDEO_EXTENSIONS:
                continue

            try:
                size = path.stat().st_size
            except OSError:
                continue

            # Wait until file size stabilizes between ticks so we don't ingest partial copies
            if size == 0:
                continue
            prev_size = self._seen_sizes.get(path)
            if prev_size is None or prev_size != size:
                self._seen_sizes[path] = size
                continue

            meta = self._read_sidecar_metadata(path)
            file_id = uuid.uuid4().hex
            dest_name = f"{file_id}{path.suffix.lower()}"
            dest_path = self.settings.upload_dir / dest_name
            shutil.move(str(path), str(dest_path))
            self._seen_sizes.pop(path, None)

            sidecar = path.with_suffix(".json")
            if sidecar.is_file():
                self._processed_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(sidecar), str(self._processed_dir / f"{file_id}.json"))

            ctype, _ = mimetypes.guess_type(path.name)
            self.db.register_file(
                original_name=path.name,
                stored_path=dest_path,
                size_bytes=size,
                content_type=ctype or "video/mp4",
                file_id=file_id,
            )

            platforms_raw = meta.get("platforms") or self.settings.default_platforms
            platforms = [p for p in (str(x).strip().lower() for x in platforms_raw) if p in SUPPORTED_PLATFORMS]
            if not platforms:
                platforms = list(self.settings.default_platforms)

            self.db.create_job(
                file_id=file_id,
                title=str(meta.get("title") or path.stem),
                caption=str(meta.get("caption") or ""),
                hashtags=str(meta.get("hashtags") or self.settings.default_hashtags),
                platforms=platforms,
                campaign_name=str(meta.get("campaign_name") or self.settings.default_campaign_name),
                rewards_url=str(meta.get("rewards_url") or self.settings.default_rewards_url),
                source="inbox",
                dry_run=self.settings.dry_run,
            )
            logger.info("Ingested inbox video %s -> %s", path.name, platforms)
            ingested += 1
        return ingested

    def _read_sidecar_metadata(self, video_path: Path) -> dict[str, object]:
        sidecar = video_path.with_suffix(".json")
        if not sidecar.is_file():
            return {}
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.warning("Ignoring invalid sidecar JSON %s: %s", sidecar.name, exc)
            return {}

    def _process_task(self, task: dict[str, object]) -> None:
        task_id = str(task["id"])
        platform = str(task["platform"])
        publisher = self.publishers.get(platform)
        use_dry_run = bool(task["job_dry_run"]) or self.settings.dry_run or not (publisher and publisher.is_configured())
        mode = "dry_run" if use_dry_run else "live"

        # If live publishing is required and we are offline, hold safely in queue
        if not use_dry_run and not self.online:
            if task["status"] != "offline_waiting":
                self.db.mark_task_offline_waiting(task_id, "Offline — queued until internet returns")
            return

        req = PublishRequest(
            task_id=task_id,
            job_id=str(task["job_id"]),
            file_id=str(task["file_id"]),
            video_path=Path(str(task["stored_path"])),
            title=str(task["title"]),
            caption=str(task["caption"]),
            hashtags=str(task["hashtags"]),
            campaign_name=str(task["campaign_name"]),
            rewards_url=str(task["rewards_url"]),
            platform=platform,
        )

        self.db.mark_task_uploading(task_id, mode=mode)
        try:
            if use_dry_run:
                result = dry_run_publish(req)
                if not self.settings.dry_run and publisher and not publisher.is_configured():
                    result.note = f"{platform.title()} API keys not set — simulated post."
            else:
                assert publisher is not None
                result = publisher.publish(req)

            self.db.mark_task_posted(
                task_id=task_id,
                post_id=result.post_id,
                post_url=result.post_url,
                mode=result.mode,
                note=result.note,
            )

            payload = {
                "task_id": task_id,
                "job_id": req.job_id,
                "platform": platform,
                "mode": result.mode,
                "title": req.title,
                "caption": req.caption,
                "hashtags": req.hashtags,
                "post_id": result.post_id,
                "post_url": result.post_url,
                "campaign_name": req.campaign_name,
                "rewards_url": req.rewards_url,
            }
            if self.online:
                send_notifications(self.settings, payload)

                # Only auto-submit to Content Rewards if user configured an official API/webhook
                if self.settings.rewards_webhook_url and result.mode == "live":
                    ok, msg = submit_rewards_webhook(self.settings, payload)
                    if ok:
                        self.db.update_rewards_status(task_id, "submitted", note=msg)
                    else:
                        self.db.update_rewards_status(task_id, "pending", note=msg)

        except PublisherError as exc:
            attempts = int(task["attempts"]) + 1
            if exc.retryable and attempts < self.settings.max_retries:
                delay = self.settings.retry_backoff_seconds * attempts
                next_at = (datetime.now(timezone.utc) + timedelta(seconds=delay)).strftime("%Y-%m-%dT%H:%M:%SZ")
                self.db.mark_task_failed(task_id, f"Retry {attempts}/{self.settings.max_retries}: {exc}", next_retry_at=next_at)
            else:
                self.db.mark_task_failed(task_id, str(exc), next_retry_at=None)
        except Exception as exc:
            logger.exception("Unexpected error publishing task %s", task_id)
            self.db.mark_task_failed(task_id, f"Unexpected error: {exc}", next_retry_at=None)
