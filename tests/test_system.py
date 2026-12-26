from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uvicorn

from app.config import Settings
from app.db import QueueDB
from app.main import create_app
from app.publishers import BasePublisher, PublishRequest, PublishResult
from app.worker import QueueWorker


def _make_settings(tmp: Path, dry_run: bool = True) -> Settings:
    return Settings(
        base_dir=tmp,
        dry_run=dry_run,
        host="127.0.0.1",
        port=0,
        data_dir=tmp / "data",
        upload_dir=tmp / "uploads",
        watch_folder=tmp / "inbox",
        poll_interval_seconds=2,
        max_retries=2,
        retry_backoff_seconds=2,
        default_platforms=["youtube", "facebook"],
        default_hashtags="#shorts #reels",
        default_campaign_name="Demo Campaign",
        default_rewards_url="https://whop.com/demo",
        public_base_url="",
        youtube_client_id="cid" if not dry_run else "",
        youtube_client_secret="csec" if not dry_run else "",
        youtube_refresh_token="rtok" if not dry_run else "",
        youtube_privacy_status="public",
        youtube_category_id="22",
        facebook_page_id="",
        facebook_page_access_token="",
        meta_graph_version="v21.0",
        instagram_user_id="",
        instagram_access_token="",
        tiktok_access_token="",
        tiktok_privacy_level="PUBLIC_TO_EVERYONE",
        discord_webhook_url="",
        telegram_bot_token="",
        telegram_chat_id="",
        on_post_webhook_url="",
        rewards_webhook_url="",
        rewards_webhook_secret="",
    )


class FakeYouTubePublisher(BasePublisher):
    platform = "youtube"

    def is_configured(self) -> bool:
        return True

    def publish(self, req: PublishRequest) -> PublishResult:
        return PublishResult(
            post_id="abc123XYZ",
            post_url="https://www.youtube.com/shorts/abc123XYZ",
            mode="live",
            note="Mock live publish",
        )


class SystemTests(unittest.TestCase):
    def test_offline_queue_recovers_when_online(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_settings(tmp, dry_run=False)
            db = QueueDB(cfg.db_path, cfg.links_json_path, cfg.links_csv_path)

            vid = cfg.upload_dir / "clip.mp4"
            vid.write_bytes(b"fake-video-bytes-1234")
            f = db.register_file("clip.mp4", vid, vid.stat().st_size, "video/mp4")
            job = db.create_job(
                file_id=f["id"],
                title="Offline Test Clip",
                caption="Saved while offline",
                hashtags="#shorts",
                platforms=["youtube"],
                campaign_name="Test Campaign",
                rewards_url="https://whop.com/test",
                dry_run=False,
            )

            online_state = {"up": False}
            worker = QueueWorker(cfg, db, connectivity_fn=lambda: online_state["up"])
            worker.publishers["youtube"] = FakeYouTubePublisher(cfg)

            # Offline tick must hold task as offline_waiting
            worker.tick()
            task = db.get_job(job["id"])["tasks"][0]
            self.assertEqual(task["status"], "offline_waiting")

            # Coming back online must auto-publish and export links
            online_state["up"] = True
            worker.tick()
            task = db.get_job(job["id"])["tasks"][0]
            self.assertEqual(task["status"], "posted")
            self.assertEqual(task["post_url"], "https://www.youtube.com/shorts/abc123XYZ")
            self.assertTrue(cfg.links_json_path.is_file())
            self.assertTrue(cfg.links_csv_path.is_file())

    def test_inbox_watcher_with_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_settings(tmp, dry_run=True)
            db = QueueDB(cfg.db_path, cfg.links_json_path, cfg.links_csv_path)
            worker = QueueWorker(cfg, db, connectivity_fn=lambda: True)

            drop_video = cfg.watch_folder / "my_clip.mp4"
            drop_meta = cfg.watch_folder / "my_clip.json"
            drop_video.write_bytes(b"sample-video-data")
            drop_meta.write_text(
                json.dumps(
                    {
                        "title": "Dropped Clip",
                        "platforms": ["youtube", "facebook", "instagram", "tiktok"],
                        "campaign_name": "Inbox Campaign",
                        "rewards_url": "https://whop.com/inbox",
                    }
                ),
                encoding="utf-8",
            )

            # First scan records file size, second scan ingests after stability check
            self.assertEqual(worker.scan_inbox(), 0)
            self.assertEqual(worker.scan_inbox(), 1)
            jobs = db.list_jobs()
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["title"], "Dropped Clip")
            self.assertEqual(jobs[0]["source"], "inbox")
            self.assertEqual(len(jobs[0]["tasks"]), 4)

            # Run worker to post all 4 in dry-run mode
            worker.tick()
            links = db.list_posted_links()
            self.assertEqual(len(links), 4)

    def test_http_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_settings(tmp, dry_run=True)
            app = create_app(settings=cfg, start_worker=False)

            config = uvicorn.Config(app, host="127.0.0.1", port=18789, log_level="error")
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()

            base = "http://127.0.0.1:18789"
            for _ in range(30):
                try:
                    with urllib.request.urlopen(f"{base}/api/status", timeout=1) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.1)

            try:
                # 1. Verify dashboard HTML + static assets
                for path in ("/", "/static/styles.css", "/static/app.js"):
                    with urllib.request.urlopen(f"{base}{path}", timeout=3) as r:
                        self.assertEqual(r.status, 200)

                # 2. Stream upload video
                req = urllib.request.Request(
                    f"{base}/api/files?filename=demo_short.mp4",
                    data=b"0123456789abcdef" * 16,
                    headers={"Content-Type": "video/mp4"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as r:
                    uploaded = json.loads(r.read().decode("utf-8"))
                self.assertIn("id", uploaded)

                # 3. Verify /media/{id} works
                with urllib.request.urlopen(f"{base}/media/{uploaded['id']}", timeout=3) as r:
                    self.assertEqual(r.status, 200)
                    self.assertEqual(len(r.read()), 256)

                # 4. Create multi-platform job
                job_req = urllib.request.Request(
                    f"{base}/api/jobs",
                    data=json.dumps(
                        {
                            "file_id": uploaded["id"],
                            "title": "API Test Short",
                            "caption": "Testing full pipeline",
                            "hashtags": "#shorts #test",
                            "platforms": ["youtube", "facebook"],
                            "campaign_name": "Campaign A",
                            "rewards_url": "https://whop.com/a",
                            "dry_run": True,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(job_req, timeout=5) as r:
                    job = json.loads(r.read().decode("utf-8"))
                self.assertEqual(len(job["tasks"]), 2)

                # 5. Trigger worker tick
                tick_req = urllib.request.Request(f"{base}/api/worker/tick", data=b"", method="POST")
                with urllib.request.urlopen(tick_req, timeout=10) as r:
                    tick = json.loads(r.read().decode("utf-8"))
                self.assertEqual(tick["processed"], 2)

                # 6. Verify links collected and mark first submitted
                with urllib.request.urlopen(f"{base}/api/links", timeout=3) as r:
                    links = json.loads(r.read().decode("utf-8"))["links"]
                self.assertEqual(len(links), 2)

                first_task_id = links[0]["task_id"]
                mark_req = urllib.request.Request(
                    f"{base}/api/tasks/{first_task_id}/rewards",
                    data=json.dumps({"status": "submitted", "note": "Submitted test"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(mark_req, timeout=3) as r:
                    self.assertEqual(r.status, 200)

                with urllib.request.urlopen(f"{base}/api/links?pending_only=true", timeout=3) as r:
                    pending = json.loads(r.read().decode("utf-8"))["links"]
                self.assertEqual(len(pending), 1)

                # 7. Verify CSV/JSON export endpoints
                with urllib.request.urlopen(f"{base}/api/links/export.csv", timeout=3) as r:
                    csv_text = r.read().decode("utf-8")
                    self.assertIn("post_url", csv_text)
                    self.assertIn("submitted", csv_text)
                with urllib.request.urlopen(f"{base}/api/links/export.json", timeout=3) as r:
                    exported = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(len(exported), 2)
            finally:
                server.should_exit = True
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
