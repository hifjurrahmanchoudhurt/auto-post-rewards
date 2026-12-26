from __future__ import annotations

import csv
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


SCHEMA = """
CREATE TABLE IF NOT EXISTS uploaded_files (
    id TEXT PRIMARY KEY,
    original_name TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    content_type TEXT NOT NULL DEFAULT 'video/mp4',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    file_id TEXT NOT NULL,
    title TEXT NOT NULL,
    caption TEXT NOT NULL DEFAULT '',
    hashtags TEXT NOT NULL DEFAULT '',
    campaign_name TEXT NOT NULL DEFAULT '',
    rewards_url TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'web',
    dry_run INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    FOREIGN KEY (file_id) REFERENCES uploaded_files(id)
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT,
    post_id TEXT,
    post_url TEXT,
    mode TEXT NOT NULL DEFAULT 'dry_run',
    error_message TEXT,
    rewards_status TEXT NOT NULL DEFAULT 'pending',
    rewards_note TEXT NOT NULL DEFAULT '',
    rewards_submitted_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    posted_at TEXT,
    FOREIGN KEY (job_id) REFERENCES jobs(id)
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_job ON tasks(job_id);
"""


class QueueDB:
    def __init__(self, db_path: Path, links_json_path: Path, links_csv_path: Path) -> None:
        self.db_path = db_path
        self.links_json_path = links_json_path
        self.links_csv_path = links_csv_path
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA)

    def register_file(
        self,
        original_name: str,
        stored_path: Path,
        size_bytes: int,
        content_type: str = "video/mp4",
        file_id: str | None = None,
    ) -> dict[str, Any]:
        fid = file_id or uuid.uuid4().hex
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO uploaded_files (id, original_name, stored_path, size_bytes, content_type, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (fid, original_name, str(stored_path), int(size_bytes), content_type, now),
            )
        return {
            "id": fid,
            "original_name": original_name,
            "stored_path": str(stored_path),
            "size_bytes": int(size_bytes),
            "content_type": content_type,
            "created_at": now,
        }

    def get_file(self, file_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM uploaded_files WHERE id = ?", (file_id,)).fetchone()
        return dict(row) if row else None

    def create_job(
        self,
        file_id: str,
        title: str,
        caption: str,
        hashtags: str,
        platforms: list[str],
        campaign_name: str = "",
        rewards_url: str = "",
        source: str = "web",
        dry_run: bool = True,
    ) -> dict[str, Any]:
        job_id = uuid.uuid4().hex
        now = utc_now()
        with self._lock, self._connect() as conn:
            file_row = conn.execute("SELECT * FROM uploaded_files WHERE id = ?", (file_id,)).fetchone()
            if not file_row:
                raise ValueError(f"Uploaded file not found: {file_id}")

            conn.execute(
                """
                INSERT INTO jobs (id, file_id, title, caption, hashtags, campaign_name, rewards_url, source, dry_run, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    file_id,
                    title.strip() or Path(file_row["original_name"]).stem,
                    caption.strip(),
                    hashtags.strip(),
                    campaign_name.strip(),
                    rewards_url.strip(),
                    source,
                    1 if dry_run else 0,
                    now,
                ),
            )
            for platform in dict.fromkeys(p.strip().lower() for p in platforms if p.strip()):
                task_id = uuid.uuid4().hex
                conn.execute(
                    """
                    INSERT INTO tasks (id, job_id, platform, status, mode, created_at, updated_at)
                    VALUES (?, ?, ?, 'queued', ?, ?, ?)
                    """,
                    (task_id, job_id, platform, "dry_run" if dry_run else "live", now, now),
                )
        return self.get_job(job_id)  # type: ignore[return-value]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            job_row = conn.execute(
                """
                SELECT j.*, f.original_name, f.stored_path, f.size_bytes, f.content_type
                FROM jobs j
                JOIN uploaded_files f ON f.id = j.file_id
                WHERE j.id = ?
                """,
                (job_id,),
            ).fetchone()
            if not job_row:
                return None
            task_rows = conn.execute(
                "SELECT * FROM tasks WHERE job_id = ? ORDER BY created_at ASC, platform ASC",
                (job_id,),
            ).fetchall()
        job = dict(job_row)
        job["dry_run"] = bool(job["dry_run"])
        job["tasks"] = [dict(t) for t in task_rows]
        return job

    def list_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            job_rows = conn.execute(
                """
                SELECT j.*, f.original_name, f.stored_path, f.size_bytes, f.content_type
                FROM jobs j
                JOIN uploaded_files f ON f.id = j.file_id
                ORDER BY j.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            if not job_rows:
                return []
            job_ids = [r["id"] for r in job_rows]
            placeholders = ",".join("?" for _ in job_ids)
            task_rows = conn.execute(
                f"SELECT * FROM tasks WHERE job_id IN ({placeholders}) ORDER BY platform ASC",
                job_ids,
            ).fetchall()
        by_job: dict[str, list[dict[str, Any]]] = {jid: [] for jid in job_ids}
        for t in task_rows:
            by_job[t["job_id"]].append(dict(t))
        result: list[dict[str, Any]] = []
        for row in job_rows:
            item = dict(row)
            item["dry_run"] = bool(item["dry_run"])
            item["tasks"] = by_job.get(item["id"], [])
            result.append(item)
        return result

    def get_task_with_context(self, task_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT t.*, j.file_id, j.title, j.caption, j.hashtags, j.campaign_name,
                       j.rewards_url, j.source, j.dry_run AS job_dry_run,
                       f.original_name, f.stored_path, f.size_bytes, f.content_type
                FROM tasks t
                JOIN jobs j ON j.id = t.job_id
                JOIN uploaded_files f ON f.id = j.file_id
                WHERE t.id = ?
                """,
                (task_id,),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["job_dry_run"] = bool(d["job_dry_run"])
        return d

    def fetch_runnable_tasks(self, now_iso: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        now = now_iso or utc_now()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT t.id
                FROM tasks t
                WHERE (t.status IN ('queued', 'offline_waiting') AND (t.next_retry_at IS NULL OR t.next_retry_at <= ?))
                ORDER BY t.created_at ASC
                LIMIT ?
                """,
                (now, limit),
            ).fetchall()
        tasks = []
        for row in rows:
            ctx = self.get_task_with_context(row["id"])
            if ctx:
                tasks.append(ctx)
        return tasks

    def mark_task_uploading(self, task_id: str, mode: str) -> None:
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = 'uploading', attempts = attempts + 1, mode = ?, error_message = NULL, updated_at = ?
                WHERE id = ?
                """,
                (mode, now, task_id),
            )

    def mark_task_offline_waiting(self, task_id: str, message: str = "Waiting for internet connection") -> None:
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = 'offline_waiting', error_message = ?, next_retry_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (message, now, task_id),
            )

    def mark_task_posted(self, task_id: str, post_id: str, post_url: str, mode: str, note: str = "") -> None:
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = 'posted', post_id = ?, post_url = ?, mode = ?,
                    error_message = NULL, rewards_note = ?, posted_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (post_id, post_url, mode, note, now, now, task_id),
            )
        self.export_links()

    def mark_task_failed(self, task_id: str, error_message: str, next_retry_at: str | None = None) -> None:
        now = utc_now()
        status = "queued" if next_retry_at else "failed"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?, error_message = ?, next_retry_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, error_message[:1000], next_retry_at, now, task_id),
            )

    def retry_task(self, task_id: str) -> bool:
        now = utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE tasks
                SET status = 'queued', attempts = 0, next_retry_at = NULL, error_message = NULL, updated_at = ?
                WHERE id = ? AND status IN ('failed', 'offline_waiting')
                """,
                (now, task_id),
            )
            return cur.rowcount > 0

    def update_rewards_status(self, task_id: str, status: str, note: str = "") -> dict[str, Any] | None:
        if status not in {"pending", "submitted", "skipped"}:
            raise ValueError("status must be pending, submitted, or skipped")
        now = utc_now()
        submitted_at = now if status == "submitted" else None
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE tasks
                SET rewards_status = ?, rewards_note = ?, rewards_submitted_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, note.strip(), submitted_at, now, task_id),
            )
            if cur.rowcount == 0:
                return None
        self.export_links()
        return self.get_task_with_context(task_id)

    def list_posted_links(self, include_submitted: bool = True) -> list[dict[str, Any]]:
        clause = "" if include_submitted else "AND t.rewards_status = 'pending'"
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT t.id AS task_id, t.job_id, t.platform, t.mode, t.post_id, t.post_url,
                       t.rewards_status, t.rewards_note, t.rewards_submitted_at, t.posted_at,
                       j.title, j.caption, j.hashtags, j.campaign_name, j.rewards_url, j.source
                FROM tasks t
                JOIN jobs j ON j.id = t.job_id
                WHERE t.status = 'posted' AND t.post_url IS NOT NULL {clause}
                ORDER BY t.posted_at DESC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def export_links(self) -> None:
        links = self.list_posted_links(include_submitted=True)
        self.links_json_path.parent.mkdir(parents=True, exist_ok=True)
        self.links_json_path.write_text(json.dumps(links, indent=2), encoding="utf-8")

        fieldnames = [
            "posted_at",
            "platform",
            "mode",
            "title",
            "post_url",
            "post_id",
            "campaign_name",
            "rewards_url",
            "rewards_status",
            "rewards_submitted_at",
            "rewards_note",
            "task_id",
            "job_id",
        ]
        with self.links_csv_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for row in links:
                writer.writerow({k: row.get(k, "") for k in fieldnames})

    def stats(self) -> dict[str, int]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM tasks GROUP BY status").fetchall()
            counts = {r["status"]: int(r["cnt"]) for r in rows}
            pending_rewards = conn.execute(
                "SELECT COUNT(*) AS cnt FROM tasks WHERE status = 'posted' AND rewards_status = 'pending'"
            ).fetchone()["cnt"]
            submitted_rewards = conn.execute(
                "SELECT COUNT(*) AS cnt FROM tasks WHERE status = 'posted' AND rewards_status = 'submitted'"
            ).fetchone()["cnt"]
            total_jobs = conn.execute("SELECT COUNT(*) AS cnt FROM jobs").fetchone()["cnt"]
        return {
            "total_jobs": int(total_jobs),
            "queued": counts.get("queued", 0),
            "offline_waiting": counts.get("offline_waiting", 0),
            "uploading": counts.get("uploading", 0),
            "posted": counts.get("posted", 0),
            "failed": counts.get("failed", 0),
            "rewards_pending": int(pending_rewards),
            "rewards_submitted": int(submitted_rewards),
        }
