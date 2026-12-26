from __future__ import annotations

import requests

from . import BasePublisher, PublisherError, PublishRequest, PublishResult


class YouTubePublisher(BasePublisher):
    platform = "youtube"

    def is_configured(self) -> bool:
        return bool(
            self.settings.youtube_client_id
            and self.settings.youtube_client_secret
            and self.settings.youtube_refresh_token
        )

    def _get_access_token(self) -> str:
        resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": self.settings.youtube_client_id,
                "client_secret": self.settings.youtube_client_secret,
                "refresh_token": self.settings.youtube_refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=30,
        )
        if resp.status_code >= 400:
            raise PublisherError(f"YouTube OAuth refresh failed ({resp.status_code}): {resp.text[:300]}", retryable=False)
        token = resp.json().get("access_token")
        if not token:
            raise PublisherError("YouTube OAuth response missing access_token", retryable=False)
        return str(token)

    def publish(self, req: PublishRequest) -> PublishResult:
        if not req.video_path.is_file():
            raise PublisherError(f"Video file missing: {req.video_path}", retryable=False)

        access_token = self._get_access_token()
        title = req.title.strip() or "New Short"
        if "#shorts" not in title.lower() and len(title) <= 92:
            title = f"{title} #Shorts"
        title = title[:100]

        description = req.short_description()
        if "#shorts" not in description.lower():
            description = f"{description}\n\n#Shorts".strip()

        metadata = {
            "snippet": {
                "title": title,
                "description": description[:5000],
                "categoryId": self.settings.youtube_category_id,
            },
            "status": {
                "privacyStatus": self.settings.youtube_privacy_status,
                "selfDeclaredMadeForKids": False,
            },
        }
        file_size = req.video_path.stat().st_size

        init_resp = requests.post(
            "https://www.googleapis.com/upload/youtube/v3/videos",
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(file_size),
                "X-Upload-Content-Type": "video/*",
            },
            json=metadata,
            timeout=60,
        )
        if init_resp.status_code >= 400:
            retryable = init_resp.status_code >= 500 or init_resp.status_code == 429
            raise PublisherError(
                f"YouTube upload init failed ({init_resp.status_code}): {init_resp.text[:300]}",
                retryable=retryable,
            )

        upload_url = init_resp.headers.get("Location")
        if not upload_url:
            raise PublisherError("YouTube resumable upload missing Location header", retryable=True)

        with req.video_path.open("rb") as fh:
            upload_resp = requests.put(
                upload_url,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Length": str(file_size),
                    "Content-Type": "video/*",
                },
                data=fh,
                timeout=600,
            )
        if upload_resp.status_code >= 400:
            retryable = upload_resp.status_code >= 500 or upload_resp.status_code == 429
            raise PublisherError(
                f"YouTube upload failed ({upload_resp.status_code}): {upload_resp.text[:300]}",
                retryable=retryable,
            )

        video_id = str(upload_resp.json().get("id", "")).strip()
        if not video_id:
            raise PublisherError("YouTube upload finished without returning video id", retryable=False)

        return PublishResult(
            post_id=video_id,
            post_url=f"https://www.youtube.com/shorts/{video_id}",
            mode="live",
            note="Uploaded via YouTube Data API v3.",
        )
