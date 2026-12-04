"""SQLite persistence layer for settings, bookmarks, tasks, and file items."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .config import DEFAULT_SETTINGS


def _now_ts() -> float:
    return time.time()


class Database:
    """Thread-safe SQLite storage with WAL mode for task queue persistence."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS bookmarks (
                    cid TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    path_label TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    source_paths_json TEXT NOT NULL,
                    target_cid TEXT NOT NULL,
                    target_name TEXT NOT NULL DEFAULT '',
                    upload_mode TEXT NOT NULL DEFAULT 'f',
                    filter_config_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'queued',
                    total_files INTEGER NOT NULL DEFAULT 0,
                    skipped_files INTEGER NOT NULL DEFAULT 0,
                    completed_files INTEGER NOT NULL DEFAULT 0,
                    success_files INTEGER NOT NULL DEFAULT 0,
                    failed_files INTEGER NOT NULL DEFAULT 0,
                    total_bytes INTEGER NOT NULL DEFAULT 0,
                    success_bytes INTEGER NOT NULL DEFAULT 0,
                    current_file TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    log_text TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL
                );

                CREATE TABLE IF NOT EXISTS task_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                    local_path TEXT NOT NULL,
                    rel_dir TEXT NOT NULL DEFAULT '',
                    file_name TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    skip_reason TEXT NOT NULL DEFAULT '',
                    target_sub_cid TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_task_files_task_status
                    ON task_files(task_id, status);
                """
            )
            # Recover any tasks left in 'running' state after an unclean restart.
            conn.execute(
                """
                UPDATE tasks
                SET status = 'interrupted',
                    error_message = '容器或服务重启，任务已中断（可一键重试未完成文件）',
                    finished_at = COALESCE(finished_at, ?)
                WHERE status = 'running'
                """,
                (_now_ts(),),
            )
            conn.execute(
                """
                UPDATE task_files
                SET status = 'failed',
                    error_message = '服务重启中断',
                    updated_at = ?
                WHERE status = 'running'
                """,
                (_now_ts(),),
            )

    # ---------------- Settings ----------------

    def get_settings(self) -> dict[str, Any]:
        merged = dict(DEFAULT_SETTINGS)
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            for row in rows:
                try:
                    merged[row["key"]] = json.loads(row["value"])
                except json.JSONDecodeError:
                    merged[row["key"]] = row["value"]
        return merged

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            for key, value in updates.items():
                if key not in DEFAULT_SETTINGS:
                    continue
                conn.execute(
                    """
                    INSERT INTO settings (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, json.dumps(value, ensure_ascii=False)),
                )
        return self.get_settings()

    # ---------------- Bookmarks ----------------

    def list_bookmarks(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT cid, name, path_label, created_at FROM bookmarks ORDER BY created_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_bookmark(self, cid: str, name: str, path_label: str = "") -> dict[str, Any]:
        ts = _now_ts()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bookmarks (cid, name, path_label, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cid) DO UPDATE SET name = excluded.name, path_label = excluded.path_label
                """,
                (str(cid), name, path_label, ts),
            )
        return {"cid": str(cid), "name": name, "path_label": path_label, "created_at": ts}

    def delete_bookmark(self, cid: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM bookmarks WHERE cid = ?", (str(cid),))

    # ---------------- Tasks ----------------

    def create_task(
        self,
        *,
        title: str,
        source_paths: list[str],
        target_cid: str,
        target_name: str,
        upload_mode: str,
        filter_config: dict[str, Any],
        included_files: list[dict[str, Any]],
        skipped_files: list[dict[str, Any]],
    ) -> dict[str, Any]:
        ts = _now_ts()
        total_bytes = sum(int(f["size_bytes"]) for f in included_files)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO tasks (
                    title, source_paths_json, target_cid, target_name, upload_mode,
                    filter_config_json, status, total_files, skipped_files,
                    total_bytes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)
                """,
                (
                    title,
                    json.dumps(source_paths, ensure_ascii=False),
                    str(target_cid),
                    target_name,
                    upload_mode,
                    json.dumps(filter_config, ensure_ascii=False),
                    len(included_files),
                    len(skipped_files),
                    total_bytes,
                    ts,
                ),
            )
            task_id = int(cur.lastrowid)
            file_rows = [
                (
                    task_id,
                    f["local_path"],
                    f["rel_dir"],
                    f["file_name"],
                    int(f["size_bytes"]),
                    "pending",
                    "",
                    ts,
                )
                for f in included_files
            ] + [
                (
                    task_id,
                    f["local_path"],
                    f["rel_dir"],
                    f["file_name"],
                    int(f["size_bytes"]),
                    "skipped",
                    f.get("skip_reason", ""),
                    ts,
                )
                for f in skipped_files
            ]
            conn.executemany(
                """
                INSERT INTO task_files (
                    task_id, local_path, rel_dir, file_name, size_bytes,
                    status, skip_reason, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                file_rows,
            )
        return self.get_task(task_id)  # type: ignore[return-value]

    def _hydrate_task(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["source_paths"] = json.loads(d.pop("source_paths_json", "[]") or "[]")
        d["filter_config"] = json.loads(d.pop("filter_config_json", "{}") or "{}")
        return d

    def get_task(self, task_id: int, include_log: bool = True) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not row:
                return None
            data = self._hydrate_task(row)
            if not include_log:
                data.pop("log_text", None)
            return data

    def list_tasks(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, title, source_paths_json, target_cid, target_name, upload_mode,
                       filter_config_json, status, total_files, skipped_files,
                       completed_files, success_files, failed_files, total_bytes,
                       success_bytes, current_file, error_message, created_at,
                       started_at, finished_at
                FROM tasks
                ORDER BY
                    CASE status
                        WHEN 'running' THEN 0
                        WHEN 'queued' THEN 1
                        ELSE 2
                    END,
                    id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._hydrate_task(r) for r in rows]

    def next_queued_task(self) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE status = 'queued' ORDER BY id ASC LIMIT 1"
            ).fetchone()
            return self._hydrate_task(row) if row else None

    def get_task_files(
        self, task_id: int, status: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if status and status != "all":
                rows = conn.execute(
                    "SELECT * FROM task_files WHERE task_id = ? AND status = ? ORDER BY id ASC",
                    (task_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM task_files WHERE task_id = ? ORDER BY id ASC",
                    (task_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def update_task_fields(self, task_id: int, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [task_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {cols} WHERE id = ?", vals)

    def append_task_log(self, task_id: int, line: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET log_text = log_text || ? WHERE id = ?",
                (line + "\n", task_id),
            )

    def update_file_status(
        self,
        file_id: int,
        status: str,
        *,
        error_message: str = "",
        target_sub_cid: str | None = None,
    ) -> None:
        ts = _now_ts()
        with self._lock, self._connect() as conn:
            if target_sub_cid is not None:
                conn.execute(
                    """
                    UPDATE task_files
                    SET status = ?, error_message = ?, target_sub_cid = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status, error_message, str(target_sub_cid), ts, file_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE task_files
                    SET status = ?, error_message = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status, error_message, ts, file_id),
                )

    def recount_task_progress(self, task_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS ok_cnt,
                    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS fail_cnt,
                    SUM(CASE WHEN status IN ('success', 'failed') THEN 1 ELSE 0 END) AS done_cnt,
                    SUM(CASE WHEN status = 'success' THEN size_bytes ELSE 0 END) AS ok_bytes
                FROM task_files
                WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
            ok_cnt = int(row["ok_cnt"] or 0)
            fail_cnt = int(row["fail_cnt"] or 0)
            done_cnt = int(row["done_cnt"] or 0)
            ok_bytes = int(row["ok_bytes"] or 0)
            conn.execute(
                """
                UPDATE tasks
                SET completed_files = ?, success_files = ?, failed_files = ?, success_bytes = ?
                WHERE id = ?
                """,
                (done_cnt, ok_cnt, fail_cnt, ok_bytes, task_id),
            )
        return self.get_task(task_id, include_log=False)

    def requeue_failed_files(self, task_id: int, new_mode: str | None = None) -> int:
        """Reset failed/pending/interrupted files back to pending and re-enqueue the task."""
        ts = _now_ts()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE task_files
                SET status = 'pending', error_message = '', updated_at = ?
                WHERE task_id = ? AND status IN ('failed', 'pending', 'running')
                """,
                (ts, task_id),
            )
            count = cur.rowcount
            if count > 0:
                if new_mode in {"f", "u", "m"}:
                    conn.execute(
                        """
                        UPDATE tasks
                        SET status = 'queued', upload_mode = ?, error_message = '',
                            current_file = '', finished_at = NULL
                        WHERE id = ?
                        """,
                        (new_mode, task_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE tasks
                        SET status = 'queued', error_message = '',
                            current_file = '', finished_at = NULL
                        WHERE id = ?
                        """,
                        (task_id,),
                    )
        self.recount_task_progress(task_id)
        return count

    def delete_task(self, task_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM tasks WHERE id = ? AND status != 'running'", (task_id,)
            )
            return cur.rowcount > 0

    def get_summary_stats(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_tasks,
                    SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) AS running_tasks,
                    SUM(CASE WHEN status = 'queued' THEN 1 ELSE 0 END) AS queued_tasks,
                    SUM(success_files) AS total_success_files,
                    SUM(failed_files) AS total_failed_files,
                    SUM(skipped_files) AS total_skipped_files,
                    SUM(success_bytes) AS total_saved_bytes
                FROM tasks
                """
            ).fetchone()
            return {
                "total_tasks": int(row["total_tasks"] or 0),
                "running_tasks": int(row["running_tasks"] or 0),
                "queued_tasks": int(row["queued_tasks"] or 0),
                "total_success_files": int(row["total_success_files"] or 0),
                "total_failed_files": int(row["total_failed_files"] or 0),
                "total_skipped_files": int(row["total_skipped_files"] or 0),
                "total_saved_bytes": int(row["total_saved_bytes"] or 0),
            }
