from __future__ import annotations

import requests

from . import BasePublisher, PublisherError, PublishRequest, PublishResult


class FacebookPublisher(BasePublisher):
    platform = "facebook"

    def is_configured(self) -> bool:
        return bool(self.settings.facebook_page_id and self.settings.facebook_page_access_token)

    def publish(self, req: PublishRequest) -> PublishResult:
        if not req.video_path.is_file():
            raise PublisherError(f"Video file missing: {req.video_path}", retryable=False)

        version = self.settings.meta_graph_version
        page_id = self.settings.facebook_page_id
        token = self.settings.facebook_page_access_token
        base_url = f"https://graph.facebook.com/{version}/{page_id}/video_reels"

        # Phase 1: start upload session
        start_resp = requests.post(
            base_url,
            data={"upload_phase": "start", "access_token": token},
            timeout=60,
        )
        if start_resp.status_code >= 400:
            raise PublisherError(
                f"Facebook Reel start failed ({start_resp.status_code}): {start_resp.text[:300]}",
                retryable=start_resp.status_code >= 500,
            )
        start_data = start_resp.json()
        video_id = str(start_data.get("video_id", "")).strip()
        upload_url = str(start_data.get("upload_url", "")).strip()
        if not video_id or not upload_url:
            raise PublisherError("Facebook Reel start missing video_id or upload_url", retryable=False)

        # Phase 2: upload video binary
        file_size = req.video_path.stat().st_size
        with req.video_path.open("rb") as fh:
            upload_resp = requests.post(
                upload_url,
                headers={
                    "Authorization": f"OAuth {token}",
                    "offset": "0",
                    "file_size": str(file_size),
                    "Content-Type": "application/octet-stream",
                },
                data=fh,
                timeout=600,
            )
        if upload_resp.status_code >= 400:
            raise PublisherError(
                f"Facebook Reel binary upload failed ({upload_resp.status_code}): {upload_resp.text[:300]}",
                retryable=upload_resp.status_code >= 500,
            )

        # Phase 3: finish & publish
        finish_resp = requests.post(
            base_url,
            data={
                "upload_phase": "finish",
                "video_id": video_id,
                "video_state": "PUBLISHED",
                "description": req.full_caption()[:2200],
                "access_token": token,
            },
            timeout=60,
        )
        if finish_resp.status_code >= 400:
            raise PublisherError(
                f"Facebook Reel finish failed ({finish_resp.status_code}): {finish_resp.text[:300]}",
                retryable=finish_resp.status_code >= 500,
            )

        return PublishResult(
            post_id=video_id,
            post_url=f"https://www.facebook.com/reel/{video_id}/",
            mode="live",
            note="Published via Meta Graph API (video_reels).",
        )
