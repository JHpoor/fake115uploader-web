/* 115秒传面板 — Frontend SPA Logic (Zero-Build Vanilla ES6) */

const state = {
  system: null,
  settings: null,
  auth: null,
  localPath: "",
  localEntries: [],
  selectedPaths: new Map(), // rel_path -> { name, is_dir }
  cloudCid: "0",
  cloudBreadcrumbs: [{ cid: "0", name: "根目录" }],
  cloudFolders: [],
  bookmarks: [],
  tasks: [],
  stats: null,
  activePreset: "exclude_junk",
  previewData: null,
  activePreviewTab: "included",
  openTaskId: null,
  openTaskData: null,
  openTaskFileFilter: "all",
  qrUid: null,
  qrPollTimer: null,
  sse: null,
};

/* ---------------- Helpers ---------------- */

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  const idx = Math.min(Math.floor(Math.log(n) / Math.log(1024)), units.length - 1);
  const val = n / Math.pow(1024, idx);
  return `${val >= 100 ? val.toFixed(0) : val >= 10 ? val.toFixed(1) : val.toFixed(2)} ${units[idx]}`;
}

function formatTime(ts) {
  if (!ts) return "-";
  const d = new Date(Number(ts) * 1000);
  const pad = (v) => String(v).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function toast(msg, type = "info") {
  const root = $("#toast-root");
  const el = document.createElement("div");
  el.className = `toast is-${type}`;
  el.textContent = msg;
  root.appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

async function api(url, options = {}) {
  const opts = {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const res = await fetch(url, opts);
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    throw new Error(data?.detail || data?.message || `请求失败 (${res.status})`);
  }
  return data;
}

function fileIcon(name, isDir) {
  if (isDir) return "📁";
  const ext = (name.split(".").pop() || "").toLowerCase();
  if (["mp4", "mkv", "ts", "m2ts", "avi", "mov", "wmv", "iso", "webm"].includes(ext)) return "🎬";
  if (["srt", "ass", "ssa", "sup", "vtt", "sub"].includes(ext)) return "💬";
  if (["jpg", "jpeg", "png", "webp", "gif"].includes(ext)) return "🖼️";
  if (["nfo", "txt", "md"].includes(ext)) return "📝";
  if (["torrent"].includes(ext)) return "🧲";
  return "📄";
}

/* ---------------- Theme & Navigation ---------------- */

function initTheme() {
  const saved = localStorage.getItem("fp_theme");
  const preferLight = window.matchMedia("(prefers-color-scheme: light)").matches;
  const theme = saved || (preferLight ? "light" : "dark");
  applyTheme(theme);

  $("#theme-toggle-btn").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    applyTheme(cur === "dark" ? "light" : "dark");
  });
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("fp_theme", theme);
  $("#theme-toggle-btn").textContent = theme === "dark" ? "☀" : "☾";
}

function switchView(tabName) {
  $$(".nav-tab").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  $$(".view-pane").forEach((pane) => {
    pane.classList.toggle("is-active", pane.id === `view-${tabName}`);
  });
  if (tabName === "tasks") loadTasks();
  if (tabName === "settings") renderSystemInfo();
}

/* ---------------- Modals (Native <dialog> + Light Dismiss) ---------------- */

function initDialogs() {
  $$("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dlg = document.getElementById(btn.dataset.close);
      if (dlg) closeDialog(dlg);
    });
  });

  $$("dialog.modal").forEach((dlg) => {
    dlg.addEventListener("click", (e) => {
      if (e.target === dlg) closeDialog(dlg);
    });
    dlg.addEventListener("close", () => {
      if (dlg.id === "auth-dialog") stopQrPolling();
      if (dlg.id === "task-dialog") state.openTaskId = null;
    });
  });
}

function closeDialog(dlg) {
  if (dlg.open) dlg.close();
}

/* ---------------- Auth & Keepalive ---------------- */

function renderAuthStatus(status) {
  state.auth = status;
  const dot = $("#auth-dot");
  const label = $("#auth-label");
  dot.classList.remove("is-ok", "is-err", "is-warn");

  if (status?.valid) {
    dot.classList.add("is-ok");
    const chStr = status.channel_name
      ? ` [${status.channel_name}${status.ssoent ? `·${status.ssoent}` : ""}]`
      : "";
    const spaceStr =
      status.total_bytes > 0
        ? ` · ${formatBytes(status.used_bytes)}/${formatBytes(status.total_bytes)}`
        : "";
    label.textContent = `${status.user_name || "115 在线"}${chStr}${spaceStr}`;
  } else {
    dot.classList.add("is-err");
    label.textContent = "未登录 / Cookie 失效";
  }

  const demoBanner = $("#demo-banner");
  if (state.system?.demo_mode && status?.is_demo) {
    demoBanner.classList.remove("hidden");
  } else {
    demoBanner.classList.add("hidden");
  }
}

async function refreshAuthStatus(force = false) {
  try {
    const st = await api(`/api/auth/status?refresh=${force ? "true" : "false"}`);
    renderAuthStatus(st);
    if (force) {
      toast(st.valid ? `Cookie 有效：${st.user_name}` : st.message, st.valid ? "ok" : "err");
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

function stopQrPolling() {
  if (state.qrPollTimer) {
    clearInterval(state.qrPollTimer);
    state.qrPollTimer = null;
  }
}

async function startQrLogin() {
  stopQrPolling();
  const appId = $("#qr-app-select").value || "web";
  $("#qr-box").innerHTML = `<span class="muted">正在向 115 请求二维码...</span>`;
  $("#qr-status-text").textContent = "生成中...";

  try {
    const sess = await api("/api/auth/qrcode/start", {
      method: "POST",
      body: JSON.stringify({ app: appId }),
    });
    state.qrUid = sess.uid;
    $("#qr-box").innerHTML = `<img src="${esc(sess.qrcode_svg)}" alt="115 登录二维码" />`;
    $("#qr-status-text").textContent = sess.message;

    state.qrPollTimer = setInterval(async () => {
      if (!state.qrUid) return;
      try {
        const cur = await api(`/api/auth/qrcode/status/${encodeURIComponent(state.qrUid)}`);
        $("#qr-status-text").textContent = cur.message;
        if (cur.status === "success") {
          stopQrPolling();
          toast(cur.message, "ok");
          await refreshAuthStatus(true);
          await loadCloudFolders("0");
          closeDialog($("#auth-dialog"));
        } else if (["expired", "canceled", "error"].includes(cur.status)) {
          stopQrPolling();
        }
      } catch {
        stopQrPolling();
      }
    }, 1500);
  } catch (err) {
    $("#qr-box").innerHTML = `<span class="text-rose">获取二维码失败</span>`;
    $("#qr-status-text").textContent = err.message;
    toast(err.message, "err");
  }
}

/* ---------------- Local Directory Browser ---------------- */

async function loadLocalDir(relPath = state.localPath) {
  const search = $("#local-search").value.trim();
  const sort = $("#local-sort").value;
  try {
    const data = await api(
      `/api/local/list?path=${encodeURIComponent(relPath)}&search=${encodeURIComponent(search)}&sort=${encodeURIComponent(sort)}`
    );
    state.localPath = data.rel_path;
    state.localEntries = data.entries;
    renderLocalBreadcrumbs(data.breadcrumbs);
    renderLocalList();
  } catch (err) {
    $("#local-list").innerHTML = `<div class="empty-state">${esc(err.message)}</div>`;
  }
}

function renderLocalBreadcrumbs(crumbs) {
  const wrap = $("#local-breadcrumbs");
  wrap.innerHTML = "";
  crumbs.forEach((c, idx) => {
    if (idx > 0) {
      const sep = document.createElement("span");
      sep.className = "muted";
      sep.textContent = "/";
      wrap.appendChild(sep);
    }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "crumb-btn";
    btn.textContent = c.name;
    btn.addEventListener("click", () => {
      $("#local-search").value = "";
      loadLocalDir(c.rel_path);
    });
    wrap.appendChild(btn);
  });
}

function renderLocalList() {
  const wrap = $("#local-list");
  if (!state.localEntries.length) {
    wrap.innerHTML = `<div class="empty-state">当前目录为空或没有匹配项</div>`;
    return;
  }

  wrap.innerHTML = "";
  for (const entry of state.localEntries) {
    const checked = state.selectedPaths.has(entry.rel_path);
    const row = document.createElement("div");
    row.className = `file-row${checked ? " is-selected" : ""}`;

    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "file-check";
    cb.checked = checked;
    cb.addEventListener("change", () => {
      if (cb.checked) {
        state.selectedPaths.set(entry.rel_path, { name: entry.name, is_dir: entry.is_dir });
      } else {
        state.selectedPaths.delete(entry.rel_path);
      }
      row.classList.toggle("is-selected", cb.checked);
      renderSelectedSummary();
    });

    const icon = document.createElement("span");
    icon.className = "file-icon";
    icon.textContent = fileIcon(entry.name, entry.is_dir);

    const main = document.createElement("div");
    main.className = "file-main";
    const nameEl = document.createElement("span");
    nameEl.className = "file-name";
    nameEl.textContent = entry.name;
    nameEl.title = entry.name;

    const meta = document.createElement("div");
    meta.className = "file-meta";
    meta.textContent = entry.is_dir
      ? `${entry.item_count ?? 0} 项 · ${formatTime(entry.mtime)}`
      : `${formatBytes(entry.size_bytes)} · ${formatTime(entry.mtime)}`;

    main.append(nameEl, meta);
    main.addEventListener("click", () => {
      if (entry.is_dir) {
        $("#local-search").value = "";
        loadLocalDir(entry.rel_path);
      } else {
        cb.checked = !cb.checked;
        cb.dispatchEvent(new Event("change"));
      }
    });

    row.append(cb, icon, main);
    wrap.appendChild(row);
  }
}

function renderSelectedSummary() {
  const wrap = $("#selected-summary");
  const clearBtn = $("#clear-selection-btn");
  const count = state.selectedPaths.size;

  if (count === 0) {
    wrap.innerHTML = `<span class="muted">请勾选左侧要秒传的文件夹或文件</span>`;
    clearBtn.classList.add("hidden");
  } else {
    wrap.innerHTML = "";
    for (const [relPath, info] of state.selectedPaths.entries()) {
      const chip = document.createElement("span");
      chip.className = "sel-chip";
      const txt = document.createElement("span");
      txt.textContent = `${info.is_dir ? "📁" : "📄"} ${info.name}`;
      txt.title = relPath;
      const rm = document.createElement("button");
      rm.type = "button";
      rm.textContent = "×";
      rm.addEventListener("click", () => {
        state.selectedPaths.delete(relPath);
        renderLocalList();
        renderSelectedSummary();
      });
      chip.append(txt, rm);
      wrap.appendChild(chip);
    }
    clearBtn.classList.remove("hidden");
  }
  updateSubmitBar();
}

/* ---------------- 115 Cloud Directory Browser ---------------- */

async function loadCloudFolders(cid = state.cloudCid) {
  const search = $("#cloud-search").value.trim();
  const wrap = $("#cloud-list");
  wrap.innerHTML = `<div class="empty-state">加载 115 目录中...</div>`;

  try {
    const data = await api(
      `/api/cloud/list?cid=${encodeURIComponent(cid)}&search=${encodeURIComponent(search)}`
    );
    state.cloudCid = String(data.cid);
    state.cloudBreadcrumbs = data.breadcrumbs || [{ cid: "0", name: "根目录" }];
    state.cloudFolders = data.folders || [];
    $("#cloud-cid-tag").textContent = `cid: ${state.cloudCid}`;
    renderCloudBreadcrumbs();
    renderCloudList();
    renderBookmarks();
    updateTargetDisplay();
  } catch (err) {
    wrap.innerHTML = `<div class="empty-state text-rose">${esc(err.message)}<br/><br/><button class="btn btn-primary btn-sm" id="cloud-login-prompt" type="button">扫码登录 / 配置 Cookie</button></div>`;
    const btn = $("#cloud-login-prompt");
    if (btn) btn.addEventListener("click", openAuthDialog);
  }
}

function renderCloudBreadcrumbs() {
  const wrap = $("#cloud-breadcrumbs");
  wrap.innerHTML = "";
  state.cloudBreadcrumbs.forEach((c, idx) => {
    if (idx > 0) {
      const sep = document.createElement("span");
      sep.className = "muted";
      sep.textContent = "/";
      wrap.appendChild(sep);
    }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "crumb-btn";
    btn.textContent = c.name;
    btn.addEventListener("click", () => {
      $("#cloud-search").value = "";
      loadCloudFolders(c.cid);
    });
    wrap.appendChild(btn);
  });
}

function renderCloudList() {
  const wrap = $("#cloud-list");
  if (!state.cloudFolders.length) {
    wrap.innerHTML = `<div class="empty-state">该目录下暂无子文件夹（可直接上传到此目录，或点击右上角「+ 新建目录」）</div>`;
    return;
  }

  wrap.innerHTML = "";
  for (const folder of state.cloudFolders) {
    const row = document.createElement("div");
    row.className = "file-row";
    const icon = document.createElement("span");
    icon.className = "file-icon";
    icon.textContent = "☁️";

    const main = document.createElement("div");
    main.className = "file-main";
    const nameEl = document.createElement("span");
    nameEl.className = "file-name";
    nameEl.textContent = folder.name;
    nameEl.title = folder.name;

    const meta = document.createElement("div");
    meta.className = "file-meta";
    meta.textContent = `cid: ${folder.cid}${folder.updated_at ? ` · ${formatTime(folder.updated_at)}` : ""}`;

    main.append(nameEl, meta);
    main.addEventListener("click", () => {
      $("#cloud-search").value = "";
      loadCloudFolders(folder.cid);
    });

    row.append(icon, main);
    wrap.appendChild(row);
  }
}

function currentTargetLabel() {
  return state.cloudBreadcrumbs.map((b) => b.name).join(" / ") || "根目录";
}

function updateTargetDisplay() {
  $("#target-path-display").textContent = `${currentTargetLabel()} (cid: ${state.cloudCid})`;
  updateSubmitBar();
}

async function loadBookmarks() {
  try {
    state.bookmarks = await api("/api/cloud/bookmarks");
    renderBookmarks();
  } catch {
    state.bookmarks = [];
  }
}

function renderBookmarks() {
  const wrap = $("#cloud-bookmarks");
  wrap.innerHTML = "";
  const label = document.createElement("span");
  label.className = "muted";
  label.style.fontSize = "12px";
  label.textContent = "常用目录：";
  wrap.appendChild(label);

  if (!state.bookmarks.length) {
    const empty = document.createElement("span");
    empty.className = "muted";
    empty.style.fontSize = "12px";
    empty.textContent = "进入目标文件夹后点击右上角「★ 收藏/默认」即可一键直达";
    wrap.appendChild(empty);
    return;
  }

  for (const bm of state.bookmarks) {
    const chip = document.createElement("span");
    chip.className = `bookmark-chip${String(bm.cid) === String(state.cloudCid) ? " is-active" : ""}`;
    chip.title = bm.path_label || bm.name;

    const txt = document.createElement("span");
    txt.textContent = `★ ${bm.name}`;
    txt.addEventListener("click", () => loadCloudFolders(bm.cid));

    const del = document.createElement("span");
    del.className = "bookmark-del";
    del.textContent = "×";
    del.title = "取消收藏";
    del.addEventListener("click", async (e) => {
      e.stopPropagation();
      await api(`/api/cloud/bookmarks/${encodeURIComponent(bm.cid)}`, { method: "DELETE" });
      await loadBookmarks();
    });

    chip.append(txt, del);
    wrap.appendChild(chip);
  }
}

/* ---------------- File Filter & Task Submission ---------------- */

function renderFilterPresets() {
  const presets = state.system?.filter_presets || {};
  const wrap = $("#filter-presets-row");
  wrap.innerHTML = "";

  for (const [key, preset] of Object.entries(presets)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `pill-btn${state.activePreset === key ? " is-active" : ""}`;
    btn.textContent = preset.name;
    btn.title = preset.desc;
    btn.addEventListener("click", () => applyFilterPreset(key));
    wrap.appendChild(btn);
  }
}

function applyFilterPreset(key) {
  const preset = state.system?.filter_presets?.[key];
  if (!preset) return;
  state.activePreset = key;
  $("#f-mode").value = preset.filter_mode;
  $("#f-exts").value = preset.filter_extensions;
  $("#f-min-size").value = preset.filter_min_size_mb;
  $("#f-max-size").value = preset.filter_max_size_mb;
  $("#f-hidden").checked = Boolean(preset.filter_exclude_hidden);
  $("#f-keywords").value = preset.filter_exclude_keywords;
  renderFilterPresets();
}

function getFilterConfigFromUI() {
  return {
    filter_mode: $("#f-mode").value,
    filter_extensions: $("#f-exts").value.trim(),
    filter_min_size_mb: parseFloat($("#f-min-size").value || "0") || 0,
    filter_max_size_mb: parseFloat($("#f-max-size").value || "0") || 0,
    filter_exclude_hidden: $("#f-hidden").checked,
    filter_exclude_keywords: $("#f-keywords").value.trim(),
  };
}

function getSelectedMode() {
  const checked = document.querySelector('input[name="upload-mode"]:checked');
  return checked ? checked.value : "f";
}

function updateSubmitBar() {
  const n = state.selectedPaths.size;
  const disabled = n === 0;
  $("#preview-filter-btn").disabled = disabled;
  $("#create-task-btn").disabled = disabled;

  if (disabled) {
    $("#submit-hint").textContent = "请先在左侧勾选要秒传的本地文件夹或文件";
  } else {
    const modeLabel = { f: "纯秒传 (-f)", m: "秒传+断点续传 (-m)", u: "秒传+普通上传 (-u)" }[getSelectedMode()];
    $("#submit-hint").textContent = `已选 ${n} 项 → 115「${currentTargetLabel()}」· ${modeLabel}`;
  }
}

async function openFilterPreview() {
  const paths = Array.from(state.selectedPaths.keys());
  if (!paths.length) return;

  try {
    const data = await api("/api/local/preview", {
      method: "POST",
      body: JSON.stringify({
        source_paths: paths,
        filter_config: getFilterConfigFromUI(),
      }),
    });
    state.previewData = data;
    state.activePreviewTab = "included";
    renderPreviewModal();
    $("#preview-dialog").showModal();
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderPreviewModal() {
  const d = state.previewData;
  if (!d) return;
  const s = d.summary;

  $("#preview-stats").innerHTML = `
    <div class="stat-mini">
      <span>共扫描文件</span>
      <strong>${s.total_scanned} 个</strong>
    </div>
    <div class="stat-mini">
      <span>将秒传（保留）</span>
      <strong class="text-emerald">${s.included_count} 个 · ${formatBytes(s.included_bytes)}</strong>
    </div>
    <div class="stat-mini">
      <span>已过滤跳过</span>
      <strong class="text-amber">${s.skipped_count} 个 · ${formatBytes(s.skipped_bytes)}</strong>
    </div>
  `;
  $("#prev-inc-cnt").textContent = String(s.included_count);
  $("#prev-skip-cnt").textContent = String(s.skipped_count);
  $("#preview-confirm-btn").disabled = s.included_count === 0;

  $$("[data-preview-tab]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.previewTab === state.activePreviewTab);
  });

  const rows = state.activePreviewTab === "included" ? d.included : d.skipped;
  const wrap = $("#preview-table-wrap");
  if (!rows.length) {
    wrap.innerHTML = `<div class="empty-state">暂无记录</div>`;
    return;
  }

  const isSkip = state.activePreviewTab === "skipped";
  const bodyHtml = rows
    .slice(0, 300)
    .map(
      (f) => `
      <tr>
        <td class="mono">${esc(f.rel_dir ? `${f.rel_dir}/${f.file_name}` : f.file_name)}</td>
        <td>${formatBytes(f.size_bytes)}</td>
        ${isSkip ? `<td><span class="tag tag-amber">${esc(f.skip_reason)}</span></td>` : `<td><span class="tag tag-emerald">待秒传</span></td>`}
      </tr>`
    )
    .join("");

  wrap.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>目标相对路径</th>
          <th style="width: 110px;">体积</th>
          <th style="width: 180px;">${isSkip ? "过滤原因" : "状态"}</th>
        </tr>
      </thead>
      <tbody>${bodyHtml}</tbody>
    </table>
  `;
}

async function submitNewTask() {
  const paths = Array.from(state.selectedPaths.keys());
  if (!paths.length) return;

  try {
    const task = await api("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        source_paths: paths,
        target_cid: state.cloudCid,
        target_name: currentTargetLabel(),
        upload_mode: getSelectedMode(),
        filter_config: getFilterConfigFromUI(),
      }),
    });
    toast(`任务 #${task.id} 已加入秒传队列（${task.total_files} 个文件，已过滤 ${task.skipped_files} 个杂项）`, "ok");
    state.selectedPaths.clear();
    renderLocalList();
    renderSelectedSummary();
    closeDialog($("#preview-dialog"));
    switchView("tasks");
    await loadTasks();
  } catch (err) {
    toast(err.message, "err");
  }
}

/* ---------------- Task Queue & Live Logs ---------------- */

const STATUS_META = {
  queued: { text: "排队中", cls: "tag-slate" },
  running: { text: "秒传执行中", cls: "tag-blue" },
  completed: { text: "全部成功", cls: "tag-emerald" },
  partial_failed: { text: "部分失败", cls: "tag-amber" },
  failed: { text: "执行失败", cls: "tag-rose" },
  canceled: { text: "已中止", cls: "tag-slate" },
  interrupted: { text: "服务重启中断", cls: "tag-amber" },
};

async function loadTasks() {
  try {
    const data = await api("/api/tasks");
    state.tasks = data.tasks || [];
    state.stats = data.stats || {};
    renderKpis();
    renderTasksList();
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderKpis() {
  const s = state.stats || {};
  const running = s.running_tasks || 0;
  const queued = s.queued_tasks || 0;
  $("#kpi-active").textContent = `${running} / ${queued}`;
  $("#kpi-success").textContent = `${s.total_success_files || 0} 个文件`;
  $("#kpi-skipped").textContent = `${s.total_skipped_files || 0} 个文件`;
  $("#kpi-saved").textContent = formatBytes(s.total_saved_bytes || 0);

  const badge = $("#nav-queue-badge");
  const activeCount = running + queued;
  if (activeCount > 0) {
    badge.textContent = String(activeCount);
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }
}

function renderTasksList() {
  const wrap = $("#tasks-container");
  if (!state.tasks.length) {
    wrap.innerHTML = `<div class="empty-state">暂无任务记录。前往「新建秒传」勾选文件夹开始第一次秒传吧！</div>`;
    return;
  }

  wrap.innerHTML = "";
  for (const t of state.tasks) {
    const st = STATUS_META[t.status] || { text: t.status, cls: "tag-slate" };
    const total = Math.max(1, Number(t.total_files || 0));
    const okPct = Math.min(100, (Number(t.success_files || 0) / total) * 100);
    const failPct = Math.min(100 - okPct, (Number(t.failed_files || 0) / total) * 100);
    const canRetry =
      t.status !== "running" &&
      (Number(t.failed_files || 0) > 0 ||
        Number(t.completed_files || 0) < Number(t.total_files || 0) ||
        ["failed", "partial_failed", "canceled", "interrupted"].includes(t.status));

    const el = document.createElement("div");
    el.className = `task-item${t.status === "running" ? " is-running" : ""}`;
    el.innerHTML = `
      <div class="task-top">
        <div>
          <div class="task-title-line">
            <span class="tag ${st.cls}">${esc(st.text)}</span>
            <span class="task-title">#${t.id} ${esc(t.title)}</span>
            <span class="tag tag-slate">-${esc(t.upload_mode)}</span>
          </div>
          <div class="task-meta">
            目标：${esc(t.target_name || t.target_cid)} (cid: ${esc(t.target_cid)}) · 创建于 ${formatTime(t.created_at)}
          </div>
        </div>
        <div class="task-actions">
          <button class="btn btn-secondary btn-sm" data-act="detail" type="button">📄 详情与日志</button>
          ${t.status === "running" || t.status === "queued" ? `<button class="btn btn-danger-ghost btn-sm" data-act="cancel" type="button">⏹ 中止</button>` : ""}
          ${canRetry ? `<button class="btn btn-primary btn-sm" data-act="retry-same" type="button">🔁 重试失败项</button>` : ""}
          ${canRetry && t.upload_mode === "f" ? `<button class="btn btn-ghost btn-sm" data-act="retry-m" type="button" title="对未命中秒传的文件改用 -m 断点续传补传">🔄 -m 补传</button>` : ""}
          ${t.status !== "running" ? `<button class="btn btn-ghost btn-sm" data-act="delete" type="button">🗑</button>` : ""}
        </div>
      </div>

      <div class="progress-track">
        <div class="progress-ok" style="width: ${okPct.toFixed(1)}%"></div>
        <div class="progress-fail" style="width: ${failPct.toFixed(1)}%"></div>
      </div>

      <div class="task-stats-row">
        <span>
          进度：<strong>${t.completed_files} / ${t.total_files}</strong>
          · <span class="text-emerald">成功 ${t.success_files}</span>
          · <span class="text-rose">失败 ${t.failed_files}</span>
          · <span class="text-amber">已过滤 ${t.skipped_files}</span>
        </span>
        <span>${formatBytes(t.success_bytes)} / ${formatBytes(t.total_bytes)}</span>
      </div>

      ${t.current_file ? `<div class="task-current-file">▶ 正在处理：${esc(t.current_file)}</div>` : ""}
      ${t.error_message ? `<div class="task-error-bar">${esc(t.error_message)}</div>` : ""}
    `;

    el.querySelector('[data-act="detail"]').addEventListener("click", () => openTaskDetail(t.id));

    const cancelBtn = el.querySelector('[data-act="cancel"]');
    if (cancelBtn) {
      cancelBtn.addEventListener("click", async () => {
        await api(`/api/tasks/${t.id}/cancel`, { method: "POST" });
        toast(`已发送中止指令 (#${t.id})`, "info");
        await loadTasks();
      });
    }

    const retrySame = el.querySelector('[data-act="retry-same"]');
    if (retrySame) {
      retrySame.addEventListener("click", () => retryTask(t.id, null));
    }

    const retryM = el.querySelector('[data-act="retry-m"]');
    if (retryM) {
      retryM.addEventListener("click", () => retryTask(t.id, "m"));
    }

    const delBtn = el.querySelector('[data-act="delete"]');
    if (delBtn) {
      delBtn.addEventListener("click", async () => {
        await api(`/api/tasks/${t.id}`, { method: "DELETE" });
        toast(`已删除任务 #${t.id}`, "info");
        await loadTasks();
      });
    }

    wrap.appendChild(el);
  }
}

async function retryTask(taskId, newMode) {
  try {
    const res = await api(`/api/tasks/${taskId}/retry`, {
      method: "POST",
      body: JSON.stringify({ upload_mode: newMode }),
    });
    toast(`已重新入队 ${res.requeued_files} 个未完成/失败文件${newMode ? `（已切换 -${newMode} 模式）` : ""}`, "ok");
    await loadTasks();
    if (state.openTaskId === taskId) {
      await refreshOpenTaskDetail();
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

async function openTaskDetail(taskId) {
  state.openTaskId = taskId;
  state.openTaskFileFilter = "all";
  await refreshOpenTaskDetail();
  $("#task-dialog").showModal();
}

async function refreshOpenTaskDetail() {
  if (!state.openTaskId) return;
  try {
    const data = await api(
      `/api/tasks/${state.openTaskId}?file_status=${encodeURIComponent(state.openTaskFileFilter)}`
    );
    state.openTaskData = data;
    $("#td-title").textContent = `任务 #${data.id} · ${data.title}`;
    $("#td-subtitle").textContent = `目标：${data.target_name} (cid: ${data.target_cid}) · 模式：-${data.upload_mode} · 成功 ${data.success_files}/${data.total_files}`;

    const logBox = $("#td-log-box");
    logBox.textContent = data.log_text || "等待执行输出...";
    logBox.scrollTop = logBox.scrollHeight;

    renderTaskFilesTable(data.files || []);
    renderTaskDialogFooter(data);
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderTaskFilesTable(files) {
  const wrap = $("#td-files-wrap");
  if (!files.length) {
    wrap.innerHTML = `<div class="empty-state">当前筛选条件下无文件</div>`;
    return;
  }

  const badgeMap = {
    success: `<span class="tag tag-emerald">成功</span>`,
    failed: `<span class="tag tag-rose">失败</span>`,
    running: `<span class="tag tag-blue">执行中</span>`,
    pending: `<span class="tag tag-slate">待处理</span>`,
    skipped: `<span class="tag tag-amber">已过滤</span>`,
  };

  const rows = files
    .map(
      (f) => `
      <tr>
        <td class="mono">${esc(f.rel_dir ? `${f.rel_dir}/${f.file_name}` : f.file_name)}</td>
        <td>${formatBytes(f.size_bytes)}</td>
        <td>${badgeMap[f.status] || esc(f.status)}</td>
        <td class="muted">${esc(f.skip_reason || f.error_message || "-")}</td>
      </tr>`
    )
    .join("");

  wrap.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>文件</th>
          <th style="width: 100px;">体积</th>
          <th style="width: 85px;">状态</th>
          <th style="width: 240px;">说明 / 错误原因</th>
        </tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>
  `;
}

function renderTaskDialogFooter(data) {
  const footer = $("#td-footer");
  footer.innerHTML = "";
  const canRetry =
    data.status !== "running" &&
    (Number(data.failed_files || 0) > 0 || Number(data.completed_files || 0) < Number(data.total_files || 0));

  if (canRetry) {
    const b1 = document.createElement("button");
    b1.type = "button";
    b1.className = "btn btn-secondary";
    b1.textContent = "🔁 仅重试失败项 (-f)";
    b1.addEventListener("click", () => retryTask(data.id, "f"));

    const b2 = document.createElement("button");
    b2.type = "button";
    b2.className = "btn btn-primary";
    b2.textContent = "🔄 改用断点续传补传失败项 (-m)";
    b2.addEventListener("click", () => retryTask(data.id, "m"));

    footer.append(b1, b2);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn btn-ghost";
  closeBtn.textContent = "关闭";
  closeBtn.addEventListener("click", () => closeDialog($("#task-dialog")));
  footer.appendChild(closeBtn);
}

/* ---------------- Settings & System Info ---------------- */

async function loadSettings() {
  const s = await api("/api/settings");
  state.settings = s;

  $("#s-upload-mode").value = s.upload_mode || "f";
  $("#s-keepalive").value = s.keepalive_interval_min ?? 30;
  $("#s-http-retry").value = s.http_retry ?? 3;
  $("#s-parts-num").value = s.parts_num ?? 0;
  $("#s-http-proxy").value = s.http_proxy || "";
  $("#s-oss-proxy").value = s.oss_proxy || "";
  $("#s-aliyun").checked = Boolean(s.aliyun_internal);
  $("#s-verbose").checked = Boolean(s.verbose_log);

  // Sync workspace defaults
  const radio = document.querySelector(`input[name="upload-mode"][value="${s.upload_mode || "f"}"]`);
  if (radio) radio.checked = true;
  $("#f-mode").value = s.filter_mode || "exclude";
  $("#f-exts").value = s.filter_extensions || "";
  $("#f-min-size").value = s.filter_min_size_mb ?? 1;
  $("#f-max-size").value = s.filter_max_size_mb ?? 0;
  $("#f-hidden").checked = s.filter_exclude_hidden !== false;
  $("#f-keywords").value = s.filter_exclude_keywords || "";
  state.activePreset = s.filter_preset || "exclude_junk";
}

function renderSystemInfo() {
  const info = state.system;
  if (!info) return;
  const rows = [
    ["面板版本", `v${info.version}`],
    ["运行模式", info.demo_mode ? "Demo 演示模式（可随时切真机）" : "生产模式"],
    ["fake115uploader 引擎", info.binary_available ? `✅ 已就绪 (${info.fake115_bin})` : `⚠ 未检测到二进制（Demo 使用模拟器）`],
    ["本地媒体根目录", info.media_root],
    ["PT 保种只读保护", info.media_readonly ? "🔒 已处于只读安全状态" : "⚠ 当前目录可写，建议 Docker 使用 :ro 挂载"],
  ];
  $("#sys-info-body").innerHTML = rows
    .map(
      ([k, v]) => `
      <div class="sys-row">
        <span class="muted">${esc(k)}</span>
        <span class="sys-val">${esc(v)}</span>
      </div>`
    )
    .join("");
}

/* ---------------- SSE Real-Time Subscription ---------------- */

function connectSSE() {
  if (state.sse) state.sse.close();
  const es = new EventSource("/api/events");
  state.sse = es;

  es.addEventListener("auth_status", (e) => {
    try {
      renderAuthStatus(JSON.parse(e.data));
    } catch {}
  });

  es.addEventListener("task_update", (e) => {
    try {
      const payload = JSON.parse(e.data);
      const updated = payload.task;
      if (!updated) return;
      const idx = state.tasks.findIndex((t) => t.id === updated.id);
      if (idx >= 0) {
        state.tasks[idx] = { ...state.tasks[idx], ...updated };
      } else {
        state.tasks.unshift(updated);
      }
      renderTasksList();
      // Refresh KPI counts lightly
      api("/api/tasks")
        .then((d) => {
          state.stats = d.stats;
          renderKpis();
        })
        .catch(() => {});

      if (state.openTaskId === updated.id) {
        refreshOpenTaskDetail();
      }
    } catch {}
  });

  es.addEventListener("task_log", (e) => {
    try {
      const payload = JSON.parse(e.data);
      if (state.openTaskId === payload.task_id) {
        const box = $("#td-log-box");
        box.textContent += (box.textContent ? "\n" : "") + payload.line;
        box.scrollTop = box.scrollHeight;
      }
    } catch {}
  });
}

/* ---------------- Event Wiring & Bootstrap ---------------- */

function openAuthDialog() {
  $("#auth-dialog").showModal();
  if (!$("#qr-box img")) {
    startQrLogin();
  }
}

function bindEvents() {
  $$(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.tab));
  });

  $("#auth-pill-btn").addEventListener("click", openAuthDialog);
  $("#auth-refresh-btn").addEventListener("click", () => refreshAuthStatus(true));

  // Auth modal tabs
  $$("[data-auth-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.authTab;
      $$("[data-auth-tab]").forEach((b) => b.classList.toggle("is-active", b === btn));
      $("#auth-pane-qr").classList.toggle("hidden", target !== "qr");
      $("#auth-pane-cookie").classList.toggle("hidden", target !== "cookie");
    });
  });

  $("#qr-generate-btn").addEventListener("click", startQrLogin);
  $("#qr-app-select").addEventListener("change", startQrLogin);

  $("#cookie-save-btn").addEventListener("click", async () => {
    const raw = $("#cookie-textarea").value.trim();
    if (!raw) {
      toast("请先粘贴 115 Cookie", "err");
      return;
    }
    try {
      const st = await api("/api/auth/cookie", {
        method: "POST",
        body: JSON.stringify({ cookies: raw }),
      });
      renderAuthStatus(st);
      if (st.valid) {
        toast(`Cookie 验证成功：${st.user_name}`, "ok");
        closeDialog($("#auth-dialog"));
        await loadCloudFolders("0");
      } else {
        toast(st.message, "err");
      }
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("#cookie-logout-btn").addEventListener("click", async () => {
    const st = await api("/api/auth/logout", { method: "POST" });
    renderAuthStatus(st);
    $("#cookie-textarea").value = "";
    toast("已清除本地保存的 Cookie", "info");
    await loadCloudFolders("0");
  });

  // Local browser events
  $("#local-refresh-btn").addEventListener("click", () => loadLocalDir(state.localPath));
  $("#local-sort").addEventListener("change", () => loadLocalDir(state.localPath));
  $("#local-search").addEventListener("input", () => loadLocalDir(state.localPath));
  $("#local-select-all-btn").addEventListener("click", () => {
    for (const entry of state.localEntries) {
      state.selectedPaths.set(entry.rel_path, { name: entry.name, is_dir: entry.is_dir });
    }
    renderLocalList();
    renderSelectedSummary();
  });
  $("#clear-selection-btn").addEventListener("click", () => {
    state.selectedPaths.clear();
    renderLocalList();
    renderSelectedSummary();
  });

  // Cloud browser events
  $("#cloud-refresh-btn").addEventListener("click", () => loadCloudFolders(state.cloudCid));
  $("#cloud-search").addEventListener("input", () => loadCloudFolders(state.cloudCid));
  $("#manual-cid-go").addEventListener("click", () => {
    const cid = $("#manual-cid-input").value.trim();
    if (cid) loadCloudFolders(cid);
  });
  $("#cloud-bookmark-btn").addEventListener("click", async () => {
    const last = state.cloudBreadcrumbs[state.cloudBreadcrumbs.length - 1] || { cid: "0", name: "根目录" };
    await api("/api/cloud/bookmarks", {
      method: "POST",
      body: JSON.stringify({
        cid: state.cloudCid,
        name: last.name,
        path_label: currentTargetLabel(),
        set_default: true,
      }),
    });
    toast(`已收藏「${last.name}」并设为默认秒传目录`, "ok");
    await loadBookmarks();
  });

  $("#cloud-mkdir-btn").addEventListener("click", () => {
    $("#mkdir-parent-label").textContent = currentTargetLabel();
    $("#mkdir-name-input").value = "";
    $("#mkdir-dialog").showModal();
  });

  $("#mkdir-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = $("#mkdir-name-input").value.trim();
    if (!name) return;
    try {
      const res = await api("/api/cloud/mkdir", {
        method: "POST",
        body: JSON.stringify({ pid: state.cloudCid, name }),
      });
      toast(res.existed ? `目录「${res.name}」已存在` : `已创建目录「${res.name}」`, "ok");
      closeDialog($("#mkdir-dialog"));
      await loadCloudFolders(res.cid);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Upload strategy & filter events
  $$('input[name="upload-mode"]').forEach((r) => r.addEventListener("change", updateSubmitBar));
  $("#toggle-advanced-filter").addEventListener("click", () => {
    const box = $("#advanced-filter-box");
    const open = box.classList.toggle("hidden");
    $("#toggle-advanced-filter").textContent = open ? "展开详细规则 ▾" : "收起详细规则 ▴";
  });

  $("#preview-filter-btn").addEventListener("click", openFilterPreview);
  $("#create-task-btn").addEventListener("click", submitNewTask);
  $("#preview-confirm-btn").addEventListener("click", submitNewTask);

  $$("[data-preview-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activePreviewTab = btn.dataset.previewTab;
      renderPreviewModal();
    });
  });

  // Tasks & task detail dialog
  $("#tasks-refresh-btn").addEventListener("click", loadTasks);
  $$("[data-td-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const t = btn.dataset.tdTab;
      $$("[data-td-tab]").forEach((b) => b.classList.toggle("is-active", b === btn));
      $("#td-pane-logs").classList.toggle("hidden", t !== "logs");
      $("#td-pane-files").classList.toggle("hidden", t !== "files");
    });
  });
  $$("[data-file-status]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.openTaskFileFilter = btn.dataset.fileStatus;
      $$("[data-file-status]").forEach((b) => b.classList.toggle("is-active", b === btn));
      refreshOpenTaskDetail();
    });
  });
  $("#td-copy-log-btn").addEventListener("click", async () => {
    const txt = $("#td-log-box").textContent || "";
    try {
      await navigator.clipboard.writeText(txt);
      toast("日志已复制到剪贴板", "ok");
    } catch {
      toast("复制失败，请手动选中复制", "err");
    }
  });

  // Settings form
  $("#settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const payload = {
        upload_mode: $("#s-upload-mode").value,
        keepalive_interval_min: parseInt($("#s-keepalive").value || "30", 10),
        http_retry: parseInt($("#s-http-retry").value || "3", 10),
        parts_num: parseInt($("#s-parts-num").value || "0", 10),
        http_proxy: $("#s-http-proxy").value.trim(),
        oss_proxy: $("#s-oss-proxy").value.trim(),
        aliyun_internal: $("#s-aliyun").checked,
        verbose_log: $("#s-verbose").checked,
        ...getFilterConfigFromUI(),
      };
      await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      toast("设置已保存并同步写入 fake115uploader.json", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function bootstrap() {
  initTheme();
  initDialogs();
  bindEvents();

  try {
    state.system = await api("/api/system/info");
    state.stats = state.system.stats;

    // Populate QR apps select
    const qrSel = $("#qr-app-select");
    qrSel.innerHTML = "";
    for (const app of state.system.qr_apps || []) {
      const opt = document.createElement("option");
      opt.value = app.id;
      opt.textContent = `${app.name} — ${app.desc}`;
      qrSel.appendChild(opt);
    }

    // Readonly safety badge
    const roBadge = $("#readonly-badge");
    if (state.system.media_readonly) {
      roBadge.textContent = "🔒 只读安全";
      roBadge.className = "tag tag-emerald";
    } else {
      roBadge.textContent = "⚠ 可写目录（建议 :ro 挂载）";
      roBadge.className = "tag tag-amber";
    }

    await loadSettings();
    renderFilterPresets();
    renderKpis();
    renderSystemInfo();

    await refreshAuthStatus(false);
    await loadBookmarks();
    await loadLocalDir("");
    await loadCloudFolders(state.settings?.default_cid || "0");
    await loadTasks();
    connectSSE();
  } catch (err) {
    toast(`初始化失败：${err.message}`, "err");
  }
}

document.addEventListener("DOMContentLoaded", bootstrap);
