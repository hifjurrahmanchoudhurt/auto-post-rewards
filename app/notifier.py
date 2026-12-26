from __future__ import annotations

import logging
from typing import Any

import requests

from .config import Settings

logger = logging.getLogger("auto_post.notifier")


def _format_message(payload: dict[str, Any]) -> str:
    mode_tag = "[DRY-RUN] " if payload.get("mode") == "dry_run" else ""
    lines = [
        f"{mode_tag}Posted to {payload['platform'].title()}",
        f"Title: {payload.get('title') or '(untitled)'}",
        f"Link: {payload.get('post_url')}",
    ]
    if payload.get("campaign_name"):
        lines.append(f"Campaign: {payload['campaign_name']}")
    if payload.get("rewards_url"):
        lines.append(f"Submit here: {payload['rewards_url']}")
    return "\n".join(lines)


def send_notifications(settings: Settings, payload: dict[str, Any]) -> None:
    text = _format_message(payload)

    if settings.discord_webhook_url:
        try:
            requests.post(settings.discord_webhook_url, json={"content": text}, timeout=15)
        except Exception as exc:
            logger.warning("Discord webhook failed: %s", exc)

    if settings.telegram_bot_token and settings.telegram_chat_id:
        try:
            requests.post(
                f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
                json={
                    "chat_id": settings.telegram_chat_id,
                    "text": text,
                    "disable_web_page_preview": False,
                },
                timeout=15,
            )
        except Exception as exc:
            logger.warning("Telegram notification failed: %s", exc)

    if settings.on_post_webhook_url:
        try:
            requests.post(settings.on_post_webhook_url, json=payload, timeout=15)
        except Exception as exc:
            logger.warning("ON_POST_WEBHOOK_URL failed: %s", exc)


def submit_rewards_webhook(settings: Settings, payload: dict[str, Any]) -> tuple[bool, str]:
    """Submits a posted link to an official Content Rewards API/webhook if configured."""
    if not settings.rewards_webhook_url:
        return False, "No REWARDS_WEBHOOK_URL configured."

    headers = {"Content-Type": "application/json"}
    if settings.rewards_webhook_secret:
        headers["Authorization"] = f"Bearer {settings.rewards_webhook_secret}"

    try:
        resp = requests.post(settings.rewards_webhook_url, json=payload, headers=headers, timeout=20)
        if 200 <= resp.status_code < 300:
            return True, f"Submitted via webhook ({resp.status_code})."
        return False, f"Webhook rejected ({resp.status_code}): {resp.text[:250]}"
    except Exception as exc:
        return False, f"Webhook request failed: {exc}"
