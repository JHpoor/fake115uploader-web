"""Persistent serial task queue worker backed by fake115uploader binary."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from .client_115 import Client115
from .config import AppConfig
from .database import Database

RE_START_FILE = re.compile(r"(?:秒传|普通|断点续传)模式上传文件：(.+)$")
RE_SUCCESS_FILE = re.compile(r"(?:秒传|普通|断点续传)模式上传\s+(.+?)\s+成功$")
RE_FAILED_HEADER = re.compile(r"上传失败的文件（(\d+)）")
RE_SECTION_HEADER = re.compile(r"^(?:上传成功的文件|上传失败的文件|保存上传进度的文件)")


class EventBus:
    """In-process pub/sub fan-out for Server-Sent Events (SSE)."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def publish(self, event: str, data: dict[str, Any]) -> None:
        msg = {"event": event, "data": data}
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q in list(self._subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)


class TaskRunner:
    """Serial background queue runner wrapping fake115uploader."""

    def __init__(self, cfg: AppConfig, db: Database, client: Client115, bus: EventBus) -> None:
        self.cfg = cfg
        self.db = db
        self.client = client
        self.bus = bus

        self._wakeup = asyncio.Event()
        self._worker_task: asyncio.Task[Any] | None = None
        self._keepalive_task: asyncio.Task[Any] | None = None
        self._active_task_id: int | None = None
        self._active_proc: asyncio.subprocess.Process | None = None
        self._cancel_requested: set[int] = set()
        self._stopping = False

    def start(self) -> None:
        self._stopping = False
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker_loop())
        if self._keepalive_task is None or self._keepalive_task.done():
            self._keepalive_task = asyncio.create_task(self._keepalive_loop())
        self.notify_queue()

    async def stop(self) -> None:
        self._stopping = True
        self._wakeup.set()
        if self._active_proc and self._active_proc.returncode is None:
            try:
                self._active_proc.terminate()
            except ProcessLookupError:
                pass
        for t in (self._worker_task, self._keepalive_task):
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass

    def notify_queue(self) -> None:
        self._wakeup.set()

    async def cancel_task(self, task_id: int) -> bool:
        task = self.db.get_task(task_id, include_log=False)
        if not task:
            return False
        if task["status"] == "queued":
            self.db.update_task_fields(
                task_id,
                status="canceled",
                error_message="用户已取消排队任务",
                finished_at=time.time(),
            )
            self._emit_task_update(task_id)
            return True
        if task["status"] == "running" and self._active_task_id == task_id:
            self._cancel_requested.add(task_id)
            self._log(task_id, "收到用户中止指令，正在停止底层 fake115uploader 进程...")
            if self._active_proc and self._active_proc.returncode is None:
                try:
                    self._active_proc.terminate()
                except ProcessLookupError:
                    pass
            return True
        return False

    def _log(self, task_id: int, message: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {message}"
        self.db.append_task_log(task_id, line)
        self.bus.publish("task_log", {"task_id": task_id, "line": line})

    def _emit_task_update(self, task_id: int) -> None:
        task = self.db.get_task(task_id, include_log=False)
        if task:
            self.bus.publish("task_update", {"task": task})

    # ---------------- Keepalive Background Monitor ----------------

    async def _keepalive_loop(self) -> None:
        while not self._stopping:
            settings = self.db.get_settings()
            status = await self.client.check_cookie(
                settings.get("cookies", ""),
                http_proxy=settings.get("http_proxy", ""),
            )
            self.bus.publish("auth_status", status)
            interval_min = max(1, int(settings.get("keepalive_interval_min", 30) or 30))
            try:
                await asyncio.sleep(interval_min * 60)
            except asyncio.CancelledError:
                return

    # ---------------- Main Serial Queue Loop ----------------

    async def _worker_loop(self) -> None:
        while not self._stopping:
            task = self.db.next_queued_task()
            if not task:
                self._wakeup.clear()
                try:
                    await asyncio.wait_for(self._wakeup.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
                continue

            task_id = int(task["id"])
            self._active_task_id = task_id
            self._cancel_requested.discard(task_id)
            try:
                await self._execute_task(task)
            except Exception as exc:
                self._log(task_id, f"任务执行发生未捕获异常: {exc}")
                self.db.update_task_fields(
                    task_id,
                    status="failed",
                    error_message=str(exc),
                    current_file="",
                    finished_at=time.time(),
                )
                self._emit_task_update(task_id)
            finally:
                self._active_task_id = None
                self._active_proc = None
                self._cancel_requested.discard(task_id)

    async def _execute_task(self, task: dict[str, Any]) -> None:
        task_id = int(task["id"])
        settings = self.db.get_settings()
        cookies = str(settings.get("cookies", "")).strip()
        http_proxy = str(settings.get("http_proxy", "")).strip()

        self.db.update_task_fields(
            task_id,
            status="running",
            started_at=task.get("started_at") or time.time(),
            error_message="",
        )
        self._emit_task_update(task_id)

        mode_labels = {
            "f": "纯秒传 (-f)",
            "u": "秒传+普通上传 (-u)",
            "m": "秒传+断点续传 (-m)",
        }
        upload_mode = task.get("upload_mode", "f")
        self._log(
            task_id,
            f"=== 任务 #{task_id} 启动 | 目标: {task.get('target_name') or task['target_cid']} (cid={task['target_cid']}) | 模式: {mode_labels.get(upload_mode, upload_mode)} ===",
        )

        # 1. Pre-flight Cookie check
        auth = await self.client.check_cookie(cookies, http_proxy=http_proxy)
        self.bus.publish("auth_status", auth)
        if not auth["valid"]:
            msg = f"115 登录态失效：{auth['message']}。已暂停执行，请扫码续期后点击重试。"
            self._log(task_id, f"[拦截] {msg}")
            self.db.update_task_fields(
                task_id,
                status="failed",
                error_message=msg,
                current_file="",
                finished_at=time.time(),
            )
            self._emit_task_update(task_id)
            return

        pending_files = self.db.get_task_files(task_id, status="pending")
        if not pending_files:
            self._log(task_id, "没有待上传的文件，任务直接完成。")
            self.db.update_task_fields(
                task_id, status="completed", current_file="", finished_at=time.time()
            )
            self._emit_task_update(task_id)
            return

        # Decide real binary vs demo simulator
        use_simulator = self.cfg.demo_mode and (
            not self.cfg.binary_available() or not cookies
        )
        if not use_simulator and not self.cfg.binary_available():
            msg = (
                f"未找到 fake115uploader 可执行文件（检测路径: {self.cfg.fake115_bin}）。"
                "请使用 Docker 部署或通过 FAKE115_BIN 指定程序路径。"
            )
            self._log(task_id, f"[错误] {msg}")
            self.db.update_task_fields(
                task_id,
                status="failed",
                error_message=msg,
                current_file="",
                finished_at=time.time(),
            )
            self._emit_task_update(task_id)
            return

        # Sync fake115uploader.json for real binary execution
        if not use_simulator:
            self.cfg.sync_uploader_json(settings)

        # 2. Group pending files by relative directory so folder structure is preserved
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for f in pending_files:
            grouped[str(f["rel_dir"] or "")].append(f)

        folder_cache: dict[tuple[str, str], str] = {}
        root_cid = str(task["target_cid"])

        for rel_dir, files in grouped.items():
            if task_id in self._cancel_requested:
                break

            try:
                sub_cid = await self.client.ensure_subpath(
                    cookies, root_cid, rel_dir, folder_cache, http_proxy=http_proxy
                )
            except Exception as exc:
                err_text = f"创建/定位 115 子目录 '{rel_dir}' 失败: {exc}"
                self._log(task_id, f"[错误] {err_text}")
                for item in files:
                    self.db.update_file_status(item["id"], "failed", error_message=err_text)
                self.db.recount_task_progress(task_id)
                self._emit_task_update(task_id)
                continue

            if rel_dir:
                self._log(task_id, f"已定位 115 目录: {rel_dir} -> cid={sub_cid} ({len(files)} 个文件)")

            # Chunk into batches of 100 files per fake115uploader invocation
            batch_size = 100
            for idx in range(0, len(files), batch_size):
                if task_id in self._cancel_requested:
                    break
                batch = files[idx : idx + batch_size]
                if use_simulator:
                    await self._run_demo_batch(task_id, upload_mode, sub_cid, batch)
                else:
                    await self._run_real_batch(
                        task_id, upload_mode, sub_cid, batch, settings
                    )

        # 3. Finalize task status
        updated = self.db.recount_task_progress(task_id) or task
        if task_id in self._cancel_requested:
            # Mark any still-running or pending files
            for rem in self.db.get_task_files(task_id, status="running"):
                self.db.update_file_status(rem["id"], "failed", error_message="用户已中止")
            self.db.recount_task_progress(task_id)
            self.db.update_task_fields(
                task_id,
                status="canceled",
                current_file="",
                error_message="任务已被用户中止（可一键重试未完成文件）",
                finished_at=time.time(),
            )
            self._log(task_id, "=== 任务已中止 ===")
        else:
            ok_cnt = int(updated["success_files"])
            fail_cnt = int(updated["failed_files"])
            if fail_cnt == 0:
                final_status = "completed"
                err = ""
            elif ok_cnt > 0:
                final_status = "partial_failed"
                err = f"{fail_cnt} 个文件秒传/上传失败，可点击「重试失败项」单独重跑"
            else:
                final_status = "failed"
                err = f"全部 {fail_cnt} 个文件失败，请查看日志详情"

            self.db.update_task_fields(
                task_id,
                status=final_status,
                current_file="",
                error_message=err,
                finished_at=time.time(),
            )
            self._log(
                task_id,
                f"=== 任务结束 | 成功: {ok_cnt} | 失败: {fail_cnt} | 已过滤跳过: {updated['skipped_files']} ===",
            )
        self._emit_task_update(task_id)

    # ---------------- Real fake115uploader Subprocess ----------------

    async def _run_real_batch(
        self,
        task_id: int,
        upload_mode: str,
        sub_cid: str,
        batch: list[dict[str, Any]],
        settings: dict[str, Any],
    ) -> None:
        flag = f"-{upload_mode}" if upload_mode in {"f", "u", "m"} else "-f"
        cmd: list[str] = [
            self.cfg.fake115_bin,
            "-l",
            str(self.cfg.uploader_config_path),
            "-c",
            str(sub_cid),
            "-d",
            str(self.cfg.resume_dir),
            "-http-retry",
            str(int(settings.get("http_retry", 3) or 0)),
        ]
        parts_num = int(settings.get("parts_num", 0) or 0)
        if parts_num > 0:
            cmd.extend(["-parts-num", str(parts_num)])
        if settings.get("aliyun_internal"):
            cmd.append("-a")
        if settings.get("verbose_log"):
            cmd.append("-v")

        # File paths MUST come last after -f / -u / -m
        cmd.append(flag)
        path_to_file: dict[str, dict[str, Any]] = {}
        for item in batch:
            lp = str(item["local_path"])
            cmd.append(lp)
            path_to_file[lp] = item
            path_to_file[Path(lp).as_posix()] = item

        self._log(
            task_id,
            f"调用底层引擎: fake115uploader -c {sub_cid} {flag} <{len(batch)} 个文件>",
        )

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(self.cfg.data_dir),
        )
        self._active_proc = proc

        in_failed_section = False
        current_item: dict[str, Any] | None = None
        last_error_hint = ""

        assert proc.stdout is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            # Suppress harmless non-tty warning from fake115uploader's keyboard listener
            if "getInput() error: open /dev/tty" in line:
                continue

            self._log(task_id, f"  {line}")

            # Check section switches at summary footer
            if RE_FAILED_HEADER.search(line):
                in_failed_section = True
                continue
            if RE_SECTION_HEADER.search(line):
                in_failed_section = False
                continue

            if in_failed_section:
                matched = self._match_path(line, path_to_file)
                if matched:
                    self.db.update_file_status(
                        matched["id"],
                        "failed",
                        error_message=last_error_hint or "未命中秒传或上传失败",
                        target_sub_cid=sub_cid,
                    )
                    self.db.recount_task_progress(task_id)
                    self._emit_task_update(task_id)
                continue

            m_start = RE_START_FILE.search(line)
            if m_start:
                fpath = m_start.group(1).strip()
                matched = self._match_path(fpath, path_to_file)
                if matched:
                    current_item = matched
                    self.db.update_file_status(
                        matched["id"], "running", target_sub_cid=sub_cid
                    )
                    self.db.update_task_fields(task_id, current_file=matched["file_name"])
                    self._emit_task_update(task_id)
                continue

            m_ok = RE_SUCCESS_FILE.search(line)
            if m_ok:
                fpath = m_ok.group(1).strip()
                matched = self._match_path(fpath, path_to_file)
                if matched:
                    self.db.update_file_status(
                        matched["id"], "success", target_sub_cid=sub_cid
                    )
                    self.db.recount_task_progress(task_id)
                    self._emit_task_update(task_id)
                continue

            if "失败" in line or "error" in line.lower():
                last_error_hint = line[:200]
                if current_item:
                    self.db.update_file_status(
                        current_item["id"],
                        "failed",
                        error_message=last_error_hint,
                        target_sub_cid=sub_cid,
                    )
                    self.db.recount_task_progress(task_id)
                    self._emit_task_update(task_id)

        rc = await proc.wait()
        self._active_proc = None

        # Any file in batch still 'pending' or 'running' after process exits -> failed
        if task_id not in self._cancel_requested:
            refreshed = {f["id"]: f for f in self.db.get_task_files(task_id)}
            for item in batch:
                st = refreshed.get(item["id"], {}).get("status")
                if st in {"pending", "running"}:
                    self.db.update_file_status(
                        item["id"],
                        "failed",
                        error_message=last_error_hint or f"进程退出(code={rc})，未确认成功",
                        target_sub_cid=sub_cid,
                    )
            self.db.recount_task_progress(task_id)
            self._emit_task_update(task_id)

    @staticmethod
    def _match_path(candidate: str, mapping: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        if candidate in mapping:
            return mapping[candidate]
        norm = candidate.replace("\\", "/")
        if norm in mapping:
            return mapping[norm]
        for k, v in mapping.items():
            if k.endswith(candidate) or candidate.endswith(v["file_name"]):
                return v
        return None

    # ---------------- Demo Simulator ----------------

    async def _run_demo_batch(
        self,
        task_id: int,
        upload_mode: str,
        sub_cid: str,
        batch: list[dict[str, Any]],
    ) -> None:
        mode_name = {"f": "秒传", "u": "普通", "m": "断点续传"}.get(upload_mode, "秒传")
        self._log(
            task_id,
            f"[DEMO 模拟] fake115uploader -c {sub_cid} -{upload_mode} <{len(batch)} 个文件>",
        )
        # In pure -f mode on first run of >=4 files, simulate 1 fast-upload miss so user can test "Retry Failed"!
        simulate_miss_idx = len(batch) - 2 if (upload_mode == "f" and len(batch) >= 4) else -1

        for idx, item in enumerate(batch):
            if task_id in self._cancel_requested:
                break

            self.db.update_file_status(item["id"], "running", target_sub_cid=sub_cid)
            self.db.update_task_fields(task_id, current_file=item["file_name"])
            self._log(task_id, f"  {mode_name}模式上传文件：{item['local_path']}")
            self._emit_task_update(task_id)

            # Simulate SHA1 hashing time (fast enough for live interactive preview)
            for _ in range(6):
                if task_id in self._cancel_requested:
                    return
                await asyncio.sleep(0.12)

            if idx == simulate_miss_idx:
                err = "秒传未命中：115 服务器暂无该文件特征（可一键重试并切换 -m 断点续传补传）"
                self._log(task_id, f"  秒传模式上传 {item['local_path']} 失败: 未命中秒传")
                self.db.update_file_status(
                    item["id"], "failed", error_message=err, target_sub_cid=sub_cid
                )
            else:
                self._log(task_id, f"  {mode_name}模式上传 {item['local_path']} 成功")
                self.db.update_file_status(
                    item["id"], "success", target_sub_cid=sub_cid
                )

            self.db.recount_task_progress(task_id)
            self._emit_task_update(task_id)
