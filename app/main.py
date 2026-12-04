"""FastAPI application entrypoint for fake115uploader-web."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .client_115 import Client115, QR_LOGIN_APPS
from .config import FILTER_PRESETS, config
from .database import Database
from .runner import EventBus, TaskRunner
from .scanner import list_local_entries, scan_and_filter, seed_demo_media

db = Database(config.db_path)
client_115 = Client115(demo_mode=config.demo_mode)
event_bus = EventBus()
runner = TaskRunner(config, db, client_115, event_bus)


def _seed_demo_initial_state() -> None:
    if not config.demo_mode:
        return
    seed_demo_media(config.media_root)
    if not db.list_bookmarks():
        db.upsert_bookmark("3523837880411621123", "影视", "根目录 / 影视")
        db.upsert_bookmark("3523837880411621126", "华语剧集", "根目录 / 影视 / 华语剧集")
        db.upsert_bookmark("3523837880411621127", "4K 蓝光电影", "根目录 / 影视 / 4K 蓝光电影")
    settings = db.get_settings()
    if settings.get("default_cid") == "0":
        db.update_settings({"default_cid": "3523837880411621123", "default_cid_name": "影视"})


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _seed_demo_initial_state()
    config.sync_uploader_json(db.get_settings())
    runner.start()
    yield
    await runner.stop()


app = FastAPI(
    title="115秒传面板",
    version=__version__,
    lifespan=lifespan,
)


# ---------------- Pydantic Request Models ----------------


class CookieSaveReq(BaseModel):
    cookies: str = Field(..., min_length=1)


class QRStartReq(BaseModel):
    app: str = Field(default="web")


class MkdirReq(BaseModel):
    pid: str = Field(default="0")
    name: str = Field(..., min_length=1, max_length=120)


class BookmarkReq(BaseModel):
    cid: str
    name: str
    path_label: str = ""
    set_default: bool = False


class FilterConfigModel(BaseModel):
    filter_mode: str = "exclude"
    filter_extensions: str = ""
    filter_min_size_mb: float = 0.0
    filter_max_size_mb: float = 0.0
    filter_exclude_hidden: bool = True
    filter_exclude_keywords: str = ""


class PreviewReq(BaseModel):
    source_paths: list[str] = Field(..., min_length=1)
    filter_config: FilterConfigModel


class CreateTaskReq(BaseModel):
    title: str | None = None
    source_paths: list[str] = Field(..., min_length=1)
    target_cid: str = "0"
    target_name: str = "根目录"
    upload_mode: str = Field(default="f", pattern="^[fum]$")
    filter_config: FilterConfigModel


class RetryTaskReq(BaseModel):
    upload_mode: str | None = Field(default=None, pattern="^[fum]$")


# ---------------- System ----------------


@app.get("/api/system/info")
async def get_system_info() -> dict[str, Any]:
    return {
        "version": __version__,
        "demo_mode": config.demo_mode,
        "binary_available": config.binary_available(),
        "fake115_bin": config.fake115_bin,
        "media_root": str(config.media_root),
        "media_readonly": config.is_media_readonly(),
        "filter_presets": FILTER_PRESETS,
        "qr_apps": QR_LOGIN_APPS,
        "stats": db.get_summary_stats(),
    }


# ---------------- Auth & Keepalive ----------------


@app.get("/api/auth/status")
async def get_auth_status(refresh: bool = Query(default=False)) -> dict[str, Any]:
    if refresh or client_115.last_auth_status.get("checked_at", 0) == 0:
        settings = db.get_settings()
        status = await client_115.check_cookie(
            settings.get("cookies", ""),
            http_proxy=settings.get("http_proxy", ""),
        )
        event_bus.publish("auth_status", status)
        return status
    return client_115.last_auth_status


@app.post("/api/auth/cookie")
async def save_cookie(req: CookieSaveReq) -> dict[str, Any]:
    cleaned = req.cookies.strip()
    settings = db.update_settings({"cookies": cleaned})
    config.sync_uploader_json(settings)
    status = await client_115.check_cookie(
        cleaned, http_proxy=settings.get("http_proxy", "")
    )
    event_bus.publish("auth_status", status)
    return status


@app.post("/api/auth/logout")
async def clear_cookie() -> dict[str, Any]:
    settings = db.update_settings({"cookies": ""})
    config.sync_uploader_json(settings)
    status = await client_115.check_cookie("", http_proxy=settings.get("http_proxy", ""))
    event_bus.publish("auth_status", status)
    return status


@app.post("/api/auth/qrcode/start")
async def start_qr_login(req: QRStartReq) -> dict[str, Any]:
    settings = db.get_settings()

    async def _on_qr_cookie(new_cookies: str) -> None:
        updated = db.update_settings({"cookies": new_cookies})
        config.sync_uploader_json(updated)
        st = await client_115.check_cookie(
            new_cookies, http_proxy=updated.get("http_proxy", "")
        )
        event_bus.publish("auth_status", st)

    try:
        session = await client_115.start_qr_login(
            app=req.app,
            on_success=_on_qr_cookie,
            http_proxy=settings.get("http_proxy", ""),
        )
        return session.to_dict()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/auth/qrcode/status/{uid}")
async def get_qr_status(uid: str) -> dict[str, Any]:
    session = client_115.get_qr_session(uid)
    if not session:
        raise HTTPException(status_code=404, detail="二维码会话不存在或已清理")
    return session.to_dict()


# ---------------- Local Directory Browser & Filter Preview ----------------


@app.get("/api/local/list")
async def api_local_list(
    path: str = Query(default=""),
    search: str = Query(default=""),
    sort: str = Query(default="mtime_desc"),
) -> dict[str, Any]:
    try:
        return list_local_entries(config.media_root, rel_path=path, search=search, sort_by=sort)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/local/preview")
async def api_local_preview(req: PreviewReq) -> dict[str, Any]:
    try:
        return scan_and_filter(
            config.media_root,
            req.source_paths,
            req.filter_config.model_dump(),
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------- 115 Cloud Directory Browser & Bookmarks ----------------


@app.get("/api/cloud/list")
async def api_cloud_list(
    cid: str = Query(default="0"),
    search: str = Query(default=""),
) -> dict[str, Any]:
    settings = db.get_settings()
    try:
        return await client_115.list_folders(
            settings.get("cookies", ""),
            cid=cid,
            search=search,
            http_proxy=settings.get("http_proxy", ""),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/cloud/mkdir")
async def api_cloud_mkdir(req: MkdirReq) -> dict[str, Any]:
    settings = db.get_settings()
    try:
        return await client_115.create_folder(
            settings.get("cookies", ""),
            pid=req.pid,
            name=req.name,
            http_proxy=settings.get("http_proxy", ""),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/cloud/bookmarks")
async def api_list_bookmarks() -> list[dict[str, Any]]:
    return db.list_bookmarks()


@app.post("/api/cloud/bookmarks")
async def api_upsert_bookmark(req: BookmarkReq) -> dict[str, Any]:
    bm = db.upsert_bookmark(req.cid, req.name, req.path_label)
    if req.set_default:
        settings = db.update_settings(
            {"default_cid": str(req.cid), "default_cid_name": req.name}
        )
        config.sync_uploader_json(settings)
    return bm


@app.delete("/api/cloud/bookmarks/{cid}")
async def api_delete_bookmark(cid: str) -> dict[str, bool]:
    db.delete_bookmark(cid)
    return {"ok": True}


# ---------------- Task Queue ----------------


@app.get("/api/tasks")
async def api_list_tasks(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    return {
        "tasks": db.list_tasks(limit=limit),
        "stats": db.get_summary_stats(),
    }


@app.post("/api/tasks")
async def api_create_task(req: CreateTaskReq) -> dict[str, Any]:
    try:
        scanned = scan_and_filter(
            config.media_root,
            req.source_paths,
            req.filter_config.model_dump(),
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not scanned["included"]:
        raise HTTPException(
            status_code=400,
            detail=f"过滤后没有可秒传的文件（共扫描 {scanned['summary']['total_scanned']} 个文件，全部被当前过滤规则跳过）",
        )

    if req.title and req.title.strip():
        title = req.title.strip()
    else:
        first_name = Path(req.source_paths[0]).name or req.source_paths[0]
        title = (
            first_name
            if len(req.source_paths) == 1
            else f"{first_name} 等 {len(req.source_paths)} 项"
        )

    task = db.create_task(
        title=title,
        source_paths=req.source_paths,
        target_cid=req.target_cid,
        target_name=req.target_name or req.target_cid,
        upload_mode=req.upload_mode,
        filter_config=req.filter_config.model_dump(),
        included_files=scanned["included"],
        skipped_files=scanned["skipped"],
    )
    event_bus.publish("task_update", {"task": task})
    runner.notify_queue()
    return task


@app.get("/api/tasks/{task_id}")
async def api_get_task(
    task_id: int, file_status: str = Query(default="all")
) -> dict[str, Any]:
    task = db.get_task(task_id, include_log=True)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    task["files"] = db.get_task_files(task_id, status=file_status)
    return task


@app.post("/api/tasks/{task_id}/cancel")
async def api_cancel_task(task_id: int) -> dict[str, Any]:
    ok = await runner.cancel_task(task_id)
    if not ok:
        raise HTTPException(status_code=400, detail="当前任务不在运行中或排队中，无法取消")
    return {"ok": True, "task": db.get_task(task_id, include_log=False)}


@app.post("/api/tasks/{task_id}/retry")
async def api_retry_task(task_id: int, req: RetryTaskReq | None = None) -> dict[str, Any]:
    task = db.get_task(task_id, include_log=False)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task["status"] == "running":
        raise HTTPException(status_code=400, detail="任务正在运行中，请先中止或等待结束")

    new_mode = req.upload_mode if req else None
    count = db.requeue_failed_files(task_id, new_mode=new_mode)
    if count == 0:
        raise HTTPException(status_code=400, detail="没有需要重试的失败或未完成文件")

    updated = db.get_task(task_id, include_log=False)
    if updated:
        event_bus.publish("task_update", {"task": updated})
    runner.notify_queue()
    return {"ok": True, "requeued_files": count, "task": updated}


@app.delete("/api/tasks/{task_id}")
async def api_delete_task(task_id: int) -> dict[str, bool]:
    ok = db.delete_task(task_id)
    if not ok:
        raise HTTPException(status_code=400, detail="无法删除运行中的任务或任务不存在")
    return {"ok": True}


# ---------------- Settings ----------------


@app.get("/api/settings")
async def api_get_settings() -> dict[str, Any]:
    settings = db.get_settings()
    safe = dict(settings)
    raw_cookie = str(safe.get("cookies", ""))
    safe["has_cookie"] = bool(raw_cookie.strip())
    safe["cookie_preview"] = (
        f"{raw_cookie[:24]}...{raw_cookie[-12:]}" if len(raw_cookie) > 40 else raw_cookie
    )
    safe.pop("cookies", None)
    return safe


@app.put("/api/settings")
async def api_update_settings(payload: dict[str, Any]) -> dict[str, Any]:
    # Never blank out cookie unless explicitly provided as non-empty string
    updates = dict(payload)
    if "cookies" in updates and not str(updates["cookies"]).strip():
        updates.pop("cookies")
    settings = db.update_settings(updates)
    config.sync_uploader_json(settings)
    return await api_get_settings()


# ---------------- SSE Live Event Stream ----------------


@app.get("/api/events")
async def api_events(request: Request) -> StreamingResponse:
    queue = event_bus.subscribe()

    async def stream():
        try:
            # Initial snapshot
            init_payload = json.dumps(
                {"auth": client_115.last_auth_status, "stats": db.get_summary_stats()},
                ensure_ascii=False,
            )
            yield f"event: connected\ndata: {init_payload}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    body = json.dumps(msg["data"], ensure_ascii=False)
                    yield f"event: {msg['event']}\ndata: {body}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            event_bus.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------- Static Frontend ----------------

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/")
async def index_page() -> FileResponse:
    return FileResponse(str(WEB_DIR / "index.html"))
