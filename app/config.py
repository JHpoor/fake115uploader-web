"""Application configuration and fake115uploader.json synchronization."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


class AppConfig:
    """Runtime paths and environment configuration."""

    def __init__(self) -> None:
        self.base_dir = Path(__file__).resolve().parent.parent
        self.demo_mode = _env_bool("DEMO_MODE", False)
        self.data_dir = Path(os.getenv("DATA_DIR", str(self.base_dir / "data"))).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)

        default_media = (
            self.data_dir / "demo_media"
            if self.demo_mode
            else Path("/media") if os.name != "nt" else self.base_dir / "media"
        )
        self.media_root = Path(os.getenv("MEDIA_ROOT", str(default_media))).resolve()
        self.media_root.mkdir(parents=True, exist_ok=True)

        self.db_path = self.data_dir / "panel.db"
        self.uploader_config_path = self.data_dir / "fake115uploader.json"
        self.resume_dir = self.data_dir / "resume"
        self.resume_dir.mkdir(parents=True, exist_ok=True)
        self.result_dir = self.data_dir / "results"
        self.result_dir.mkdir(parents=True, exist_ok=True)

        self.host = os.getenv("HOST", "0.0.0.0")
        self.port = int(os.getenv("PORT", "8115"))
        self.fake115_bin = self._detect_binary()

    def _detect_binary(self) -> str:
        env_bin = os.getenv("FAKE115_BIN", "").strip()
        if env_bin and Path(env_bin).exists():
            return env_bin
        for candidate in ("fake115uploader", "fake115uploader.exe"):
            found = shutil.which(candidate)
            if found:
                return found
        for local_path in (
            Path("/usr/local/bin/fake115uploader"),
            self.base_dir / "bin" / "fake115uploader",
            self.base_dir / "bin" / "fake115uploader.exe",
        ):
            if local_path.exists():
                return str(local_path)
        return "fake115uploader"

    def binary_available(self) -> bool:
        p = Path(self.fake115_bin)
        if p.is_absolute():
            return p.exists()
        return shutil.which(self.fake115_bin) is not None

    def is_media_readonly(self) -> bool:
        """Check whether MEDIA_ROOT is read-only (best-effort safety indicator)."""
        if self.demo_mode:
            return True
        test_file = self.media_root / ".write_probe_tmp"
        try:
            test_file.write_text("probe", encoding="utf-8")
            test_file.unlink(missing_ok=True)
            return False
        except OSError:
            return True

    def sync_uploader_json(self, settings: dict[str, Any]) -> Path:
        """Write fake115uploader.json from persisted panel settings."""
        payload = {
            "cookies": settings.get("cookies", ""),
            "cid": int(settings.get("default_cid", "0") or 0),
            "resultDir": str(self.result_dir),
            "httpRetry": int(settings.get("http_retry", 3) or 0),
            "httpProxy": settings.get("http_proxy", "") or "",
            "ossProxy": settings.get("oss_proxy", "") or "",
            "partsNum": int(settings.get("parts_num", 0) or 0),
        }
        self.uploader_config_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return self.uploader_config_path


DEFAULT_SETTINGS: dict[str, Any] = {
    "cookies": "",
    "default_cid": "0",
    "default_cid_name": "根目录",
    "upload_mode": "f",  # f = pure fast upload, u = fast+normal, m = fast+multipart
    "http_retry": 3,
    "http_proxy": "",
    "oss_proxy": "",
    "parts_num": 0,
    "aliyun_internal": False,
    "verbose_log": False,
    "keepalive_interval_min": 30,
    "filter_preset": "exclude_junk",
    "filter_mode": "exclude",  # include | exclude | none
    "filter_extensions": ".nfo,.jpg,.jpeg,.png,.gif,.webp,.bmp,.torrent,.txt,.url,.html,.ds_store,.db",
    "filter_min_size_mb": 1.0,
    "filter_max_size_mb": 0.0,
    "filter_exclude_hidden": True,
    "filter_exclude_keywords": "sample,trailer",
}

FILTER_PRESETS: dict[str, dict[str, Any]] = {
    "video_only": {
        "name": "仅影视视频",
        "desc": "仅保留主流视频与光盘镜像，过滤封面/字幕/杂项",
        "filter_mode": "include",
        "filter_extensions": ".mp4,.mkv,.ts,.m2ts,.avi,.mov,.wmv,.flv,.rmvb,.webm,.iso",
        "filter_min_size_mb": 10.0,
        "filter_max_size_mb": 0.0,
        "filter_exclude_hidden": True,
        "filter_exclude_keywords": "sample,trailer",
    },
    "video_and_subs": {
        "name": "视频 + 字幕",
        "desc": "保留影视视频与常见外挂字幕文件",
        "filter_mode": "include",
        "filter_extensions": ".mp4,.mkv,.ts,.m2ts,.avi,.mov,.wmv,.iso,.srt,.ass,.ssa,.sup,.sub,.vtt",
        "filter_min_size_mb": 0.0,
        "filter_max_size_mb": 0.0,
        "filter_exclude_hidden": True,
        "filter_exclude_keywords": "sample,trailer",
    },
    "exclude_junk": {
        "name": "排除杂项（PT 推荐）",
        "desc": "自动跳过 .nfo / 海报图片 / .torrent / 小广告文件",
        "filter_mode": "exclude",
        "filter_extensions": ".nfo,.jpg,.jpeg,.png,.gif,.webp,.bmp,.torrent,.txt,.url,.html,.ds_store,.db",
        "filter_min_size_mb": 1.0,
        "filter_max_size_mb": 0.0,
        "filter_exclude_hidden": True,
        "filter_exclude_keywords": "sample,trailer",
    },
    "all_files": {
        "name": "全部文件（不过滤）",
        "desc": "保留目录下所有可见文件",
        "filter_mode": "none",
        "filter_extensions": "",
        "filter_min_size_mb": 0.0,
        "filter_max_size_mb": 0.0,
        "filter_exclude_hidden": True,
        "filter_exclude_keywords": "",
    },
}

config = AppConfig()
