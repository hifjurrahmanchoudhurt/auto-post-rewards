from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings


@dataclass
class PublishRequest:
    task_id: str
    job_id: str
    file_id: str
    video_path: Path
    title: str
    caption: str
    hashtags: str
    campaign_name: str
    rewards_url: str
    platform: str

    def full_caption(self) -> str:
        parts = [p.strip() for p in (self.title, self.caption, self.hashtags) if p and p.strip()]
        return "\n\n".join(parts)

    def short_description(self) -> str:
        parts = [p.strip() for p in (self.caption, self.hashtags) if p and p.strip()]
        return "\n\n".join(parts) or self.title


@dataclass
class PublishResult:
    post_id: str
    post_url: str
    mode: str  # "live" | "dry_run"
    note: str = ""


class PublisherError(RuntimeError):
    def __init__(self, message: str, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class BasePublisher:
    platform: str

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def is_configured(self) -> bool:
        raise NotImplementedError

    def publish(self, req: PublishRequest) -> PublishResult:
        raise NotImplementedError


def dry_run_publish(req: PublishRequest) -> PublishResult:
    """Simulates a successful upload without touching any external platform."""
    digest = hashlib.sha256(f"{req.task_id}:{req.platform}".encode("utf-8")).hexdigest()[:11]
    time.sleep(0.3)
    if req.platform == "youtube":
        url = f"https://www.youtube.com/shorts/dry_{digest}"
    elif req.platform == "facebook":
        url = f"https://www.facebook.com/reel/dry_{digest}/"
    elif req.platform == "instagram":
        url = f"https://www.instagram.com/reel/dry_{digest}/"
    elif req.platform == "tiktok":
        url = f"https://www.tiktok.com/@demo/video/dry_{digest}"
    else:
        url = f"https://example.com/{req.platform}/{digest}"
    return PublishResult(
        post_id=f"dry_{digest}",
        post_url=url,
        mode="dry_run",
        note="Simulated post (DRY_RUN mode — add API keys and set DRY_RUN=false for live posting).",
    )
