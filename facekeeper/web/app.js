"use strict";
const $ = (id) => document.getElementById(id);
// Only the mapped document in our native window receives this bridge.
// Requests and JPEGs stay inside the app even when the machine is offline.
const desktop = location.hostname === "facekeeper.invalid" ? window.chrome.webview : null;
const pending = new Map();
const pageId = crypto.randomUUID();
let sequence = 0;
desktop?.addEventListener("message", ({ data }) => {
  const entry = pending.get(data.id);
  if (!entry) return;
  pending.delete(data.id);
  if ("error" in data) entry.reject(new Error(data.error));
  else entry.resolve(data.value);
});
function command(name, data) {
  return new Promise((resolve, reject) => {
    const id = pageId + ":" + ++sequence;
    pending.set(id, { resolve, reject });
    try {
      desktop.postMessage(JSON.stringify({ id, name, data }));
    } catch (err) {
      pending.delete(id);
      reject(err);
    }
  });
}
const token = location.pathname.slice("/open-".length);
const esc = (v) =>
  String(v ?? "").replace(
    /[<>&"']/g,
    (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;", "'": "&#39;" })[c],
  );
const base = (path) => path.split(/[\\/]/).filter(Boolean).pop() || path;
const lines = (v) =>
  v
    .split(/\r?\n/)
    .map((s) => s.trim().replace(/^"|"$/g, ""))
    .filter(Boolean);
const labels = { all: "全部", face: "有脸", none: "未检出", maybe: "待确认", error: "异常" };
const states = {
  indexing: "统计文件中",
  running: "扫描中",
  paused: "已暂停",
  stopped: "已停止",
  done: "已完成",
  error: "任务异常",
};
const actions = { move: "移动", copy: "复制", rename: "重命名" };
const modes = {
  quick: ["快速", "单次检测"],
  standard: ["标准", "增加旋转复检"],
  fine: ["精细", "多尺度与分块"],
  extreme: ["极致", "多模型交叉复检"],
  custom: ["自定义", "自由组合策略"],
};
const nav = {
  home: "工作台",
  new: "新建任务",
  scan: "扫描进度",
  review: "图片审核",
  rename: "批量重命名",
  history: "历史任务",
  restore: "文件恢复",
  models: "模型管理",
  settings: "系统设置",
};
const paths = {
  home: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  new: "M3 6h7l2 2h9v12H3zM12 11v6m-3-3h6",
  scan: "M3 8V4h5m8 0h5v4m0 8v4h-5m-8 0H3v-4m0-4h18",
  review: "M3 4h18v16H3zM3 17l6-6 4 4 3-3 5 5M16 8h.1",
  rename: "M4 16 17 3l4 4L8 20H4zM14 6l4 4M12 20h9",
  history: "M3 10a9 9 0 1 1 1.5 7M3 4v6h6m3-3v6l4 2",
  restore: "M4 4h16v5H4zM6 9v11h12V9M10 13h4",
  models: "M12 2 2 7l10 5 10-5zM2 12l10 5 10-5M2 17l10 5 10-5",
  settings: "M4 6h6m4 0h6M4 12h2m4 0h10M4 18h9m4 0h3M10 4h4v4h-4zM6 10h4v4H6zM13 16h4v4h-4z",
  moon: "M20 15A9 9 0 0 1 9 3a9 9 0 1 0 11 12Z",
  sun: "M17 12a5 5 0 1 0-10 0 5 5 0 1 0 10 0M12 1v2m0 18v2M1 12h2m18 0h2M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2",
  shield: "M12 2 4 5v7c0 5 8 10 8 10s8-5 8-10V5zM8 12l3 3 5-6",
  next: "M9 5l7 7-7 7",
  plus: "M5 12h14M12 5v14",
  x: "M6 6l12 12M18 6 6 18",
  folder: "M3 5h7l2 3h9v12H3z",
  exit: "M10 4H4v16h6m-1-8h13l-5 5m5-5-5-5",
};
const icon = (name) =>
  `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;
const btn = (label, action, cls = "", value = "", disabled = false) =>
  `<button type="button" data-do="${action}" data-v="${esc(value)}" class="${cls}" ${disabled ? "disabled" : ""}>${label}</button>`;
const link = (key, label = nav[key], cls = "") => btn(label, "go", cls, key);
const empty = (text, sub = "", action = "") =>
  `<div class="empty">${icon("folder")}<b>${text}</b><p>${sub}</p>${action}</div>`;
const attr = (o, k) => (o === k ? "selected" : "");
const check = (id, label, value) =>
  `<label><input id="${id}" type="checkbox" ${value ? "checked" : ""}> ${label}</label>`;
const num = (id, label, val, min, max, step = 1) =>
  `<label class="field"><span>${label}</span><input type="number" id="${id}" value="${Number(val)}" min="${min}" max="${max}" step="${step}"></label>`;
const field = (id, text, kind = "folder") =>
  `<div class="row"><input class="stretch" id="${id}" placeholder="${text}">${btn(icon("folder") + "浏览", "pick", "", id + ":" + kind)}</div>`;
const fmt = (n) =>
  n < 60 ? Math.floor(n) + " 秒" : Math.floor(n / 60) + " 分 " + Math.floor(n % 60) + " 秒";
const defaults = {
  workers: 2,
  mode: "fine",
  engine: "auto",
  device: "auto",
  threshold: 0.72,
  review: 0.35,
  rotate: true,
  scales: true,
  tiles: true,
  auxiliary: false,
  dark: matchMedia("(prefers-color-scheme:dark)").matches,
};
let cfg = { ...defaults },
  models = null,
  jobs = [],
  current,
  tab = "home",
  kind = "all",
  page = 1,
  images = [],
  chosen = new Set(),
  previewId = null,
  renameSource = "folder",
  mode,
  toastTimer,
  revision = 0;
const task = () => jobs.find((j) => j.id === current);
const modelName = () => !models ? "自动选择" : models.scrfd.ready ? "SCRFD-10G" : "YuNet";
const modelFor = (j) => (j.options.engine === "scrfd" ? "SCRFD-10G" : "YuNet");
const configuredModel = () => cfg.engine === "auto" ? modelName() : modelFor({ options: cfg });
const jobTitle = (j) =>
  esc(base(j.roots[0])) + (j.roots.length > 1 ? " 等 " + j.roots.length + " 个文件夹" : "");
async function api(name, data = {}) {
  if (desktop) return command(name, data);
  // Only repeat a failed read. A lost reply to a mutation does not mean it failed.
  const readOnly = ["list", "models", "items", "operation", "history", "ping", "settings"].includes(name)
    && !data.save;
  for (let attempt = 0; ; attempt++) {
    try {
      return await request(name, data);
    } catch (err) {
      const transient = err instanceof TypeError || err.name === "AbortError";
      if (!transient) throw err;
      if (readOnly && !attempt) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        continue;
      }
      if (!readOnly) throw new Error("未收到本机服务的结果，请先检查任务或恢复记录，再决定是否重试。");
      throw new Error("暂时无法连接本机服务，正在重连…");
    }
  }
}
async function request(name, data) {
  // Time out only safe reads. Never automatically retry a file operation.
  const controller = new AbortController();
  const timer = ["list", "models", "settings", "operation", "ping"].includes(name) && !data.save
    ? setTimeout(() => controller.abort(), 8000)
    : null;
  try {
    const r = await fetch("/" + name, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Session": token },
      body: JSON.stringify(data),
      signal: controller.signal,
    });
    if (r.status === 403) throw new Error("本机连接验证失败，请从 FaceKeeper.exe 重新启动。");
    const result = await r.json();
    if (!r.ok) throw new Error(result.error || "操作未成功，请重试");
    return result;
  } finally {
    clearTimeout(timer);
  }
}
function toast(text) {
  clearTimeout(toastTimer);
  const el = $("toast");
  if ($("dialog").open) $("dialog").append(el);
  else document.body.append(el);
  el.hidden = false;
  el.textContent = text;
  toastTimer = setTimeout(() => (el.hidden = true), 4800);
}
function closeDialog() {
  document.body.append($("toast"));
  $("dialog").close();
  previewId = null;
}
function dialog(title, body, view = false, locked = false) {
  const d = $("dialog");
  if (d.contains($("toast"))) document.body.append($("toast"));
  d.className = view ? "view" : "";
  d.innerHTML = `<div class="line"><h2>${title}</h2>${locked ? "" : btn(icon("x"), "close", "plain")}</div>${body}`;
  d.dataset.locked = String(locked);
  if (!d.open) d.showModal();
}
function theme() {
  document.documentElement.classList.toggle("dark", cfg.dark);
  $("theme").innerHTML = icon(cfg.dark ? "sun" : "moon");
  $("theme").title = cfg.dark ? "切换浅色" : "切换深色";
  $("theme").setAttribute("aria-label", $("theme").title);
}
function clearButton() {
  const available = jobs.some((j) => ["done", "stopped", "error"].includes(j.state));
  return btn("清除记录", "clearHistory", "plain", "", !available);
}
function deleteButton(j) {
  if (["running", "indexing"].includes(j.state)) return "";
  return btn(j.state === "paused" ? "删除任务" : "删除记录", "deleteTask", "plain danger", j.id);
}
function record(j) {
  return `<div class="record"><div class="glyph">${icon("folder")}</div>
 <div class="info"><h3 class="truncate" title="${esc(j.roots.join("\n"))}">${jobTitle(j)}</h3><small>${esc(j.created)} · ${modes[j.options.mode][0]} · ${modelFor(j)}</small></div>
 <span>${j.processed} / ${j.total} 张</span><span class="badge ${j.state}">${states[j.state]}</span>
 ${btn("查看", "task", "", j.id)}${j.state === "done" ? btn("审核", "results", "primary", j.id) : ""}${deleteButton(j)}</div>`;
}
function records(max = jobs.length) {
  return `<div class="records">${jobs.length ? jobs.slice(0, max).map(record).join("") : empty("还没有扫描记录", "创建第一个任务后，可在这里查看结果与进度。")}</div>`;
}
function home() {
  const art = `<svg class="art" viewBox="0 0 470 240" fill="none" aria-hidden="true">
 <defs><linearGradient id="sky" x2="0" y2="1"><stop stop-color="#ffd498"/><stop offset="1" stop-color="#f89a67"/></linearGradient></defs>
 <circle cx="235" cy="126" r="190" stroke="#71cbae" opacity=".14"/><circle cx="235" cy="126" r="150" stroke="#71cbae" opacity=".25"/>
 <g transform="rotate(13 304 115)"><rect x="232" y="36" width="148" height="174" rx="10" fill="#96cfc3"/><rect x="242" y="46" width="128" height="133" rx="4" fill="#69a6a3"/><path d="M242 153l70-63 58 60v29H242Z" fill="#337670"/><path d="M242 148l33-32 95 53v10H242Z" fill="#205a57"/></g>
 <g transform="rotate(-10 187 125)"><rect x="122" y="24" width="160" height="185" rx="10" fill="#fff9ed"/><rect x="132" y="34" width="140" height="147" rx="5" fill="url(#sky)"/>
 <circle cx="218" cy="81" r="28" fill="#ffeac4"/><path d="M132 124Q155 112 171 120T219 120Q250 107 272 100V181H132Z" fill="#dc775c"/>
 <path d="M132 149Q177 132 200 86c13-26 42-26 48-5 2 7-2 14 5 23l-7 4q1 15-11 14l-4 15q34 14 41 28v16H132Z" fill="#1b4843"/>
 <path d="M225 70q-16 19-10 47t-36 51q17-13 15-42t31-56" fill="#25675d"/>
 <path d="M172 49h-22v22m85-22h20v22m0 70v22h-20m-85-22v22h22" stroke="#fff" stroke-width="3"/></g>
 <circle cx="283" cy="171" r="29" fill="#bdf6d6" stroke="#133e39" stroke-width="5"/><path d="M271 171l8 8 16-17" stroke="#14664e" stroke-width="5" stroke-linecap="round"/>
 <path d="M91 49v26M78 62h26m296 97v16m-8-8h16" stroke="#bdf6d6" stroke-width="2"/></svg>`;
  const active = jobs.find((j) => ["running", "indexing", "paused"].includes(j.state));
  return `<section class="hero">${art}<h2>从照片中，留下人像</h2><p>本地人脸检测 · 扫描不改动原图</p>
 ${active ? btn("查看当前任务", "task", "", active.id) : link("new", icon("plus") + "新建筛选任务")}</section>
 <div class="tools">${[
   ["review", "复核检测结果"],
   ["rename", "按昵称自动编号"],
   ["restore", "撤销整理操作"],
 ]
   .map(([key, sub]) =>
     link(
       key,
       `<span class="glyph">${icon(key)}</span><span><b>${nav[key]}</b><small>${sub}</small></span>${icon("next")}`,
       "tile",
     ),
   )
   .join("")}</div>
 <div class="bar"><h2>最近任务</h2><div class="row">${clearButton()}${link("history", "查看全部" + icon("next"), "plain")}</div></div>${records(4)}`;
}
function newTask() {
  mode = cfg.mode;
  return `<div class="panel"><div class="line"><h2>图片目录</h2>${btn(icon("plus") + "添加文件夹", "pick", "primary", "roots:multi")}</div>
 <p>包含所有子文件夹。可重复添加，或每行粘贴一个完整路径。</p>
 <textarea class="section" id="roots" rows="3" aria-label="图片目录" placeholder="例如 D:\\写真\\小鹿"></textarea>
 <details><summary>排除指定目录（可选）</summary><p>跳过所选目录及所有子目录中的图片。只影响本次扫描，不删除文件。</p><textarea class="section" aria-label="排除目录" id="excludes" placeholder="每行一个完整路径"></textarea>${btn("添加排除目录", "pick", "", "excludes:multi")}</details></div>
 <div class="panel"><div class="line"><h2>检测模式</h2>${link("settings", "高级参数", "plain")}</div>
 <div class="modes">${Object.entries(modes)
   .map(([k, [title, sub]]) =>
     btn(`<b>${title}</b><small>${sub}</small>`, "mode", k === mode ? "active" : "", k),
   )
   .join("")}</div>
 <div id="custom" ${mode === "custom" ? "" : "hidden"}><div class="row section">${[
   ["rotate", "旋转复检"],
   ["scales", "多尺度"],
   ["tiles", "高分辨率分块"],
   ["auxiliary", "辅助复检"],
 ]
   .map(([k, v]) => check(k, v, cfg[k]))
   .join("")}</div></div>
 <div class="line"><span>主模型 · <b id="main-model">${configuredModel()}</b>　<span id="worker-count">${cfg.workers}</span> 路并发</span>${link("models", "管理模型", "plain")}</div></div>
 <div class="line"><span class="muted">仅扫描。完成审核后，再选择复制或移动。</span>${btn(icon("scan") + "开始扫描", "start", "primary")}</div>`;
}
function scan() {
  const j = task(),
    done = j.state === "done",
    live = ["indexing", "running"].includes(j.state);
  return `<section class="panel"><div class="line"><h2>${jobTitle(j)}</h2><span class="badge ${j.state}">${states[j.state]}</span></div>
 <p class="path">${esc(j.roots.join(" · "))}</p><div class="bar"><h3>${j.processed} / ${j.total} 张</h3><b>${j.total ? Math.floor((j.processed * 100) / j.total) : done ? 100 : 0}%</b></div>
 <progress max="${j.total || 1}" ${j.state === "indexing" ? "" : `value="${j.processed}"`}></progress>
 <div class="line muted"><span>${j.speed} 张/秒　已用 ${fmt(j.elapsed)}　${live && j.speed ? "预计还需 " + fmt(j.eta) : ""}</span><span>缓存命中 ${j.cached} 张</span></div>
 <p>${modes[j.options.mode][0]}模式 · ${modelFor(j)} · ${j.options.workers} 路并发</p>
 ${live ? `<p class="path truncate">${esc(j.current)}</p>` : ""}${j.message ? `<p class="warning path">${esc(j.message)}</p>` : ""}</section>
 <div class="metrics">${["face", "none", "maybe", "error"].map((k) => btn(`<span>${labels[k]}</span><b class="${k}">${j[k]}</b>`, "filter", "", k)).join("")}</div>
 <div class="line"><div class="row">${btn("导出 CSV", "export", "", j.id, !done)}${link("history")}${deleteButton(j)}</div>
 <div class="row">${done ? btn("审核全部图片", "filter", "primary", "all") : `${j.state !== "stopped" ? btn("停止", "control", "danger", "stop") : ""}${btn(live ? "暂停" : "继续扫描", "control", "primary", live ? "pause" : "resume")}`}</div></div>`;
}

function taskSelect(id, done = false) {
  return `<select id="${id}" aria-label="选择任务">${jobs
    .filter((j) => !done || j.state === "done")
    .map(
      (j) =>
        `<option value="${j.id}" ${attr(j.id, current)}>#${j.id} · ${jobTitle(j)} · ${j.created}</option>`,
    )
    .join("")}</select>`;
}
// Keep spare connections for controls in browser compatibility mode. Limit
// decoded thumbnails in both modes and discard results for old pages.
let loading = 0;
const thumbnails = [];
const visible = new IntersectionObserver((entries) => {
  for (const { target, isIntersecting } of entries) {
    if (!isIntersecting) continue;
    visible.unobserve(target);
    thumbnails.push(target);
  }
  loadThumbnails();
}, { rootMargin: "240px" });
async function showImage(img, full = false) {
  const id = Number(img.dataset.photo);
  try {
    const src = desktop
      ? await command("picture", { id, full })
      : "/" + token + (full ? "/full/" : "/thumb/") + id;
    if (!img.isConnected) return;
    img.src = src;
    await img.decode();
  } catch {
    if (img.isConnected) img.alt = "无法预览，请检查原文件";
  }
}
function loadThumbnails() {
  while (loading < 2 && thumbnails.length) {
    const img = thumbnails.shift();
    if (!img.isConnected) continue;
    loading++;
    showImage(img).finally(() => {
      loading--;
      loadThumbnails();
    });
  }
}
function review(result) {
  images = result.items;
  const j = task(),
    done = j.state === "done",
    pages = Math.max(1, Math.ceil(result.total / 48));
  const gallery = images
    .map(
      (item) => `<div class="photo" id="card${item.id}">
 <input type="checkbox" data-id="${item.id}" aria-label="选择 ${esc(base(item.path))}">
 <button data-do="preview" data-v="${item.id}" title="${esc(item.path + "\n" + item.error)}">
 <img data-photo="${item.id}" alt="正在加载缩略图">
 <div class="caption"><div class="truncate">${esc(base(item.path))}</div><div class="line">
 <span class="${item.status}">${labels[item.status]}</span><small>${item.manual ? "人工" : item.score ? Math.round(item.score * 100) + "%" : "—"}</small>
 </div></div></button></div>`,
    )
    .join("");
  return `<div class="row"><div class="stretch">${taskSelect("chooseTask")}</div>${btn("查看进度", "go", "", "scan")}${btn("导出 CSV", "export", "", current, !done)}</div>
 <div class="row filters">${Object.keys(labels)
   .map((k) =>
     btn(labels[k] + " " + (k === "all" ? j.processed : j[k]), "filter", k === kind ? "active" : "", k),
   )
   .join("")}</div>
 ${
   done
     ? `<div class="line"><div class="row actions">${btn("全选本页", "all")}${btn("反选", "invert")}<small id="chosen">已选 0 张</small></div>
 <div class="row actions">${btn("保留 K", "mark", "", "face")}${btn("筛除 X", "mark", "danger", "none")}${btn("重新识别", "retry")}</div></div>`
     : "<p>扫描完成后可批量审核。</p>"
 }
 <div class="line help"><span>${kind === "error" ? "读取或检测异常，保留原文件。点击缩略图查看原因。" : kind === "none" ? "未检出也可能漏掉人脸，请在整理前复核。" : "点击预览检测框。筛除仅修改分类，不会移动图片。"}</span>
 ${done && kind === "face" ? btn("为有脸图片编号", "renameTask") : done && j.none ? btn(kind === "none" ? "整理未检出图片" : "查看未检出图片", kind === "none" ? "sort" : "filter", "primary", "none") : ""}</div>
 <div class="gallery section">${gallery}</div>${gallery ? "" : empty("此分类暂无图片")}
 <div class="line"><small>共 ${result.total} 张</small><div class="row">${btn("上一页", "page", "", page - 1, page <= 1)}${page} / ${pages}${btn("下一页", "page", "", page + 1, page >= pages)}</div></div>`;
}
function updateSelection() {
  for (const el of document.querySelectorAll("[data-id]")) {
    el.checked = chosen.has(+el.dataset.id);
    el.parentElement.classList.toggle("selected", el.checked);
  }
  if ($("chosen")) $("chosen").textContent = "已选 " + chosen.size + " 张";
}
function preview(id) {
  previewId = id;
  const item = images.find((i) => i.id === id),
    index = images.indexOf(item);
  const boxes = item.boxes
    .map(
      ([x, y, w, h, s]) =>
        `<div class="box" style="left:${100 * x}%;top:${100 * y}%;width:${100 * w}%;height:${100 * h}%"><span>${s ? Math.round(s * 100) + "%" : "疑似"}</span></div>`,
    )
    .join("");
  dialog(
    esc(base(item.path)),
    `<div class="preview"><img data-photo="${item.id}" alt="无法预览，文件可能已移动">${boxes}</div>
 <div class="path">${esc(item.path)}</div>
 <p class="${item.status}">${labels[item.status]} · ${esc(item.error || "检测最高置信度 " + (item.score * 100).toFixed(1) + "%")}</p>
 <div class="line section"><div class="row">${btn("← 上一张", "preview", "", images[index - 1]?.id, index === 0)}${btn("下一张 →", "preview", "", images[index + 1]?.id, index === images.length - 1)}</div>
 ${task().state === "done" && item.status !== "error" ? `<div class="row">${btn("保留 K", "mark", "primary", "face")}${btn("筛除 X", "mark", "danger", "none")}</div>` : ""}</div>`,
    true,
  );
  showImage($("dialog").querySelector(".preview img"), true);
}
function rename() {
  const folder = renameSource === "folder";
  return `<div class="panel">
 <h2>选择编号范围</h2><div class="row section">${btn("已整理的文件夹", "source", folder ? "active" : "", "folder")}${btn("任务中的有脸图片", "source", folder ? "" : "active", "task", !jobs.some((j) => j.state === "done"))}</div>
 ${folder ? `${field("folder", "粘贴写真目录，或选择文件夹")}<div class="section">${check("recursive", "包含子文件夹", false)}</div><small>该范围内的所有支持格式都会参与编号，不运行人脸检测。</small>` : taskSelect("renameJob", true)}</div>
 <div class="panel"><h2>命名规则</h2>
 <div class="section"><label><span>昵称（选填）</span><input id="nickname" placeholder="留空使用图片所在文件夹名，例如 小鹿"></label><p>留空时，每个文件夹从起始编号分别计数。填写昵称后，跨文件夹连续编号。</p></div>
 <div class="grid">${num("start", "起始编号", 1, 0, 999999999)}${num("digits", "编号位数", 4, 1, 12)}</div>
 <div class="help" id="example">文件名示例　小鹿_0001.jpg</div></div>
 <div class="line"><span class="muted">保留原扩展名，跳过占用编号，可批量撤销。</span>${btn("预览重命名", "plan", "primary", "rename")}</div>`;
}
function restore(history) {
  return `<div class="help">按最近操作优先恢复。遇到原路径被占用、文件缺失或内容变化会跳过。</div>
 <div class="records section">${history.map((h) => `<div class="record"><div class="glyph">${icon("restore")}</div><div class="info"><b>${actions[h.action]} · ${h.count} 张</b><p>${esc(h.created)}　批次 ${esc(h.batch.slice(0, 7))}</p></div><small>剩余 ${h.remaining} 张</small>${btn(h.remaining ? "撤销本批" : "已恢复", "undo", "", h.batch, !h.remaining)}</div>`).join("") || empty("还没有文件操作", "复制、移动或重命名后可在这里撤销。")}</div>`;
}
function modelPage() {
  if (!models) return empty("正在检查本地模型", "您可以先新建任务或整理文件。");
  return ["scrfd", "yunet"]
    .map((engine) => {
      const m = models[engine],
        s = engine === "scrfd";
      return `<div class="panel">
   <div class="line"><h2>${m.name} ${s ? "· 优先模型" : "· 内置轻量模型"}</h2><span class="badge ${m.ready ? "face" : "maybe"}">${m.bundled ? "内置 · 已校验" : m.ready ? "已校验" : "未安装或校验失败"}</span></div>
   <p>${s ? "自动模式安装后优先使用。除快速模式外，未明确命中时还会使用 YuNet 复检。" : "离线可用。极致模式另有 OpenCV 正脸与侧脸辅助复检。"}</p>
   <p>${s ? "约 17 MB" : "约 227 KB"} · ${esc(m.device)} · ${esc(m.license)}</p>
   <details><summary>本机路径与校验值</summary><p class="path">${esc(m.path)}<br>SHA-256　${esc(m.sha256)}</p></details>
   ${
     m.bundled
       ? '<div class="help">已从程序包加载 SCRFD-10G，自动模式将优先使用，无需联网下载。</div>'
       : s
       ? `<div class="help">下载官方 buffalo_l.zip 约 289 MB，校验后只保留 det_10g.onnx。也可离线导入这两种文件之一。<br><a href="https://github.com/deepinsight/insightface/tree/master/model_zoo" target="_blank" rel="noreferrer">查看权重授权条款</a></div>
   <div class="section">${check("authorized", "我确认已具备相应模型的使用权限", false)}</div>`
       : ""
   }
   ${m.bundled ? "" : `<div class="row">${btn(m.ready ? "重新下载" : "下载模型", "download", "primary", engine)}${btn("离线导入", "import", "", engine)}</div>`}</div>`;
    })
    .join("");
}
function settings() {
  const select = (id, title, values) =>
    `<label><span>${title}</span><select id="${id}">${Object.entries(values)
      .map(([k, v]) => `<option value="${k}" ${attr(k, cfg[id])}>${v}</option>`)
      .join("")}</select></label>`;
  return `<div class="panel"><h2>检测偏好</h2>
 <div class="grid">${select("engine", "模型选择", { auto: "自动 · 优先 SCRFD-10G", scrfd: "要求 SCRFD-10G", yunet: "仅使用 YuNet 主模型" })}
 ${select("mode", "默认检测模式", Object.fromEntries(Object.entries(modes).map(([k, v]) => [k, v[0]])))}
 ${select("device", "YuNet 计算设备", { auto: "自动 · OpenCL 不可用时使用 CPU", cpu: "仅 CPU" })}
 ${num("workers", "并发图片数", cfg.workers, 1, 8)}</div>
 <p>SCRFD-10G 使用 CPU。大图较多时建议设为 1–2 路并发。</p></div>
 <div class="panel"><h2>置信度阈值</h2>
 <div class="grid">${num("threshold", "直接保留", cfg.threshold, 0.01, 1, 0.01)}${num("review", "进入待确认", cfg.review, 0.01, 1, 0.01)}</div>
 <div class="help">调低待确认阈值可以减少漏筛，但需要审核更多图片。模型分数并不等于准确率。</div></div>
 <div class="line">${btn("恢复默认", "reset")}${btn("保存设置", "save", "primary")}</div>`;
}
async function render() {
  const rev = ++revision;
  const updated = await api("list");
  if (rev !== revision) return;
  jobs = updated;
  return paint();
}
function paintHome() {
  $("content").innerHTML = home();
  document.querySelector("#nav button").classList.add("current");
}
function refreshDevice() {
  const model = configuredModel();
  $("device").textContent = model + " · 本地推理";
  // A user can open a task while the model hash is still being checked.
  // Update just the labels so entered paths and mode choices survive.
  if ($("main-model")) $("main-model").textContent = model;
  if ($("worker-count")) $("worker-count").textContent = cfg.workers;
}
async function paint() {
  const rev = revision;
  if (!task()) current = jobs[0]?.id;
  $("title").textContent = nav[tab];
  refreshDevice();
  document.querySelectorAll("#nav button").forEach((b) => b.classList.toggle("current", b.dataset.v === tab));
  let html;
  if (!task() && ["scan", "review"].includes(tab))
    html = empty("还没有扫描任务", "先添加一个写真文件夹。", link("new", "新建任务", "primary"));
  else
    switch (tab) {
      case "home":
        html = home();
        break;
      case "new":
        html = newTask();
        break;
      case "scan":
        html = scan();
        break;
      case "history":
        html = `<div class="bar"><span class="muted">共 ${jobs.length} 个任务</span>${clearButton()}</div>${records()}`;
        break;
      case "restore":
        html = restore(await api("history"));
        break;
      case "models":
        html = modelPage();
        break;
      case "settings":
        html = settings();
        break;
      case "rename":
        html = rename();
        break;
      case "review": {
        chosen.clear();
        const result = await api("items", { task: current, status: kind, page });
        if (rev !== revision) return;
        if (page > 1 && !result.items.length) {
          page--;
          return render();
        }
        html = review(result);
        break;
      }
    }
  if (rev !== revision) return;
  visible.disconnect();
  thumbnails.length = 0;
  $("content").innerHTML = html;
  for (const img of document.querySelectorAll(".photo img")) visible.observe(img);
}
function go(key) {
  tab = key;
  page = 1;
  kind = "all";
  renameSource = "folder";
  window.scrollTo(0, 0);
  return render();
}
function filter(value) {
  tab = "review";
  page = 1;
  kind = value;
  return render();
}
function value(id) {
  const el = $(id);
  if (!el.value || !el.checkValidity()) throw new Error("请检查数字范围和精度");
  return Number(el.value);
}
async function prepare(action) {
  const p = { action, task: current };
  if (action === "rename") {
    p.folderMode = renameSource === "folder";
    if (p.folderMode) {
      p.folder = $("folder").value.trim();
      p.recursive = $("recursive").checked;
    } else p.task = Number($("renameJob").value);
    p.nickname = $("nickname").value;
    p.start = value("start");
    p.digits = value("digits");
  } else {
    p.dest = $("dest").value.trim();
    p.ids = chosen.size ? [...chosen] : null;
  }
  const plan = await api("prepare", p);
  dialog(
    actions[action] + "预览 · " + plan.count + " 张",
    `<p>${action === "rename" ? "仅更改文件名，跳过同名编号。" : "同名文件自动添加序号，不覆盖。"}${plan.count > 50 ? "仅展示前 50 项。" : ""}</p>
 <div class="examples">${plan.examples.map(([a, b]) => `<div>${esc(a)}<br><span class="green">→ ${esc(b)}</span></div>`).join("")}</div>
 <div class="line">${btn("取消", "close")}${btn("确认" + actions[action] + " " + plan.count + " 张", "commit", "primary", plan.token)}</div>`,
  );
}
async function monitor() {
  let op;
  do {
    op = await api("operation");
    if (op.state === "running") {
      dialog(
        op.label + "中…",
        `<progress ${op.count ? `value="${op.done + op.failed}" max="${op.count}"` : ""}></progress><div class="path">${esc(op.current)}</div><p>完成 ${op.done} 项，失败 ${op.failed} 项。请保持窗口打开。</p>`,
        false,
        true,
      );
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
  } while (op.state === "running");
  models = await api("models");
  await render();
  dialog(
    esc(op.label) + "结果",
    `<p>完成 ${op.done} 项，失败 ${op.failed} 项。</p>
 <div class="examples">${op.errors.map((e) => `<div class="warning">${esc(e)}</div>`).join("")}</div>
 <div class="line"><span class="muted">${op.label.includes("模型") ? "" : "任务记录保留扫描时的路径。整理后可重新扫描。"}</span>${btn("知道了", "close", "primary")}</div>`,
  );
}

async function handle(action, v) {
  switch (action) {
    case "go":
      return go(v);
    case "close":
      closeDialog();
      break;
    case "theme":
      cfg.dark = !cfg.dark;
      theme();
      await api("settings", { save: cfg });
      break;
    case "exit":
      if (!confirm("退出留颜？进行中的扫描将暂停，下次可继续。")) return;
      await api("exit");
      exiting = true;
      stream?.close();
      clearInterval(heartbeat);
      clearInterval(poll);
      document.body.innerHTML = '<div class="empty">已退出留颜，可以关闭窗口。</div>';
      window.close();
      break;
    case "pick": {
      const [id, kind] = v.split(":");
      const path = await api("pick", { kind });
      if (path && $(id))
        $(id).value = kind === "multi" ? [...new Set([...lines($(id).value), path])].join("\n") : path;
      break;
    }
    case "mode":
      mode = v;
      document
        .querySelectorAll(".modes button")
        .forEach((b) => b.classList.toggle("active", b.dataset.v === v));
      $("custom").hidden = v !== "custom";
      break;
    case "start": {
      const options = { mode };
      for (const k of ["workers", "threshold", "review", "engine", "device"]) options[k] = cfg[k];
      if (mode === "custom")
        for (const k of ["scales", "rotate", "tiles", "auxiliary"]) options[k] = $(k).checked;
      current = await api("create", {
        roots: lines($("roots").value),
        excludes: lines($("excludes").value),
        options,
      });
      return go("scan");
    }
    case "deleteTask": {
      const j = jobs.find((entry) => entry.id === +v);
      if (!j) return render();
      dialog(
        j.state === "paused" ? "删除已暂停的任务？" : "删除这条记录？",
        `<p class="path">${jobTitle(j)} · ${esc(j.created)}</p>
         <p>将移除本次扫描进度、检测结果和人工标记，无法恢复。原图和文件恢复记录会保留。</p>
         <div class="line section">${btn("取消", "close")}${btn("确认删除", "confirmDelete", "danger", j.id)}</div>`,
      );
      break;
    }
    case "clearHistory":
      dialog(
        "清除任务记录？",
        `<p>将清除工作台和历史任务中所有已完成、已停止和异常任务的记录及审核结果，无法恢复。</p>
         <p>正在扫描和已暂停的任务、原图、文件恢复记录会保留。</p>
         <div class="line section">${btn("取消", "close")}${btn("确认清除", "confirmClear", "danger")}</div>`,
      );
      break;
    case "confirmClear":
    case "confirmDelete": {
      const all = action === "confirmClear";
      const result = await api(all ? "clearHistory" : "deleteTask", all ? {} : { task: +v });
      closeDialog();
      chosen.clear();
      images = [];
      toast(all ? "已清除 " + result.removed + " 条任务记录" : "任务记录已删除，原图已保留");
      return tab === "scan" ? go("history") : render();
    }
    case "control":
      await api("control", { task: current, action: v });
      return render();
    case "task":
      current = +v;
      return go("scan");
    case "results":
      current = +v;
      return go("review");
    case "filter":
      return filter(v);
    case "export": {
      const path = await api("export", { task: +v });
      if (path) toast("报告已保存至 " + path);
      break;
    }
    case "page":
      page = +v;
      window.scrollTo(0, 0);
      return render();
    case "preview":
      preview(+v);
      break;
    case "invert":
    case "all":
      for (const i of images)
        if (chosen.has(i.id) && action === "invert") chosen.delete(i.id);
        else chosen.add(i.id);
      updateSelection();
      break;
    case "mark":
    case "retry": {
      const ids = previewId ? [previewId] : [...chosen];
      if (!ids.length) throw new Error("请先勾选图片");
      await api(action === "mark" ? "review" : "retry", { task: current, ids, status: v });
      closeDialog();
      if (action === "retry") return go("scan");
      toast(v === "face" ? "已标为保留" : "已标为未检出，原文件未移动");
      return render();
    }
    case "sort":
      dialog(
        "整理未检出图片",
        `<p>范围：${chosen.size ? "仅勾选的 " + chosen.size : "全部 " + task().none} 张。仅处理未检出分类，请先核实没有误判。</p><div class="section">${field("dest", "选择扫描目录之外的目标文件夹")}</div><div class="row">${btn("预览复制", "plan", "primary", "copy")}${btn("预览移动", "plan", "", "move")}</div>`,
      );
      break;
    case "renameTask":
      tab = "rename";
      renameSource = "task";
      return render();
    case "source":
      renameSource = v;
      return render();
    case "plan":
      return prepare(v);
    case "commit":
      await api("commit", { token: v });
      return monitor();
    case "undo":
      if (!confirm("确认撤销这一批？移动与重命名将恢复原路径，复制的副本仅在原件校验一致时移除。")) return;
      await api("undo", { batch: v });
      return monitor();
    case "save":
    case "reset": {
      const next = { ...defaults };
      if (action === "save") {
        Object.assign(next, {
          dark: cfg.dark,
          workers: value("workers"),
          threshold: value("threshold"),
          review: value("review"),
        });
        for (const k of ["engine", "device", "mode"]) next[k] = $(k).value;
        if (next.review > next.threshold) throw new Error("待确认阈值不能高于直接保留阈值");
      }
      cfg = await api("settings", { save: next });
      theme();
      toast("设置已保存，新任务将使用这些参数");
      return render();
    }
    case "download":
    case "import": {
      const authorized = $("authorized")?.checked ?? false;
      if (v === "scrfd" && !authorized) throw new Error("请先阅读授权说明并确认具备使用权限");
      const download = action === "download",
        path = download ? "" : await api("pick", { kind: "model" });
      if (!download && !path) return;
      await api("model", { engine: v, download, authorized, path });
      if (download) return monitor();
      models = await api("models");
      toast("模型校验通过，已安装");
      return render();
    }
  }
}
document.addEventListener("click", async (e) => {
  const button = e.target.closest("button[data-do]");
  if (!button || button.disabled) return;
  button.disabled = true;
  try {
    await handle(button.dataset.do, button.dataset.v);
  } catch (err) {
    toast(err.message);
  } finally {
    button.disabled = false;
  }
});
document.addEventListener("change", (e) => {
  const el = e.target;
  if (el.id === "chooseTask") {
    current = Number(el.value);
    go("review").catch((err) => toast(err.message));
  }
  if (el.dataset.id) {
    const id = Number(el.dataset.id);
    if (el.checked) chosen.add(id);
    else chosen.delete(id);
    updateSelection();
  }
});
document.addEventListener("input", () => {
  if ($("example")) {
    const nick = $("nickname").value.trim() || "小鹿";
    $("example").textContent =
      "文件名示例　" +
      nick +
      "_" +
      $("start").value.padStart(Math.min(12, Number($("digits").value)), "0") +
      ".jpg";
  }
});
$("dialog").addEventListener("cancel", (e) => {
  if ($("dialog").dataset.locked === "true") e.preventDefault();
  else closeDialog();
});
document.addEventListener("keydown", (e) => {
  if (
    e.repeat ||
    e.ctrlKey ||
    e.metaKey ||
    e.altKey ||
    tab !== "review" ||
    ($("dialog").open && !previewId) ||
    e.target.matches("input:not([type=checkbox]),textarea,select")
  )
    return;
  const k = e.key.toLowerCase();
  if (previewId && ["arrowleft", "arrowright"].includes(k)) {
    const item = images[images.findIndex((i) => i.id === previewId) + (k === "arrowleft" ? -1 : 1)];
    if (item) preview(item.id);
  }
  if (["k", "x"].includes(k)) handle("mark", k === "k" ? "face" : "none").catch((err) => toast(err.message));
});
let heartbeat, poll, stream, exiting = false;
let missed = 0, checking = false, polling = false, lastContact = 0;
function watchWindow() {
  if (exiting || !window.EventSource) return;
  stream?.close();
  stream = new EventSource("/" + token + "/events");
  stream.onerror = () => {
    lastContact = 0;
    checkService();
  };
  stream.onmessage = stream.onopen = () => {
    lastContact = Date.now();
    missed = 0;
    $("connection").hidden = true;
  };
}
async function checkService() {
  if (desktop || exiting || checking || Date.now() - lastContact < 3000) return;
  checking = true;
  try {
    await api("ping");
    missed = 0;
    $("connection").hidden = true;
    if (stream && stream.readyState === EventSource.CLOSED) watchWindow();
  } catch {
    if (!exiting && ++missed >= 2) $("connection").hidden = false;
  } finally {
    checking = false;
  }
}
window.addEventListener("pagehide", () => {
  if (desktop || exiting) return;
  stream?.close();
  clearInterval(heartbeat);
  clearInterval(poll);
  fetch("/detach", {
    method: "POST", keepalive: true, headers: { "X-Session": token }, body: "{}",
  }).catch(() => {});
});
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) checkService();
});
async function init() {
  $("nav").innerHTML = Object.keys(nav)
    .map(
      (key, i) =>
        (i === 5 ? "<small>资料库</small>" : i === 7 ? "<small>偏好</small>" : "") +
        `<button data-do="go" data-v="${key}" title="${nav[key]}">${icon(key)}<span class="navtext">${nav[key]}</span></button>`,
    )
    .join("");
  $("quit").innerHTML = icon("exit") + "退出程序";
  $("private").insertAdjacentHTML("afterbegin", icon("shield"));
  theme();
  paintHome();
  $("startup").hidden = true;
  if (!desktop) {
    watchWindow();
    heartbeat = setInterval(checkService, 2000);
  }
  poll = setInterval(() => {
    if (
      !exiting && !polling && ["home", "history", "scan"].includes(tab) &&
      !$("dialog").open &&
      jobs.some((j) => ["indexing", "running"].includes(j.state))
    ) {
      polling = true;
      render().catch(() => checkService()).finally(() => { polling = false; });
    }
  }, 1100);
  // Settings, model status and task history are independent. An unavailable
  // service must not prevent the user from seeing navigation or the workspace.
  const local = async (label, fn) => {
    try {
      await fn();
    } catch (error) {
      startupError(label + "：" + error.message);
    }
  };
  await Promise.all([
    local("读取设置失败", async () => {
      cfg = { ...defaults, ...(await api("settings")) };
      theme();
      refreshDevice();
    }),
    local("检查模型失败", async () => {
      models = await api("models");
      refreshDevice();
      if (tab === "models") await paint();
    }),
    local("加载任务失败", () => render()),
    local("读取操作状态失败", async () => {
      if ((await api("operation")).state === "running") await monitor();
    }),
  ]);
}
function startupError(message) {
  $("startup-title").textContent = "部分功能未能启动";
  $("startup-info").textContent = message;
  $("startup").hidden = false;
}
init().catch((error) => startupError(error.message));
