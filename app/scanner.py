"""Local media directory browser, file filter engine, and demo fixture seeder."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def resolve_safe_path(media_root: Path, rel_path: str = "") -> Path:
    """Resolve a user-supplied relative path strictly within media_root."""
    root = media_root.resolve()
    cleaned = (rel_path or "").replace("\\", "/").lstrip("/")
    target = (root / cleaned).resolve()
    if target != root and not target.is_relative_to(root):
        raise ValueError("非法路径：禁止访问挂载根目录以外的文件")
    return target


def to_rel_path(media_root: Path, full_path: Path) -> str:
    root = media_root.resolve()
    resolved = full_path.resolve()
    if resolved == root:
        return ""
    return resolved.relative_to(root).as_posix()


def list_local_entries(
    media_root: Path,
    rel_path: str = "",
    search: str = "",
    sort_by: str = "mtime_desc",
) -> dict[str, Any]:
    """List directories and files under media_root/rel_path."""
    root = media_root.resolve()
    target = resolve_safe_path(root, rel_path)
    if not target.exists() or not target.is_dir():
        raise FileNotFoundError(f"目录不存在: {rel_path or '/'}")

    q = search.strip().lower()
    entries: list[dict[str, Any]] = []

    with os.scandir(target) as it:
        for entry in it:
            if q and q not in entry.name.lower():
                continue
            try:
                st = entry.stat(follow_symlinks=False)
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue

            item_count = None
            if is_dir:
                try:
                    item_count = sum(1 for _ in os.scandir(entry.path))
                except OSError:
                    item_count = 0

            entries.append(
                {
                    "name": entry.name,
                    "rel_path": to_rel_path(root, Path(entry.path)),
                    "is_dir": is_dir,
                    "size_bytes": 0 if is_dir else int(st.st_size),
                    "mtime": float(st.st_mtime),
                    "item_count": item_count,
                }
            )

    # Sort directories first, then by chosen criterion
    if sort_by == "name_asc":
        entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    elif sort_by == "size_desc":
        entries.sort(key=lambda e: (not e["is_dir"], -e["size_bytes"], e["name"].lower()))
    else:  # mtime_desc (latest downloads at top!)
        entries.sort(key=lambda e: (not e["is_dir"], -e["mtime"], e["name"].lower()))

    rel_cur = to_rel_path(root, target)
    breadcrumbs: list[dict[str, str]] = [{"name": "本地媒体根", "rel_path": ""}]
    if rel_cur:
        acc: list[str] = []
        for part in rel_cur.split("/"):
            acc.append(part)
            breadcrumbs.append({"name": part, "rel_path": "/".join(acc)})

    return {
        "rel_path": rel_cur,
        "abs_root": str(root),
        "breadcrumbs": breadcrumbs,
        "entries": entries,
    }


def _parse_csv_tokens(raw: str) -> set[str]:
    tokens: set[str] = set()
    for piece in (raw or "").replace("，", ",").replace(";", ",").split(","):
        t = piece.strip().lower()
        if t:
            tokens.add(t)
    return tokens


def evaluate_file_filter(
    file_name: str,
    size_bytes: int,
    filter_config: dict[str, Any],
) -> tuple[bool, str]:
    """Return (included, skip_reason) for a single file."""
    exclude_hidden = bool(filter_config.get("filter_exclude_hidden", True))
    if exclude_hidden and file_name.startswith("."):
        return False, "隐藏文件"

    ext = Path(file_name).suffix.lower()
    lower_name = file_name.lower()

    # Keyword exclusions
    keywords = _parse_csv_tokens(str(filter_config.get("filter_exclude_keywords", "")))
    for kw in keywords:
        if kw and kw in lower_name:
            return False, f"匹配排除关键字 ({kw})"

    # Extension include / exclude
    mode = str(filter_config.get("filter_mode", "exclude")).lower()
    raw_exts = _parse_csv_tokens(str(filter_config.get("filter_extensions", "")))
    norm_exts = {e if e.startswith(".") else f".{e}" for e in raw_exts}

    if mode == "include" and norm_exts:
        if ext not in norm_exts:
            return False, f"后缀不在白名单 ({ext or '无后缀'})"
    elif mode == "exclude" and norm_exts:
        if ext in norm_exts:
            return False, f"后缀已排除 ({ext})"

    # Size bounds
    min_mb = float(filter_config.get("filter_min_size_mb", 0) or 0)
    max_mb = float(filter_config.get("filter_max_size_mb", 0) or 0)
    if min_mb > 0 and size_bytes < int(min_mb * 1024 * 1024):
        return False, f"小于最小体积 ({min_mb:g} MB)"
    if max_mb > 0 and size_bytes > int(max_mb * 1024 * 1024):
        return False, f"超过最大体积 ({max_mb:g} MB)"

    return True, ""


def scan_and_filter(
    media_root: Path,
    source_rel_paths: list[str],
    filter_config: dict[str, Any],
) -> dict[str, Any]:
    """Scan selected local files/folders and apply filter rules, preserving folder structure."""
    root = media_root.resolve()
    included: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    for rel in source_rel_paths:
        target = resolve_safe_path(root, rel)
        if not target.exists():
            raise FileNotFoundError(f"路径不存在: {rel}")

        if target.is_file():
            full_str = str(target)
            if full_str in seen_paths:
                continue
            seen_paths.add(full_str)
            sz = target.stat().st_size
            ok, reason = evaluate_file_filter(target.name, sz, filter_config)
            item = {
                "local_path": full_str,
                "rel_path": to_rel_path(root, target),
                "rel_dir": "",
                "file_name": target.name,
                "size_bytes": sz,
                "skip_reason": reason,
            }
            (included if ok else skipped).append(item)
        else:
            # Keep top folder name under target_cid just like fake115uploader -recursive
            base_parent = target.parent
            for dirpath, dirnames, filenames in os.walk(target):
                dirnames.sort()
                if filter_config.get("filter_exclude_hidden", True):
                    dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                filenames.sort()
                cur_dir = Path(dirpath)
                rel_dir = cur_dir.relative_to(base_parent).as_posix()
                for fname in filenames:
                    fpath = cur_dir / fname
                    full_str = str(fpath)
                    if full_str in seen_paths:
                        continue
                    seen_paths.add(full_str)
                    try:
                        sz = fpath.stat().st_size
                    except OSError:
                        continue
                    ok, reason = evaluate_file_filter(fname, sz, filter_config)
                    item = {
                        "local_path": full_str,
                        "rel_path": to_rel_path(root, fpath),
                        "rel_dir": rel_dir,
                        "file_name": fname,
                        "size_bytes": sz,
                        "skip_reason": reason,
                    }
                    (included if ok else skipped).append(item)

    included_bytes = sum(f["size_bytes"] for f in included)
    skipped_bytes = sum(f["size_bytes"] for f in skipped)
    return {
        "included": included,
        "skipped": skipped,
        "summary": {
            "total_scanned": len(included) + len(skipped),
            "included_count": len(included),
            "skipped_count": len(skipped),
            "included_bytes": included_bytes,
            "skipped_bytes": skipped_bytes,
        },
    }


def seed_demo_media(media_root: Path) -> None:
    """Create realistic lightweight sample PT folders for Demo preview if empty."""
    if any(media_root.iterdir()):
        return

    fixtures: list[tuple[str, int]] = [
        # TV Series 1 (mix of episodes + junk + subtitles + sample)
        (
            "影视/理想照耀中国.Faith.Makes.Great.S01.2021.2160p.WEB-DL.H265-HHWEB/Faith.Makes.Great.S01E01.2160p.mp4",
            12 * 1024 * 1024,
        ),
        (
            "影视/理想照耀中国.Faith.Makes.Great.S01.2021.2160p.WEB-DL.H265-HHWEB/Faith.Makes.Great.S01E02.2160p.mp4",
            12 * 1024 * 1024,
        ),
        (
            "影视/理想照耀中国.Faith.Makes.Great.S01.2021.2160p.WEB-DL.H265-HHWEB/Faith.Makes.Great.S01E03.2160p.mp4",
            11 * 1024 * 1024,
        ),
        (
            "影视/理想照耀中国.Faith.Makes.Great.S01.2021.2160p.WEB-DL.H265-HHWEB/Faith.Makes.Great.S01E04.2160p.mp4",
            11 * 1024 * 1024,
        ),
        (
            "影视/理想照耀中国.Faith.Makes.Great.S01.2021.2160p.WEB-DL.H265-HHWEB/Faith.Makes.Great.S01E05.2160p.mp4",
            12 * 1024 * 1024,
        ),
        (
            "影视/理想照耀中国.Faith.Makes.Great.S01.2021.2160p.WEB-DL.H265-HHWEB/Faith.Makes.Great.S01E01.chs.srt",
            64 * 1024,
        ),
        (
            "影视/理想照耀中国.Faith.Makes.Great.S01.2021.2160p.WEB-DL.H265-HHWEB/poster.jpg",
            180 * 1024,
        ),
        (
            "影视/理想照耀中国.Faith.Makes.Great.S01.2021.2160p.WEB-DL.H265-HHWEB/tvshow.nfo",
            4 * 1024,
        ),
        (
            "影视/理想照耀中国.Faith.Makes.Great.S01.2021.2160p.WEB-DL.H265-HHWEB/Sample_Preview.mp4",
            2 * 1024 * 1024,
        ),
        # TV Series 2 with nested Season subfolder
        (
            "影视/七月与安生.Another.Me.2019.1080p.WEB-DL.H264-OurTV/Season 01/Another.Me.E01.1080p.mp4",
            11 * 1024 * 1024,
        ),
        (
            "影视/七月与安生.Another.Me.2019.1080p.WEB-DL.H264-OurTV/Season 01/Another.Me.E02.1080p.mp4",
            11 * 1024 * 1024,
        ),
        (
            "影视/七月与安生.Another.Me.2019.1080p.WEB-DL.H264-OurTV/Season 01/Another.Me.E03.1080p.mp4",
            11 * 1024 * 1024,
        ),
        (
            "影视/七月与安生.Another.Me.2019.1080p.WEB-DL.H264-OurTV/Season 01/Another.Me.E04.1080p.mp4",
            11 * 1024 * 1024,
        ),
        (
            "影视/七月与安生.Another.Me.2019.1080p.WEB-DL.H264-OurTV/fanart.jpg",
            210 * 1024,
        ),
        (
            "影视/七月与安生.Another.Me.2019.1080p.WEB-DL.H264-OurTV/source.torrent",
            36 * 1024,
        ),
        # 4K Movie
        (
            "影视/力量密码.The.Source.of.Power.2023.2160p.HQ.WEB-DL.H265-CHDWEB/The.Source.of.Power.2023.2160p.mkv",
            14 * 1024 * 1024,
        ),
        (
            "影视/力量密码.The.Source.of.Power.2023.2160p.HQ.WEB-DL.H265-CHDWEB/The.Source.of.Power.2023.nfo",
            6 * 1024,
        ),
        (
            "影视/力量密码.The.Source.of.Power.2023.2160p.HQ.WEB-DL.H265-CHDWEB/Trailer.mp4",
            3 * 1024 * 1024,
        ),
        (
            "影视/力量密码.The.Source.of.Power.2023.2160p.HQ.WEB-DL.H265-CHDWEB/README.txt",
            2 * 1024,
        ),
    ]

    for rel, size_bytes in fixtures:
        fpath = media_root / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        with open(fpath, "wb") as f:
            if size_bytes > 0:
                f.seek(size_bytes - 1)
                f.write(b"\0")
