"""115 Cloud Web API client: QR login, Cookie keepalive monitor, folder browser & mkdir."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable

import httpx
import segno

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

QR_LOGIN_APPS: list[dict[str, str]] = [
    {"id": "alipaymini", "name": "支付宝小程序 (R2)", "desc": "独立会话通道，极少与网页/App 互踢（推荐）"},
    {"id": "wechatmini", "name": "微信小程序 (R1)", "desc": "独立会话通道，适合长期挂机保活"},
    {"id": "tv", "name": "TV 电视端 (I1)", "desc": "大屏端独立登录态，极少互踢"},
    {"id": "web", "name": "Web 网页端 (A1)", "desc": "通用网页端，与浏览器登录态互通（会与网页互踢）"},
    {"id": "android", "name": "Android 端 (F1)", "desc": "安卓移动端登录态（可能踢掉安卓 App）"},
    {"id": "ios", "name": "iOS 端 (D1)", "desc": "苹果移动端登录态（可能踢掉 iOS App）"},
    {"id": "harmony", "name": "鸿蒙端 (S1)", "desc": "鸿蒙端独立登录态"},
]

SSOENT_LABELS: dict[str, str] = {
    "A1": "Web网页端",
    "D1": "iOS端",
    "D2": "iOS端",
    "D3": "115 iOS端",
    "F1": "Android端",
    "F2": "Android端",
    "F3": "115 Android端",
    "H1": "iPad端",
    "I1": "TV电视端",
    "I2": "Apple TV端",
    "M1": "115管理安卓",
    "N1": "115管理iOS",
    "P1": "Windows端",
    "P2": "macOS端",
    "P3": "Linux端",
    "R1": "微信小程序",
    "R2": "支付宝小程序",
    "S1": "鸿蒙端",
}

RE_UID_SSOENT = re.compile(r"(?:^|;\s*)UID=\d+_([A-Za-z0-9]+)_\d+")


def parse_cookie_channel(cookies: str) -> tuple[str, str]:
    """Extract (ssoent_code, human_label) from 115 UID cookie."""
    m = RE_UID_SSOENT.search(cookies or "")
    if not m:
        return "", ""
    code = m.group(1).upper()
    return code, SSOENT_LABELS.get(code, f"通道 {code}")


@dataclass
class QRSession:
    uid: str
    time_val: int
    sign: str
    qrcode_url: str
    qrcode_svg: str
    app: str
    status: str = "waiting"  # waiting | scanned | confirmed | success | expired | canceled | error
    message: str = "请使用 115 App 扫描二维码"
    created_at: float = field(default_factory=time.time)
    cookies: str = ""
    user_name: str = ""
    poll_task: asyncio.Task[Any] | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "app": self.app,
            "qrcode_url": self.qrcode_url,
            "qrcode_svg": self.qrcode_svg,
            "status": self.status,
            "message": self.message,
            "user_name": self.user_name,
            "created_at": self.created_at,
        }


class Demo115Store:
    """In-memory simulated 115 cloud directory tree for Demo preview mode."""

    def __init__(self) -> None:
        self.next_cid = 3600000000000000001
        self.folders: dict[str, dict[str, Any]] = {
            "0": {"cid": "0", "pid": None, "name": "根目录", "updated_at": int(time.time())},
            "3523837880411621123": {
                "cid": "3523837880411621123",
                "pid": "0",
                "name": "影视",
                "updated_at": int(time.time()) - 3600,
            },
            "3523837880411621124": {
                "cid": "3523837880411621124",
                "pid": "0",
                "name": "动漫番剧",
                "updated_at": int(time.time()) - 7200,
            },
            "3523837880411621125": {
                "cid": "3523837880411621125",
                "pid": "0",
                "name": "纪录片与演唱会",
                "updated_at": int(time.time()) - 86400,
            },
            "3523837880411621126": {
                "cid": "3523837880411621126",
                "pid": "3523837880411621123",
                "name": "华语剧集",
                "updated_at": int(time.time()) - 1800,
            },
            "3523837880411621127": {
                "cid": "3523837880411621127",
                "pid": "3523837880411621123",
                "name": "4K 蓝光电影",
                "updated_at": int(time.time()) - 5400,
            },
        }

    def get_breadcrumbs(self, cid: str) -> list[dict[str, str]]:
        trail: list[dict[str, str]] = []
        cur = str(cid)
        seen: set[str] = set()
        while cur in self.folders and cur not in seen:
            seen.add(cur)
            node = self.folders[cur]
            trail.append({"cid": node["cid"], "name": node["name"]})
            pid = node["pid"]
            if pid is None:
                break
            cur = str(pid)
        trail.reverse()
        return trail or [{"cid": "0", "name": "根目录"}]

    def list_folders(self, cid: str, search: str = "") -> dict[str, Any]:
        cid = str(cid)
        if cid not in self.folders:
            cid = "0"
        children = [
            {
                "cid": f["cid"],
                "name": f["name"],
                "updated_at": f["updated_at"],
                "is_dir": True,
            }
            for f in self.folders.values()
            if f["pid"] == cid
        ]
        if search:
            q = search.lower()
            children = [c for c in children if q in c["name"].lower()]
        children.sort(key=lambda x: x["updated_at"], reverse=True)
        return {
            "cid": cid,
            "breadcrumbs": self.get_breadcrumbs(cid),
            "folders": children,
            "is_demo": True,
        }

    def create_folder(self, pid: str, name: str) -> dict[str, Any]:
        pid = str(pid)
        name = name.strip()
        for f in self.folders.values():
            if f["pid"] == pid and f["name"] == name:
                return {"cid": f["cid"], "name": f["name"], "existed": True}
        new_cid = str(self.next_cid)
        self.next_cid += 1
        self.folders[new_cid] = {
            "cid": new_cid,
            "pid": pid,
            "name": name,
            "updated_at": int(time.time()),
        }
        return {"cid": new_cid, "name": name, "existed": False}


class Client115:
    """Async 115 Web API client for auth, keepalive, directory browsing, and mkdir."""

    def __init__(self, demo_mode: bool = False) -> None:
        self.demo_mode = demo_mode
        self.demo_store = Demo115Store()
        self._qr_sessions: dict[str, QRSession] = {}
        self.last_auth_status: dict[str, Any] = {
            "valid": False,
            "user_id": "",
            "user_name": "",
            "is_vip": False,
            "total_bytes": 0,
            "used_bytes": 0,
            "checked_at": 0.0,
            "message": "尚未检测",
            "is_demo": False,
        }

    def _headers(self, cookies: str = "") -> dict[str, str]:
        headers = {
            "User-Agent": USER_AGENT,
            "Referer": "https://115.com/",
        }
        if cookies:
            headers["Cookie"] = cookies.strip()
        return headers

    def _use_demo_cloud(self, cookies: str) -> bool:
        return self.demo_mode and not cookies.strip()

    # ---------------- Cookie Keepalive Check ----------------

    async def check_cookie(self, cookies: str, http_proxy: str = "") -> dict[str, Any]:
        now = time.time()
        if self._use_demo_cloud(cookies):
            status = {
                "valid": True,
                "user_id": "8891682",
                "user_name": "demo_user (演示模式)",
                "is_vip": True,
                "total_bytes": 115 * (1024**4),
                "used_bytes": int(42.6 * (1024**4)),
                "checked_at": now,
                "message": "演示模拟账号在线（可随时点击扫码登录或粘贴真实 Cookie 切换真机）",
                "is_demo": True,
            }
            self.last_auth_status = status
            return status

        if not cookies.strip():
            status = {
                "valid": False,
                "user_id": "",
                "user_name": "",
                "is_vip": False,
                "total_bytes": 0,
                "used_bytes": 0,
                "checked_at": now,
                "message": "未配置 115 Cookie，请点击扫码登录或手动粘贴",
                "is_demo": False,
            }
            self.last_auth_status = status
            return status

        proxy = http_proxy.strip() or None
        try:
            async with httpx.AsyncClient(
                timeout=12.0, headers=self._headers(cookies), proxy=proxy
            ) as client:
                nav_resp = await client.get("https://my.115.com/?ct=ajax&ac=nav")
                nav_data = nav_resp.json()
                if not nav_data.get("state"):
                    status = {
                        "valid": False,
                        "user_id": "",
                        "user_name": "",
                        "is_vip": False,
                        "total_bytes": 0,
                        "used_bytes": 0,
                        "checked_at": now,
                        "message": "Cookie 已失效或被挤下线，请重新扫码登录",
                        "is_demo": False,
                    }
                    self.last_auth_status = status
                    return status

                info = nav_data.get("data", {})
                user_id = str(info.get("user_id", ""))
                user_name = str(info.get("user_name", "") or "115 用户")
                is_vip = bool(info.get("vip"))

                total_bytes = 0
                used_bytes = 0
                try:
                    space_resp = await client.get(
                        "https://webapi.115.com/files/index_info"
                    )
                    space_json = space_resp.json()
                    space_info = (
                        space_json.get("data", {}).get("space_info", {})
                        if isinstance(space_json.get("data"), dict)
                        else {}
                    )
                    total_bytes = int(space_info.get("all_total", {}).get("size", 0) or 0)
                    used_bytes = int(space_info.get("all_use", {}).get("size", 0) or 0)
                except Exception:
                    pass

                ssoent, channel_name = parse_cookie_channel(cookies)
                status = {
                    "valid": True,
                    "user_id": user_id,
                    "user_name": user_name,
                    "is_vip": is_vip,
                    "total_bytes": total_bytes,
                    "used_bytes": used_bytes,
                    "ssoent": ssoent,
                    "channel_name": channel_name,
                    "checked_at": now,
                    "message": "Cookie 有效",
                    "is_demo": False,
                }
                self.last_auth_status = status
                return status
        except Exception as exc:
            status = {
                "valid": False,
                "user_id": "",
                "user_name": "",
                "is_vip": False,
                "total_bytes": 0,
                "used_bytes": 0,
                "checked_at": now,
                "message": f"检测请求失败: {exc}",
                "is_demo": False,
            }
            self.last_auth_status = status
            return status

    # ---------------- QR Code Login ----------------

    async def start_qr_login(
        self,
        app: str,
        on_success: Callable[[str], Awaitable[None]],
        http_proxy: str = "",
    ) -> QRSession:
        # Clean stale sessions older than 10 minutes
        cutoff = time.time() - 600
        for old_uid in [k for k, v in self._qr_sessions.items() if v.created_at < cutoff]:
            sess = self._qr_sessions.pop(old_uid, None)
            if sess and sess.poll_task and not sess.poll_task.done():
                sess.poll_task.cancel()

        valid_apps = {item["id"] for item in QR_LOGIN_APPS}
        if app not in valid_apps:
            app = "web"

        proxy = http_proxy.strip() or None
        token_url = f"https://qrcodeapi.115.com/api/1.0/{app}/1.0/token/"
        async with httpx.AsyncClient(
            timeout=15.0, headers={"User-Agent": USER_AGENT}, proxy=proxy
        ) as client:
            resp = await client.get(token_url)
            payload = resp.json()

        if not payload.get("state") or "data" not in payload:
            raise RuntimeError(f"获取 115 登录二维码失败: {payload}")

        data = payload["data"]
        uid = str(data["uid"])
        time_val = int(data["time"])
        sign = str(data["sign"])
        qrcode_url = str(data.get("qrcode") or f"https://115.com/scan/dg-{uid}")

        qr = segno.make(qrcode_url, error="m")
        svg_uri = qr.svg_data_uri(scale=6, border=2, dark="#0f172a", light="#ffffff")

        app_name = next((a["name"] for a in QR_LOGIN_APPS if a["id"] == app), app)
        session = QRSession(
            uid=uid,
            time_val=time_val,
            sign=sign,
            qrcode_url=qrcode_url,
            qrcode_svg=svg_uri,
            app=app,
            message=f"请用 115 App 扫码确认（目标通道：{app_name}；部分小程序通道手机弹窗仍显示网页端属 115 正常机制，确认后会自动签发独立通道 Cookie）",
        )
        self._qr_sessions[uid] = session
        session.poll_task = asyncio.create_task(
            self._poll_qr_loop(session, on_success, proxy)
        )
        return session

    def get_qr_session(self, uid: str) -> QRSession | None:
        return self._qr_sessions.get(uid)

    async def _poll_qr_loop(
        self,
        session: QRSession,
        on_success: Callable[[str], Awaitable[None]],
        proxy: str | None,
    ) -> None:
        deadline = time.time() + 240  # QR expires after ~3-4 minutes
        try:
            async with httpx.AsyncClient(
                timeout=35.0, headers={"User-Agent": USER_AGENT}, proxy=proxy
            ) as client:
                while time.time() < deadline:
                    try:
                        r = await client.get(
                            "https://qrcodeapi.115.com/get/status/",
                            params={
                                "uid": session.uid,
                                "time": session.time_val,
                                "sign": session.sign,
                                "_": int(time.time() * 1000),
                            },
                        )
                        body = r.json()
                    except httpx.ReadTimeout:
                        # 115 status API long-polls and may time out without state change
                        continue
                    except Exception as exc:
                        session.status = "error"
                        session.message = f"轮询状态异常: {exc}"
                        return

                    if not body.get("state"):
                        session.status = "expired"
                        session.message = "二维码已过期，请刷新重新扫码"
                        return

                    data = body.get("data") or {}
                    code = data.get("status")
                    if code == 0:
                        session.status = "waiting"
                        session.message = "请使用 115 App 扫描二维码"
                    elif code == 1:
                        session.status = "scanned"
                        session.message = "已扫码，请在手机 115 App 中点击「确认登录」"
                    elif code == 2:
                        session.status = "confirmed"
                        session.message = "已确认登录，正在换取 Cookie..."
                        await self._exchange_qr_cookie(client, session, on_success)
                        return
                    elif code == -1:
                        session.status = "expired"
                        session.message = "二维码已过期，请重新生成"
                        return
                    elif code == -2:
                        session.status = "canceled"
                        session.message = "已在手机端取消登录"
                        return
                    else:
                        await asyncio.sleep(1.5)

            session.status = "expired"
            session.message = "二维码已超时过期，请刷新"
        except asyncio.CancelledError:
            return

    async def _exchange_qr_cookie(
        self,
        client: httpx.AsyncClient,
        session: QRSession,
        on_success: Callable[[str], Awaitable[None]],
    ) -> None:
        ua = USER_AGENT
        if session.app == "ios":
            ua = "UPhone/1.0.0"

        url = f"https://passportapi.115.com/app/1.0/{session.app}/1.0/login/qrcode/"
        resp = await client.post(
            url,
            data={"account": session.uid, "app": session.app},
            headers={
                "User-Agent": ua,
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            },
        )
        body = resp.json()
        if not body.get("state"):
            session.status = "error"
            session.message = f"换取 Cookie 失败: {body.get('message') or body}"
            return

        data = body.get("data") or {}
        cookie_map = data.get("cookie") or {}
        if isinstance(cookie_map, dict) and cookie_map:
            cookie_str = "; ".join(f"{k}={v}" for k, v in cookie_map.items() if v)
        else:
            cookie_str = "; ".join(f"{k}={v}" for k, v in resp.cookies.items())

        if not cookie_str:
            session.status = "error"
            session.message = "登录接口未返回有效 Cookie"
            return

        session.cookies = cookie_str
        session.user_name = str(data.get("user_name") or "")
        ssoent, channel_name = parse_cookie_channel(cookie_str)
        ch_desc = f" · {channel_name}({ssoent})" if ssoent else ""
        await on_success(cookie_str)
        session.status = "success"
        session.message = f"扫码登录成功！已自动保存 Cookie（{session.user_name or '已上线'}{ch_desc}）"

    # ---------------- Cloud Folder Tree & Mkdir ----------------

    async def list_folders(
        self, cookies: str, cid: str = "0", search: str = "", http_proxy: str = ""
    ) -> dict[str, Any]:
        cid = str(cid or "0")
        if self._use_demo_cloud(cookies):
            return self.demo_store.list_folders(cid, search=search)

        if not cookies.strip():
            raise RuntimeError("请先扫码登录或配置 115 Cookie")

        proxy = http_proxy.strip() or None
        url = "https://webapi.115.com/files"
        params = {
            "aid": "1",
            "cid": cid,
            "o": "user_ptime",
            "asc": "0",
            "offset": "0",
            "show_dir": "1",
            "limit": "300",
            "natsort": "1",
            "format": "json",
        }
        async with httpx.AsyncClient(
            timeout=15.0, headers=self._headers(cookies), proxy=proxy
        ) as client:
            resp = await client.get(url, params=params)
            data = resp.json()

        if not data.get("state"):
            err_msg = data.get("error") or data.get("message") or "获取 115 目录失败（请检查 Cookie 是否过期）"
            raise RuntimeError(str(err_msg))

        breadcrumbs: list[dict[str, str]] = []
        for p in data.get("path") or []:
            p_cid = str(p.get("cid", "0"))
            p_name = "根目录" if p_cid == "0" else str(p.get("name", p_cid))
            breadcrumbs.append({"cid": p_cid, "name": p_name})
        if not breadcrumbs:
            breadcrumbs = [{"cid": "0", "name": "根目录"}]

        folders: list[dict[str, Any]] = []
        q = search.strip().lower()
        for item in data.get("data") or []:
            # Folder items have no 'fid' (or have 'cid' != current cid and no 'sha')
            if item.get("fid"):
                continue
            item_cid = str(item.get("cid", ""))
            name = str(item.get("n", ""))
            if not item_cid or not name:
                continue
            if q and q not in name.lower():
                continue
            folders.append(
                {
                    "cid": item_cid,
                    "name": name,
                    "updated_at": int(item.get("te") or item.get("tp") or 0),
                    "is_dir": True,
                }
            )

        return {
            "cid": cid,
            "breadcrumbs": breadcrumbs,
            "folders": folders,
            "is_demo": False,
        }

    async def create_folder(
        self, cookies: str, pid: str, name: str, http_proxy: str = ""
    ) -> dict[str, Any]:
        pid = str(pid or "0")
        name = name.strip()
        if not name:
            raise ValueError("文件夹名称不能为空")

        if self._use_demo_cloud(cookies):
            return self.demo_store.create_folder(pid, name)

        if not cookies.strip():
            raise RuntimeError("请先扫码登录或配置 115 Cookie")

        proxy = http_proxy.strip() or None
        headers = self._headers(cookies)
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        async with httpx.AsyncClient(
            timeout=15.0, headers=headers, proxy=proxy
        ) as client:
            resp = await client.post(
                "https://webapi.115.com/files/add",
                data={"pid": pid, "cname": name},
            )
            data = resp.json()

        if data.get("state"):
            return {
                "cid": str(data.get("cid") or data.get("file_id")),
                "name": str(data.get("cname") or name),
                "existed": False,
            }

        # Error code 20004 = folder already exists under pid
        if int(data.get("errno") or 0) == 20004 or "已存在" in str(data.get("error", "")):
            listing = await self.list_folders(cookies, cid=pid, http_proxy=http_proxy)
            for folder in listing["folders"]:
                if folder["name"] == name:
                    return {"cid": folder["cid"], "name": name, "existed": True}

        raise RuntimeError(str(data.get("error") or data.get("message") or "创建目录失败"))

    async def ensure_subpath(
        self,
        cookies: str,
        root_cid: str,
        rel_dir: str,
        cache: dict[tuple[str, str], str],
        http_proxy: str = "",
    ) -> str:
        """Ensure nested subdirectories exist under root_cid and return leaf cid."""
        cur_cid = str(root_cid or "0")
        cleaned = rel_dir.replace("\\", "/").strip("/")
        if not cleaned or cleaned == ".":
            return cur_cid

        for part in [p for p in cleaned.split("/") if p and p != "."]:
            key = (cur_cid, part)
            if key in cache:
                cur_cid = cache[key]
                continue
            res = await self.create_folder(cookies, cur_cid, part, http_proxy=http_proxy)
            cur_cid = str(res["cid"])
            cache[key] = cur_cid
        return cur_cid
