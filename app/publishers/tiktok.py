from __future__ import annotations

import time

import requests

from . import BasePublisher, PublisherError, PublishRequest, PublishResult


class TikTokPublisher(BasePublisher):
    platform = "tiktok"

    def is_configured(self) -> bool:
        return bool(self.settings.tiktok_access_token)

    def publish(self, req: PublishRequest) -> PublishResult:
        if not req.video_path.is_file():
            raise PublisherError(f"Video file missing: {req.video_path}", retryable=False)

        token = self.settings.tiktok_access_token
        file_size = req.video_path.stat().st_size
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
        }

        # Step 1: init upload
        init_payload = {
            "post_info": {
                "title": req.full_caption()[:2200],
                "privacy_level": self.settings.tiktok_privacy_level,
                "disable_duet": False,
                "disable_comment": False,
                "disable_stitch": False,
            },
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": file_size,
                "chunk_size": file_size,
                "total_chunk_count": 1,
            },
        }
        init_resp = requests.post(
            "https://open.tiktokapis.com/v2/post/publish/video/init/",
            headers=headers,
            json=init_payload,
            timeout=60,
        )
        if init_resp.status_code >= 400:
            raise PublisherError(
                f"TikTok init failed ({init_resp.status_code}): {init_resp.text[:300]}",
                retryable=init_resp.status_code >= 500 or init_resp.status_code == 429,
            )
        body = init_resp.json()
        err = body.get("error", {})
        if err.get("code") and err.get("code") != "ok":
            raise PublisherError(f"TikTok init error: {err}", retryable=False)

        data = body.get("data", {})
        publish_id = str(data.get("publish_id", "")).strip()
        upload_url = str(data.get("upload_url", "")).strip()
        if not publish_id or not upload_url:
            raise PublisherError("TikTok init missing publish_id or upload_url", retryable=False)

        # Step 2: upload video binary
        with req.video_path.open("rb") as fh:
            put_resp = requests.put(
                upload_url,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(file_size),
                    "Content-Range": f"bytes 0-{file_size - 1}/{file_size}",
                },
                data=fh,
                timeout=600,
            )
        if put_resp.status_code >= 400:
            raise PublisherError(
                f"TikTok binary upload failed ({put_resp.status_code}): {put_resp.text[:300]}",
                retryable=put_resp.status_code >= 500,
            )

        # Step 3: poll status briefly
        post_url = f"https://www.tiktok.com/ (publish_id: {publish_id})"
        note = "Uploaded via TikTok Content Posting API v2."
        for _ in range(18):
            st_resp = requests.post(
                "https://open.tiktokapis.com/v2/post/publish/status/fetch/",
                headers=headers,
                json={"publish_id": publish_id},
                timeout=30,
            )
            if st_resp.status_code == 200:
                st_data = st_resp.json().get("data", {})
                status = str(st_data.get("status", ""))
                if status == "PUBLISH_COMPLETE":
                    ids = st_data.get("publicaly_available_post_id") or []
                    if ids:
                        post_url = f"https://www.tiktok.com/@me/video/{ids[0]}"
                    note = "Published on TikTok."
                    break
                if status == "FAILED":
                    raise PublisherError(f"TikTok publish failed: {st_data.get('fail_reason')}", retryable=False)
            time.sleep(5)
        else:
            note = "Uploaded to TikTok; still processing (check your TikTok app for final public URL)."

        return PublishResult(post_id=publish_id, post_url=post_url, mode="live", note=note)
