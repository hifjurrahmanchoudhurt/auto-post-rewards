from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


SUPPORTED_PLATFORMS = ("youtube", "facebook", "instagram", "tiktok")
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi"}


def _load_dotenv(env_path: Path) -> None:
    """Minimal .env parser so no extra package is required."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_list(name: str, default: tuple[str, ...]) -> list[str]:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return list(default)
    items = [item.strip().lower() for item in raw.split(",") if item.strip()]
    return [item for item in items if item in SUPPORTED_PLATFORMS] or list(default)


@dataclass
class Settings:
    base_dir: Path
    dry_run: bool
    host: str
    port: int
    data_dir: Path
    upload_dir: Path
    watch_folder: Path
    poll_interval_seconds: int
    max_retries: int
    retry_backoff_seconds: int

    default_platforms: list[str]
    default_hashtags: str
    default_campaign_name: str
    default_rewards_url: str
    public_base_url: str

    youtube_client_id: str
    youtube_client_secret: str
    youtube_refresh_token: str
    youtube_privacy_status: str
    youtube_category_id: str

    facebook_page_id: str
    facebook_page_access_token: str
    meta_graph_version: str

    instagram_user_id: str
    instagram_access_token: str

    tiktok_access_token: str
    tiktok_privacy_level: str

    discord_webhook_url: str
    telegram_bot_token: str
    telegram_chat_id: str

    on_post_webhook_url: str
    rewards_webhook_url: str
    rewards_webhook_secret: str

    db_path: Path = field(init=False)
    links_json_path: Path = field(init=False)
    links_csv_path: Path = field(init=False)

    def __post_init__(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.watch_folder.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "queue.db"
        self.links_json_path = self.data_dir / "posted_links.json"
        self.links_csv_path = self.data_dir / "posted_links.csv"

    def platform_status(self) -> dict[str, dict[str, object]]:
        yt_ready = bool(
            self.youtube_client_id
            and self.youtube_client_secret
            and self.youtube_refresh_token
        )
        fb_ready = bool(self.facebook_page_id and self.facebook_page_access_token)
        ig_ready = bool(
            self.instagram_user_id
            and self.instagram_access_token
            and self.public_base_url
        )
        tt_ready = bool(self.tiktok_access_token)

        def _entry(label: str, configured: bool, note: str) -> dict[str, object]:
            mode = "dry_run" if (self.dry_run or not configured) else "live"
            return {
                "label": label,
                "configured": configured,
                "mode": mode,
                "note": note,
            }

        return {
            "youtube": _entry(
                "YouTube Shorts",
                yt_ready,
                "Ready (OAuth2 refresh token)" if yt_ready else "Add YOUTUBE_* keys in .env",
            ),
            "facebook": _entry(
                "Facebook Reels",
                fb_ready,
                "Ready (Page token)" if fb_ready else "Add FACEBOOK_* keys in .env",
            ),
            "instagram": _entry(
                "Instagram Reels",
                ig_ready,
                "Ready (IG Graph API)"
                if ig_ready
                else "Requires INSTAGRAM_* keys + PUBLIC_BASE_URL",
            ),
            "tiktok": _entry(
                "TikTok",
                tt_ready,
                "Ready (Content Posting API v2)"
                if tt_ready
                else "Add TIKTOK_ACCESS_TOKEN in .env",
            ),
        }

    def notification_status(self) -> dict[str, bool]:
        return {
            "discord": bool(self.discord_webhook_url),
            "telegram": bool(self.telegram_bot_token and self.telegram_chat_id),
            "on_post_webhook": bool(self.on_post_webhook_url),
            "rewards_webhook": bool(self.rewards_webhook_url),
        }


def load_settings(base_dir: Path | None = None) -> Settings:
    root = (base_dir or Path(__file__).resolve().parent.parent).resolve()
    _load_dotenv(root / ".env")

    def _resolve(env_key: str, default: str) -> Path:
        raw = os.environ.get(env_key, default).strip() or default
        p = Path(raw)
        return p if p.is_absolute() else (root / p).resolve()

    return Settings(
        base_dir=root,
        dry_run=_env_bool("DRY_RUN", True),
        host=os.environ.get("HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=_env_int("PORT", 8787),
        data_dir=_resolve("DATA_DIR", "./data"),
        upload_dir=_resolve("UPLOAD_DIR", "./uploads"),
        watch_folder=_resolve("WATCH_FOLDER", "./inbox"),
        poll_interval_seconds=max(2, _env_int("POLL_INTERVAL_SECONDS", 5)),
        max_retries=max(1, _env_int("MAX_RETRIES", 3)),
        retry_backoff_seconds=max(2, _env_int("RETRY_BACKOFF_SECONDS", 15)),
        default_platforms=_env_list("DEFAULT_PLATFORMS", ("youtube", "facebook")),
        default_hashtags=os.environ.get("DEFAULT_HASHTAGS", "#shorts #reels #viral").strip(),
        default_campaign_name=os.environ.get("DEFAULT_CAMPAIGN_NAME", "").strip(),
        default_rewards_url=os.environ.get("DEFAULT_REWARDS_URL", "").strip(),
        public_base_url=os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/"),
        youtube_client_id=os.environ.get("YOUTUBE_CLIENT_ID", "").strip(),
        youtube_client_secret=os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip(),
        youtube_refresh_token=os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip(),
        youtube_privacy_status=os.environ.get("YOUTUBE_PRIVACY_STATUS", "public").strip() or "public",
        youtube_category_id=os.environ.get("YOUTUBE_CATEGORY_ID", "22").strip() or "22",
        facebook_page_id=os.environ.get("FACEBOOK_PAGE_ID", "").strip(),
        facebook_page_access_token=os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN", "").strip(),
        meta_graph_version=os.environ.get("META_GRAPH_VERSION", "v21.0").strip() or "v21.0",
        instagram_user_id=os.environ.get("INSTAGRAM_USER_ID", "").strip(),
        instagram_access_token=os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip(),
        tiktok_access_token=os.environ.get("TIKTOK_ACCESS_TOKEN", "").strip(),
        tiktok_privacy_level=os.environ.get("TIKTOK_PRIVACY_LEVEL", "PUBLIC_TO_EVERYONE").strip() or "PUBLIC_TO_EVERYONE",
        discord_webhook_url=os.environ.get("DISCORD_WEBHOOK_URL", "").strip(),
        telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
        on_post_webhook_url=os.environ.get("ON_POST_WEBHOOK_URL", "").strip(),
        rewards_webhook_url=os.environ.get("REWARDS_WEBHOOK_URL", "").strip(),
        rewards_webhook_secret=os.environ.get("REWARDS_WEBHOOK_SECRET", "").strip(),
    )
