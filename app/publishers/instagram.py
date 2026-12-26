from __future__ import annotations

import time

import requests

from . import BasePublisher, PublisherError, PublishRequest, PublishResult


class InstagramPublisher(BasePublisher):
    platform = "instagram"

    def is_configured(self) -> bool:
        return bool(
            self.settings.instagram_user_id
            and self.settings.instagram_access_token
            and self.settings.public_base_url
        )

    def publish(self, req: PublishRequest) -> PublishResult:
        if not self.settings.public_base_url:
            raise PublisherError(
                "PUBLIC_BASE_URL must be set so Instagram Graph API can fetch the video.",
                retryable=False,
            )

        version = self.settings.meta_graph_version
        ig_user_id = self.settings.instagram_user_id
        token = self.settings.instagram_access_token
        public_video_url = f"{self.settings.public_base_url}/media/{req.file_id}"

        # Step 1: create Reel container
        create_resp = requests.post(
            f"https://graph.facebook.com/{version}/{ig_user_id}/media",
            data={
                "media_type": "REELS",
                "video_url": public_video_url,
                "caption": req.full_caption()[:2200],
                "share_to_feed": "true",
                "access_token": token,
            },
            timeout=60,
        )
        if create_resp.status_code >= 400:
            raise PublisherError(
                f"Instagram container creation failed ({create_resp.status_code}): {create_resp.text[:300]}",
                retryable=create_resp.status_code >= 500,
            )
        creation_id = str(create_resp.json().get("id", "")).strip()
        if not creation_id:
            raise PublisherError("Instagram API did not return creation_id", retryable=False)

        # Step 2: poll processing status
        for _ in range(36):
            status_resp = requests.get(
                f"https://graph.facebook.com/{version}/{creation_id}",
                params={"fields": "status_code,status", "access_token": token},
                timeout=30,
            )
            if status_resp.status_code == 200:
                data = status_resp.json()
                code = str(data.get("status_code", "")).upper()
                if code == "FINISHED":
                    break
                if code in {"ERROR", "EXPIRED"}:
                    raise PublisherError(f"Instagram video processing failed: {data}", retryable=False)
            time.sleep(5)
        else:
            raise PublisherError("Timed out waiting for Instagram Reel processing", retryable=True)

        # Step 3: publish
        pub_resp = requests.post(
            f"https://graph.facebook.com/{version}/{ig_user_id}/media_publish",
            data={"creation_id": creation_id, "access_token": token},
            timeout=60,
        )
        if pub_resp.status_code >= 400:
            raise PublisherError(
                f"Instagram publish failed ({pub_resp.status_code}): {pub_resp.text[:300]}",
                retryable=pub_resp.status_code >= 500,
            )
        media_id = str(pub_resp.json().get("id", "")).strip()

        # Step 4: fetch permalink
        permalink = f"https://www.instagram.com/"
        perm_resp = requests.get(
            f"https://graph.facebook.com/{version}/{media_id}",
            params={"fields": "permalink", "access_token": token},
            timeout=30,
        )
        if perm_resp.status_code == 200:
            permalink = str(perm_resp.json().get("permalink") or permalink)

        return PublishResult(
            post_id=media_id,
            post_url=permalink,
            mode="live",
            note="Published via Instagram Graph API.",
        )
