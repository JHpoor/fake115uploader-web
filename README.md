# ⚡ 115秒传面板 (`fake115uploader-web`)

基于经典开源工具 [`orzogc/fake115uploader`](https://github.com/orzogc/fake115uploader) 构建的**可视化 Docker 秒传管理面板**。

保留原汁原味的 `fake115uploader` 底层秒传与上传引擎（不重写底层协议），补齐 NAS / PT 玩家最核心的四项工程化能力：

## ✨ 核心特性

1. **☁️ 115 网盘目录可视化浏览**
   - 直接调用 115 Web API 浏览目录树与面包屑导航，告别手动抓包查 `cid`；
   - 支持**新建网盘目录**、**收藏常用目录 / 设为默认目标目录**，也兼容手动输入 `cid` 跳转。
2. **📱 扫码登录与 Cookie 保活监控**
   - 内置 115 App 实时扫码登录（支持 `web` / `alipaymini` / `wechatmini` / `android` / `ios` / `tv` 多通道，降低互踢风险），同时支持手动粘贴 Cookie；
   - 后台定时检测 Cookie 有效性并展示网盘空间，任务启动前自动预检，防止过期空跑。
3. **🎯 精准文件过滤 + 预检报告**
   - 内置一键预设（排除杂项 PT 推荐 / 仅影视视频 / 视频+字幕 / 全部文件）；
   - 支持白名单/黑名单后缀、最小/最大体积、忽略隐藏文件、排除关键字（如 `sample,trailer`）；
   - 扫描阶段自动剔除 `.nfo` / `.jpg` / `.torrent` 等杂项，同时完整保留嵌套子目录结构，并支持**提交前预检过滤明细**。
4. **📋 持久化任务队列与失败单项重试**
   - SQLite 持久化任务队列与文件级明细，容器重启不丢记录，异常中断自动标记可恢复；
   - **串行单任务队列**保护机械硬盘 IO；SSE 实时推送进度条与底层 `fake115uploader` 终端日志；
   - 支持**一键仅重试失败文件**，并可对纯秒传 (`-f`) 未命中的个别文件**切换 `-m` 断点续传单独补传**。
5. **🔒 PT 保种零风险设计**
   - 面板永久屏蔽 `-e`（上传后删源文件）危险参数；
   - 默认推荐 Docker `:ro` 只读挂载本地媒体目录，并在界面顶部实时检测并提示只读状态。

---

## 🐳 Docker Compose 快速部署

### 方式一：直接拉取预构建镜像（推荐，支持 `amd64` / `arm64`）

```yaml
services:
  fake115uploader-web:
    image: ghcr.io/jhpoor/fake115uploader-web:latest
    container_name: fake115uploader-web
    restart: unless-stopped
    ports:
      - "8115:8115"
    environment:
      - TZ=Asia/Shanghai
      - DATA_DIR=/data
      - MEDIA_ROOT=/media
    volumes:
      - ./data:/data
      # 强烈建议对 PT 保种目录使用 :ro 只读挂载！
      - /你的NAS媒体路径:/media:ro
```

启动服务：

```bash
docker compose up -d
```

### 方式二：源码自行构建

```bash
git clone https://github.com/JHpoor/fake115uploader-web.git
cd fake115uploader-web
docker compose up -d --build
```

浏览器访问 `http://<NAS_IP>:8115` 即可使用。

---

## 🧪 本地快速体验（Demo 模式）

无需准备 115 账号或编译 Go 二进制，直接用 Python 启动 Demo 预览全部界面与交互流程：

```bash
pip install -r requirements.txt
DEMO_MODE=true uvicorn app.main:app --host 127.0.0.1 --port 8115
```

浏览器打开 `http://127.0.0.1:8115` 即可体验：
- 左侧预置了含视频、字幕、`.nfo`、`.jpg`、`.torrent`、`Sample` 的模拟 PT 影视目录；
- 可实时体验文件过滤预检、115 模拟目录树（或点击右上角真实扫码登录直连你的 115）、任务队列、实时日志流以及失败项一键重试 / `-m` 补传。

---

## ⚙️ 环境变量说明

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `PORT` | `8115` | Web 服务监听端口 |
| `DATA_DIR` | `/data` | SQLite 数据库、`fake115uploader.json`、断点存档存放目录 |
| `MEDIA_ROOT` | `/media` | 本地文件浏览根目录（建议只读挂载） |
| `FAKE115_BIN` | `/usr/local/bin/fake115uploader` | `fake115uploader` 可执行文件路径 |
| `DEMO_MODE` | `false` | 设为 `true` 开启本地模拟演练环境 |

---

## 🙏 致谢

- 底层秒传与上传引擎：[orzogc/fake115uploader](https://github.com/orzogc/fake115uploader)

## 📄 License

MIT License
