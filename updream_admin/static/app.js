/* UPdream 网关控制台前端：原生 JS，无外部依赖 */

const $ = (sel, root = document) => (root || document).querySelector(sel);
const $$ = (sel, root = document) => Array.from((root || document).querySelectorAll(sel));

const state = {
  route: "overview",
  health: null,
  overview: null,
  snapshot: null,
  ports: null,
  workflows: null,
  templates: null,
  diagnostics: null,
  diagChat: [],
  diagChatBusy: false,
  diagChatLogs: true,
  cliProbeBusy: false,
  cliTab: "available",
  cliCollapsed: {},
  cliSearch: {},
  templateKind: "prompt",
  consoleTarget: "",
  consoleLines: 300,
  consoleTimer: null,
  tasksTimer: null,
  tasksData: null,
  tasksSource: "all",
  tasksStatus: "all",
  tasksSelected: "",
  tasksVisible: [],
  tasksPreviewIndex: 0,
  loading: {},
};

const ROUTES = {
  bases: {
    title: "运行状态",
    sub: "ComfyUI、LLM 与 RunningHub 的运行状态与配置；所有校验和生成都依赖这里",
  },
  longvideo: {
    title: "长视频任务",
    sub: "选择业务端口提交生成任务，查看实时队列与结果",
  },
  workflows: {
    title: "ComfyUI 工作流库",
    sub: "本地 ComfyUI 工作流的解析结果、文件与绑定关系；右侧直接导入新工作流",
  },
  "rh-workflows": {
    title: "RunningHub 工作流库",
    sub: "云端 RunningHub 工作流与云端工作流 ID 管理",
  },
  cli: {
    title: "CLI 库",
    sub: "按平台管理 CLI 模型：UPdream / 即梦 / RunningHub 自动探测",
  },
  backup: {
    title: "备份迁移",
    sub: "整包导出导入生成资源，或按工作流单独分享参数链路；先预览，再执行",
  },
  ports: {
    title: "端口管理",
    sub: "管理视频与图片生成入口，以及每个端口绑定的工作流、协议和启停状态",
  },
  chain: {
    title: "参数链路",
    sub: "一个端口一行：UPdream 参数 → 处理节点 → ComfyUI 字段 / CLI 参数",
  },
  mapping: {
    title: "参数链路",
    sub: "传入、处理、传出已合并到同一页",
  },
  pipelines: {
    title: "参数链路",
    sub: "传入、处理、传出已合并到同一页",
  },
  flow: {
    title: "执行流程",
    sub: "客户端 → api 端口 → UpComfyUI（内置前/后处理）→ ComfyUI / RunningHub 工作流；端口绑定与执行记录集中在此",
  },
  "updream-models": {
    title: "参数链路",
    sub: "传入、处理、传出已合并到同一页",
  },
  "ports-upscale": {
    title: "设置",
    sub: "配置超分与插帧模型、参数与云端工作流 ID",
  },
  prompts: {
    title: "提示词管理",
    sub: "视频、图片与长视频提示词模板；每个模板可单独指定 LLM",
  },
  "prompts-longvideo": {
    title: "提示词管理",
    sub: "维护长视频拆段规则，并为每条规则单独指定 LLM",
  },
  "prompts-video": {
    title: "提示词管理",
    sub: "维护视频提示词模板，并为每个模板单独指定 LLM",
  },
  "prompts-image": {
    title: "提示词管理",
    sub: "维护图片提示词模板，并为每个模板单独指定 LLM",
  },
  settings: {
    title: "设置",
    sub: "超分模型与参数、云端超分工作流 ID",
  },
  help: {
    title: "帮助",
    sub: "整体运行流程与调试参考",
  },
  diagnostics: {
    title: "诊断",
    sub: "底座连通性、配置校验与 AI 诊断助手",
  },
  p2p: {
    title: "算力共享",
    sub: "公益性 P2P 互助：默认局域网直连，可选公共 MQTT 或 HTTP 登记；无计费、无加密",
  },
  tasks: {
    title: "任务队列",
    sub: "所有入口的生成任务：输入参考图、提示词与输出结果；图片只加载分级缩略图，点击查看原图",
  },
  consoles: {
    title: "控制台",
    sub: "查看 ComfyUI 与各业务端口的实时运行日志",
  },
};

// 端口「传入api参数类型」与传入管理只展示当前接入的 UPdream 模型
const UPDREAM_MODEL_KEYS = {
  video: ["sed2-5", "sed2"],
  image: ["gpt-image-2"],
};
const keepUpdreamModel = (model) =>
  (UPDREAM_MODEL_KEYS[(model && model.type) || "video"] || []).includes(model && model.key);

/* ---------------- 基础工具 ---------------- */

function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function readLlmModelMemory(key) {
  try {
    return JSON.parse(localStorage.getItem(key) || "{}") || {};
  } catch (err) {
    return {};
  }
}

function rememberLlmModel(key, endpointId, model) {
  if (!endpointId) return;
  const map = readLlmModelMemory(key);
  if (model) map[endpointId] = model;
  else delete map[endpointId];
  localStorage.setItem(key, JSON.stringify(map));
}

function fmtBytes(size) {
  const n = Number(size || 0);
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  return (n / 1024 / 1024).toFixed(1) + " MB";
}

function fmtTime(value) {
  if (!value) return "-";
  return String(value).replace("T", " ").replace(/\+\d\d:\d\d$/, "");
}

function badge(text, cls) {
  return `<span class="badge ${cls || ""}">${esc(text)}</span>`;
}

// 统一的概览统计卡（沿用诊断页样式）；value / desc / meta 允许传 HTML 片段
function overviewTiles(items) {
  const tiles = (items || []).map((tile) => `
    <div class="diag-tile ${tile.tone || ""}">
      <div class="diag-tile-head"><span class="diag-tile-name">${esc(tile.name)}</span>${tile.badge || ""}</div>
      <div class="diag-tile-value">${tile.value == null ? "-" : tile.value}</div>
      <div class="diag-tile-desc">${tile.desc || ""}</div>
      <div class="diag-tile-meta">${tile.meta || ""}</div>
    </div>`).join("");
  return `<div class="diag-overview">${tiles}</div>`;
}

// 统一的区块标题 + 功能说明
function sectionHead(title, desc) {
  return `<div class="section-title">${esc(title)} <span class="line"></span></div>
    ${desc ? `<div class="diag-section-desc">${desc}</div>` : ""}`;
}

function typeBadge(type) {
  if (type === "other") return badge("其他", "off");
  return badge(type === "image" ? "图片" : "视频", type === "image" ? "info" : "");
}

const GEN_TYPE_RE = /文生图|图生图|图片编辑|重绘|文生视频|图生视频|视频编辑|首尾帧/;

function workflowTypeText(wf) {
  const typeText = wf.generate_type || "";
  if (!typeText || GEN_TYPE_RE.test(wf.name || "")) return "";
  return typeText;
}

function sourceBadge(source) {
  const map = { comfyui: "local", runninghub: "cloud", updream_cli: "cli" };
  const label = { comfyui: "ComfyUI", runninghub: "RunningHub", updream_cli: "CLI" };
  return badge(label[source] || source || "未知", map[source] || "");
}




function shortJson(obj) {
  try {
    const text = JSON.stringify(obj, null, 2);
    return text.length > 1800 ? text.slice(0, 1800) + "\n…" : text;
  } catch (err) {
    return String(obj);
  }
}

async function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}) } };
  if (opts.body && typeof opts.body !== "string") {
    opts.body = JSON.stringify(opts.body);
    opts.headers["Content-Type"] = "application/json";
  }
  const res = await fetch("/api/v2" + path, opts);
  let data = null;
  try {
    data = await res.json();
  } catch (err) {
    data = { ok: false, error: "服务器返回非 JSON 内容（HTTP " + res.status + "）" };
  }
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || data.hint || ("HTTP " + res.status));
  }
  return data;
}

function downloadJson(data, filename) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}


function updreamPortConfigText(port, isLocal) {
  const type = port.type || "video";
  const isVideo = type === "video";
  const portId = String(port.id || "").trim();
  const name = (port.label || "").trim() || `端口 ${portId}`;
  const baseUrl = `http://127.0.0.1:${portId}`;
  const protocolType = isVideo ? "Seedance(火山方舟)" : "OpenAI Images API";
  const generateType = isVideo ? "video" : "image";
  const modelName = isVideo ? "Seedance 2.5" : "GPT Image 2";
  const endpointId = isVideo ? "sed2" : "";
  const keyHint = isLocal ? "本地工作流，可留空" : "填入对应平台的 key";
  const fields = [
    ["配置名称", name, ""],
    ["协议类型", protocolType, ""],
    ["生成类型", generateType, ""],
    ["api-key", "", keyHint],
    ["API地址", baseUrl, ""],
    ["模型", modelName, ""],
    ["Endpoint ID", endpointId, isVideo ? "" : "留空"],
  ];
  return fields.map(([label, value, placeholder]) =>
    `${label}: ${value || placeholder || "（留空）"}`).join("\n");
}

function toast(message, type = "ok") {
  const root = $("#toast-root");
  const node = document.createElement("div");
  node.className = "toast " + type;
  node.textContent = message;
  root.appendChild(node);
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transform = "translateY(4px)";
    node.style.transition = "opacity .2s, transform .2s";
    setTimeout(() => node.remove(), 220);
  }, 3200);
}

function setHealth(ok, text) {
  const dot = $("#health-dot");
  dot.className = "status-dot " + (ok ? "ok" : "err");
  $("#health-text").textContent = text;
}

const THEME_KEY = "updream.theme";

function applyTheme(theme) {
  const dark = theme === "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  localStorage.setItem(THEME_KEY, dark ? "dark" : "light");
  const label = $("#theme-label");
  if (label) label.textContent = dark ? "浅色主题" : "暗色主题";
}

function initTheme() {
  applyTheme(localStorage.getItem(THEME_KEY) === "dark" ? "dark" : "light");
}

function loadingHtml(text = "加载中…") {
  return `<div class="loading">${esc(text)}</div>`;
}

function errorHtml(message) {
  return `<div class="error-box">${esc(message)}</div>`;
}

let modalOnClose = null;

function openModal({ title, body, footer = "", wide = false, center = false, compact = false, onClose = null }) {
  const root = $("#modal-root");
  modalOnClose = typeof onClose === "function" ? onClose : null;
  root.innerHTML = `
    <div class="modal-backdrop ${center ? "center" : ""}" data-close="1">
      <div class="modal ${wide ? "wide" : ""}${compact ? " sm" : ""}" role="dialog" aria-modal="true">
        <div class="modal-head">
          <div class="modal-title">${esc(title)}</div>
          <button class="icon-btn" data-close="1" aria-label="关闭">×</button>
        </div>
        <div class="modal-body">${body}</div>
        ${footer ? `<div class="modal-foot">${footer}</div>` : ""}
      </div>
    </div>`;
  const backdrop = $(".modal-backdrop", root);
  backdrop.addEventListener("click", (event) => {
    if (event.target.dataset.close) closeModal();
  });
  return $(".modal", root);
}

function closeModal() {
  const callback = modalOnClose;
  modalOnClose = null;
  $("#modal-root").innerHTML = "";
  if (callback) callback();
}

function uiConfirm(message, options = {}) {
  const title = options.title || "请确认";
  const okText = options.okText || "确定";
  const cancelText = options.cancelText || "取消";
  const tone = options.tone === "primary" ? "primary" : "danger";
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      resolve(value);
    };
    const modal = openModal({
      title,
      center: true,
      compact: true,
      onClose: () => finish(false),
      body: `<div class="small" style="white-space:pre-wrap;line-height:1.75">${esc(message)}</div>`,
      footer: `<button class="btn ghost" data-ui-cancel="1" type="button">${esc(cancelText)}</button>
        <button class="btn ${tone}" data-ui-ok="1" type="button">${esc(okText)}</button>`,
    });
    $("[data-ui-cancel]", modal).addEventListener("click", () => {
      finish(false);
      closeModal();
    });
    $("[data-ui-ok]", modal).addEventListener("click", () => {
      finish(true);
      closeModal();
    });
  });
}

/* ---------------- 路由 ---------------- */

function defaultRoute() {
  const fallback = (document.body.dataset.defaultRoute || "bases").trim();
  return ROUTES[fallback] ? fallback : "bases";
}

function routeParts() {
  const raw = (location.hash || "").replace(/^#\/?/, "");
  const clean = raw.split("?")[0].replace(/\/+$/, "");
  return clean ? clean.split("/") : [];
}

function currentRoute() {
  const parts = routeParts();
  if (!parts.length) return defaultRoute();
  if ((parts[0] === "mapping" || parts[0] === "chain") && parts[1]) return parts[0];
  return ROUTES[parts[0]] ? parts[0] : defaultRoute();
}

function currentRouteParam() {
  const parts = routeParts();
  return (parts[0] === "mapping" || parts[0] === "chain")
    ? decodeURIComponent(parts[1] || "") : "";
}

async function navigate() {
  if (state.consoleTimer) {
    clearInterval(state.consoleTimer);
    state.consoleTimer = null;
  }
  if (state.longVideoTimer) {
    clearInterval(state.longVideoTimer);
    state.longVideoTimer = null;
  }
  if (state.portStateTimer) {
    clearInterval(state.portStateTimer);
    state.portStateTimer = null;
  }
  if (state.p2pTimer) {
    clearInterval(state.p2pTimer);
    state.p2pTimer = null;
  }
  if (state.tasksTimer) {
    clearInterval(state.tasksTimer);
    state.tasksTimer = null;
  }
  let route = currentRoute();
  // 三个旧页面已合并：统一跳到参数链路，保留端口号
  if (route === "updream-models" || route === "pipelines" || route === "mapping" || route === "flow") {
    const keep = route === "mapping" ? currentRouteParam() : "";
    location.replace("#/chain" + (keep ? "/" + encodeURIComponent(keep) : ""));
    return;
  }
  if (["prompts", "prompts-video", "prompts-image", "settings", "ports-upscale", "workflows", "rh-workflows", "cli"].includes(route)) {
    const pane = ["workflows", "rh-workflows", "cli"].includes(route) ? "models"
      : (["prompts", "prompts-video", "prompts-image"].includes(route) ? "prompts" : "settings");
    try { sessionStorage.setItem("updream.chainPane", pane); } catch (err) { /* 无痕模式忽略 */ }
    location.replace("#/chain");
    return;
  }
  state.route = route;
  const meta = ROUTES[route];
  $("#page-title").textContent = meta.title;
  $("#page-sub").textContent = meta.sub;
  $$(".nav-item").forEach((node) => {
    node.classList.toggle("active", node.dataset.route === route);
  });
  const view = $("#view");
  view.innerHTML = loadingHtml();
  try {
    if (route === "bases") await renderBases(view);
    else if (route === "longvideo") await renderLongVideo(view);
    else if (route === "backup") await renderBackup(view);
    else if (route === "ports") await renderPorts(view, "ports");
    else if (route === "chain") await renderChain(view, currentRouteParam());
    else if (route === "help") renderHelp(view);
    else if (route === "diagnostics") await renderDiagnostics(view);
    else if (route === "consoles") await renderConsoles(view);
    else if (route === "p2p") await renderP2p(view);
    else if (route === "tasks") await renderTasks(view);
  } catch (err) {
    view.innerHTML = errorHtml(err.message || String(err));
  }
}

window.addEventListener("hashchange", navigate);

// 侧边导航：点击切换 hash 路由（此前只更新高亮、未绑定点击）
$("#nav").addEventListener("click", (event) => {
  const btn = event.target.closest(".nav-item");
  if (!btn || !btn.dataset.route) return;
  const target = "#/" + btn.dataset.route;
  if (location.hash === target) return;
  location.hash = target;
});

/* ---------------- 路由跳转辅助 ---------------- */

/* ---------------- 端口管理 ---------------- */

function nextPortId(existing) {
  const used = new Set((existing || []).map((p) => String(p.id)));
  for (const id of ["8008", "8012", "8014", "8016", "8020", "8022", "8024"]) {
    if (!used.has(id)) return id;
  }
  for (let n = 8200; n < 9000; n += 1) {
    if (!used.has(String(n))) return String(n);
  }
  return "8200";
}


/* ---------------- 端口管理（端口 / 超分插帧） ---------------- */

let portsPanelSeq = 0;

async function renderPorts(view, tab = "ports") {
  view.innerHTML = `<div class="tpl-shell"><div id="ports-panel">${loadingHtml()}</div></div>`;
  await renderPortsPanel(view, tab);
}

// 只切换面板内容，不重建导航；保留滚动位置与面板高度，避免闪烁和跳回顶部
async function renderPortsPanel(view, tab = "ports") {
  const panel = $("#ports-panel", view);
  if (!panel) return;
  const nextTab = tab === "upscale" ? "upscale" : "ports";
  const seq = ++portsPanelSeq;
  const scrollY = window.scrollY;
  const prevHeight = panel.offsetHeight;
  if (prevHeight) panel.style.minHeight = prevHeight + "px";
  try {
    if (nextTab === "ports") {
      await renderPortsBody(panel);
    } else {
      await renderSettings(panel, true);
    }
  } catch (err) {
    panel.innerHTML = errorHtml(err.message);
  } finally {
    if (seq === portsPanelSeq) {
      panel.style.minHeight = "";
      const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
      window.scrollTo(0, Math.min(scrollY, maxScroll));
    }
  }
}

/* ---------------- 端口表：手动拖动列宽 ---------------- */

const PORT_COL_STORAGE = "updream.portCols.v2";
const PORT_COL_PX_STORAGE = "updream.portColsPx.v2";
const PORT_COL_MIN = [120, 78, 150, 92, 150, 96, 96, 96, 118, 30, 153];
const PORT_COL_FIXED = [156, 230, 430, 136, 401, 118, 148, 136, 453, 65, 153];
const PORT_FIXED_TOTAL = PORT_COL_FIXED.reduce((sum, value) => sum + value, 0);

// 端口工作流的参数处理概览：返回启用的处理槽位数与启用动作数（与参数链路 02 站同口径）
function pipelineParamOpsInfo(doc, portId) {
  const id = ((doc && doc.bindings) || {})[String(portId)] || "";
  const pipe = ((doc && doc.pipelines) || []).find((item) => item.id === id) || null;
  if (!pipe) return { slots: 0, ops: 0, pipeline: null };
  const step = (pipe.steps || []).find(
    (item) => item.type === "process.param_rules" && item.enabled !== false);
  const list = (step && step.params && step.params.rules) || [];
  let slots = 0;
  let ops = 0;
  list.forEach((rule) => {
    if (!rule || rule.enabled === false) return;
    const count = (rule.ops || []).filter((op) => op && op.enabled !== false).length;
    if (count) { slots += 1; ops += count; }
  });
  return { slots, ops, pipeline: pipe };
}

const CHAIN_FILTERS = [
  ["ops", "有处理动作"], ["active", "本端口相关"], ["all", "全部参数项"],
  ["unlinked", "未接模型参数"], ["issues", "只看问题"], ["reserved", "预留参数项"],
];

function portSavedFractions(count) {
  try {
    let saved = JSON.parse(localStorage.getItem(PORT_COL_STORAGE) || "null");
    if (Array.isArray(saved) && saved.length === count + 1) saved = saved.slice(1);
    return Array.isArray(saved) && saved.length === count ? saved : null;
  } catch (err) { return null; }
}

function portSavedPixels(count) {
  try {
    const saved = JSON.parse(localStorage.getItem(PORT_COL_PX_STORAGE) || "null");
    return Array.isArray(saved) && saved.length === count ? saved.map(Number) : null;
  } catch (err) { return null; }
}

function savePortPixelWidths(widths) {
  try { localStorage.setItem(PORT_COL_PX_STORAGE, JSON.stringify(widths.map((value) => Math.round(value)))); } catch (err) { /* 忽略 */ }
}

function applyPortColumnWidths(table) {
  const cols = Array.from(table.querySelectorAll("colgroup col"));
  if (!cols.length) return;
  const page = table.closest(".ports-page");
  table.classList.add("no-stretch");
  if (page) page.classList.add("fixed-width");
  const count = cols.length;
  let widths = portSavedPixels(count);
  if (!widths) {
    const fractions = portSavedFractions(count);
    widths = fractions
      ? fractions.map((value) => Math.max(30, Math.round((Number(value) || 0) * PORT_FIXED_TOTAL)))
      : PORT_COL_FIXED.slice();
  }
  widths = widths.map((value) => Math.max(30, Number(value) || 0));
  let total = Math.round(widths.reduce((sum, value) => sum + value, 0));
  const writeFixed = () => {
    cols.forEach((col, index) => { col.style.width = widths[index] + "px"; });
    table.style.width = total + "px";
    table.style.minWidth = total + "px";
    if (page) page.style.width = (total + 6) + "px";
  };
  writeFixed();
  const wrap = table.closest(".table-wrap");
  if (wrap) {
    const overflow = wrap.scrollWidth - wrap.clientWidth;
    if (overflow > 0 && overflow <= 4) {
      let widest = 0;
      widths.forEach((value, index) => { if (value > widths[widest]) widest = index; });
      widths[widest] = Math.max(30, widths[widest] - overflow);
      total = Math.round(widths.reduce((sum, value) => sum + value, 0));
      writeFixed();
    }
  }
}

function startPortColumnDrag(event, table, index) {
  if (event.button !== 0) return;
  const headRow = table.tHead && table.tHead.rows[0];
  if (!headRow) return;
  const cells = Array.from(headRow.cells);
  const cols = Array.from(table.querySelectorAll("colgroup col"));
  if (!table.getBoundingClientRect().width) return;
  const widths = cells.map((cell) => cell.getBoundingClientRect().width);
  const startLeft = widths[index];
  const minLeft = PORT_COL_MIN[index] || 40;
  if (startLeft < minLeft) return;
  event.preventDefault();
  const startX = event.clientX;
  let moved = false;
  const applyWidth = (left) => {
    cols[index].style.width = Math.round(left) + "px";
    const nextWidths = widths.slice();
    nextWidths[index] = Math.round(left);
    const total = Math.round(nextWidths.reduce((sum, value) => sum + value, 0));
    table.style.width = total + "px";
    table.style.minWidth = total + "px";
    const card = table.closest(".ports-page");
    if (card) card.style.width = (total + 6) + "px";
  };
  const onMove = (moveEvent) => {
    moved = true;
    const delta = moveEvent.clientX - startX;
    applyWidth(Math.max(minLeft, startLeft + delta));
  };
  const onUp = () => {
    document.removeEventListener("mousemove", onMove);
    document.removeEventListener("mouseup", onUp);
    document.body.classList.remove("col-resizing");
    if (!moved) return;
    const pxWidths = cols.map((col) => parseFloat(col.style.width) || 0);
    const totalPx = Math.round(pxWidths.reduce((sum, value) => sum + value, 0));
    savePortPixelWidths(pxWidths);
    const total = pxWidths.reduce((sum, value) => sum + value, 0);
    if (total > 0) {
      try {
        localStorage.setItem(PORT_COL_STORAGE, JSON.stringify(pxWidths.map((value) => value / total)));
      } catch (err) { /* 存储失败时只影响本次 */ }
    }
    table.style.width = totalPx + "px";
    table.style.minWidth = totalPx + "px";
    const card = table.closest(".ports-page");
    if (card) card.style.width = (totalPx + 6) + "px";
  };
  document.body.classList.add("col-resizing");
  document.addEventListener("mousemove", onMove);
  document.addEventListener("mouseup", onUp);
}

function initPortColumns(view) {
  const table = view.querySelector(".port-table");
  if (!table || !table.tHead) return;
  const cols = table.querySelectorAll("colgroup col");
  applyPortColumnWidths(table);
  Array.from(table.tHead.rows[0].cells).forEach((cell, index) => {
    if (cell.querySelector(".col-resizer")) return;
    cell.classList.add("col-resizable");
    const grip = document.createElement("span");
    grip.className = "col-resizer";
    grip.title = "拖动调整列宽；双击恢复默认";
    grip.addEventListener("mousedown", (event) => startPortColumnDrag(event, table, index));
    grip.addEventListener("dblclick", () => {
      try { localStorage.removeItem(PORT_COL_STORAGE); localStorage.removeItem(PORT_COL_PX_STORAGE); } catch (err) { /* 忽略 */ }
      table.querySelectorAll("colgroup col").forEach((col) => col.style.removeProperty("width"));
      applyPortColumnWidths(table);
    });
    cell.appendChild(grip);
  });
}

async function renderPrompts(view, category) {
  const nextCategory = PROMPT_CATEGORIES[category] ? category : "video";
  if (state.promptCategory !== nextCategory) {
    state.promptCategory = nextCategory;
    state.promptTemplateId = "";
  }
  state.promptTemplateId = state.promptTemplateId || "";
  view.innerHTML = loadingHtml();
  try {
    const [data, endpoints] = await Promise.all([
      api("/templates"),
      loadLlmEndpoints().catch(() => []),
    ]);
    view.innerHTML = `<div id="prompts-body"></div>`;
    await renderTemplates($("#prompts-body", view), { data, endpoints, category: nextCategory });
  } catch (err) {
    view.innerHTML = errorHtml(err.message || String(err));
  }
}

// 工作流 / CLI 下拉选项（端口管理与 03 生成页共用）
function buildWorkflowOptions(options, cliModels, type, current, onlyKind) {
  const parts = ['<option value="">请选择工作流 / CLI</option>'];
  const seen = new Set();
  const platformNames = {};
  for (const platform of (options.cli_platforms || [])) platformNames[platform.id] = platform.name;
  const groups = [
    ["local", "本地 ComfyUI", "comfyui", "本地"],
    ["cloud", "云端 RunningHub", "runninghub", "云端"],
  ];
  for (const [kind, groupLabel, backend, tag] of groups) {
    if (onlyKind && kind !== onlyKind) continue;
    const items = (options.workflows || []).filter(
      (wf) => wf.backend === backend && wf.type === type);
    if (items.length) {
      parts.push(`<optgroup label="${groupLabel}">${items.map((wf) => {
        const value = `${kind}:${wf.id}`;
        seen.add(value);
        return `<option value="${esc(value)}" data-wf-type="${esc(type)}" ${value === current ? "selected" : ""}>【${tag}】${esc(wf.name || wf.id)}</option>`;
      }).join("")}</optgroup>`);
    }
    if (kind === "local" && type === "video") {
      const features = (options.workflows || []).filter(
        (wf) => wf.backend === "comfyui" && wf.type === "other");
      if (features.length) {
        parts.push(`<optgroup label="功能">${features.map((wf) => {
          const value = `local:${wf.id}`;
          seen.add(value);
          return `<option value="${value}" data-wf-type="other" ${value === current ? "selected" : ""}>【功能】${esc(wf.name || wf.id)}</option>`;
        }).join("")}</optgroup>`);
      }
    }
  }
  const usableCli = (cliModels || []).filter(
    (model) => model.type === type && model.usable === true && model.enabled !== false);
  if (usableCli.length && (!onlyKind || onlyKind === "cli")) {
    parts.push(`<optgroup label="CLI 模型">${usableCli.map((model) => {
      const value = `cli:${model.key}`;
      seen.add(value);
      const platform = platformNames[model.platform || "updream"] || "UPdream";
      return `<option value="${esc(value)}" data-wf-type="${esc(type)}" ${value === current ? "selected" : ""}>【CLI】${esc(platform)} · ${esc(model.label || model.key)}</option>`;
    }).join("")}</optgroup>`);
  }
  if (current && !seen.has(current)) {
    const separator = current.indexOf(":");
    const kind = current.slice(0, separator);
    const workflowId = current.slice(separator + 1);
    const backend = kind === "local" ? "comfyui"
      : (kind === "cloud" ? "runninghub" : (kind === "tela" ? "updream_cli" : ""));
    const valid = kind === "cli"
      ? (cliModels || []).some((model) =>
        model.key === workflowId && model.type === type && model.usable === true)
      : (options.workflows || []).some((wf) =>
        String(wf.id) === workflowId && wf.backend === backend
        && (kind !== "tela" || wf.tela)
        && (wf.type === type || (type === "video" && wf.type === "other")));
    if (valid) {
      parts.push(`<option value="${esc(current)}" data-wf-type="${esc(type)}" selected>当前配置（${esc(current)}）</option>`);
    }
  }
  return parts.join("");
}

async function renderPortsBody(view) {
  const data = await api("/ports");
  state.ports = data;
  let portPipelines = { pipelines: [], bindings: {} };
  try {
    portPipelines = (await api("/pipelines")) || portPipelines;
  } catch (err) {
    portPipelines = { pipelines: [], bindings: {} };
  }
  try {
    state.cliRegistry = (await api("/cli/models")).registry;
  } catch (err) {
    state.cliRegistry = null;
  }
  let updreamModels = [];
  state.updreamSelected = {};
  try {
    const payload = await api("/updream/models");
    updreamModels = payload.models || [];
    state.updreamSelected = payload.selected || {};
  } catch (err) {
    updreamModels = [];
  }
  state.portStatus = {};
  try {
    const live = await api("/ports/status");
    for (const item of live.ports || []) state.portStatus[String(item.id)] = item;
  } catch (err) {
    state.portStatus = {};
  }
  const options = data.options || {};
  const ports = data.ports || [];
  const portMap = new Map(ports.map((port) => [String(port.id), port]));
  const platformNames = {};
  for (const platform of options.cli_platforms || []) platformNames[platform.id] = platform.name;
  const typeProtocol = (type) => {
    const match = (options.protocols || []).find((item) => item.type === type);
    return (match && match.id) || (type === "image" ? "openai_images" : "seedance_async");
  };
  const templatesFor = (kind, type, includeOff) => ((options.templates || {})[kind] || [])
    .filter((tpl) => (includeOff || tpl.id !== "off")
      && (tpl.media === "both" || tpl.media === type));

  const workflowOptions = (type, current, onlyKind) =>
    buildWorkflowOptions(options, ((state.cliRegistry || {}).models || []), type, current, onlyKind);
  const promptOptions = (type, current) => {
    const items = templatesFor("prompt", type, true);
    const known = new Set(items.map((tpl) => tpl.id));
    return items.map((tpl) => {
      const label = (tpl.name || tpl.id).replace(/提示词\s*·\s*/, "");
      return `<option value="${esc(tpl.id)}" ${tpl.id === current ? "selected" : ""}>${esc(label)}</option>`;
    }).join("")
      + (current && !known.has(current)
        ? `<option value="${esc(current)}" selected>${esc(current)}（当前）</option>` : "");
  };

  const selectedWorkflow = (port) => {
    const defaults = port.default_workflow || {};
    const backends = port.backends || {};
    if (backends.local && defaults.local) return `local:${defaults.local}`;
    if (backends.cloud && defaults.cloud) return `cloud:${defaults.cloud}`;
    const cliModelKey = (port.cli_model || {}).model || "";
    const telaWf = (options.workflows || []).find((wf) => wf.tela
      && (String(wf.id) === String(defaults.cli || "")
        || (cliModelKey && (wf.variant === cliModelKey || String(wf.id) === cliModelKey))));
    if (backends.cli && telaWf) return `tela:${telaWf.id}`;
    if (backends.cli && port.cli_model && port.cli_model.model) return `cli:${port.cli_model.model}`;
    if (defaults.local) return `local:${defaults.local}`;
    if (defaults.cloud) return `cloud:${defaults.cloud}`;
    if (port.cli_model && port.cli_model.model) return `cli:${port.cli_model.model}`;
    return "";
  };
  // 超分/插帧执行后端：云端 RunningHub / 本地 ComfyUI，可独立于生成后端选择
  const POST_BACKEND_LABELS = { cloud: "云端", local: "本地" };
  const POST_BACKEND_ORDER = ["cloud", "local"];
  const optionalTemplateOptions = (field, type, current, backend) => {
    const items = templatesFor(field, type, false);
    const preferred = field === "upscale" ? "rtx" : "rtx_2x";
    const ids = items.map((tpl) => tpl.id);
    const tplId = ids.includes(current) ? current
      : (ids.includes(preferred) ? preferred : (ids[0] || ""));
    const postBackend = backend === "local" ? "local" : "cloud";
    return items.map((tpl) => {
      const raw = tpl.name || tpl.id;
      const short = /^RTX/i.test(raw) ? "RTX" : raw;
      const label = field === "interp" ? short.replace(/\s*插帧\s*$/, "") : short;
      return POST_BACKEND_ORDER.map((kind) => {
        const value = `${tpl.id}@${kind}`;
        const selected = tpl.id === tplId && kind === postBackend;
        return `<option value="${esc(value)}" ${selected ? "selected" : ""}>${esc(`${label}(${POST_BACKEND_LABELS[kind]})`)}</option>`;
      }).join("");
    }).join("");
  };

  const updreamModelOptions = (type, current) => {
    const items = updreamModels
      .filter((model) => (model.type || "video") === type)
      .filter(keepUpdreamModel);
    return items.map((model) =>
      `<option value="${esc(model.key)}" ${model.key === current ? "selected" : ""}>${esc(model.label || model.key)}</option>`).join("");
  };

  const rowHtml = (port, isNew) => {
    const type = port.type || "video";
    const typeText = type === "image" ? "图片" : "视频";
    const promptOn = !!(port.enhancer && port.enhancer.enabled);
    const promptTpl = (port.enhancer && port.enhancer.template) || "";
    const promptTplLabel = ((templatesFor("prompt", type, true).find((tpl) => tpl.id === promptTpl) || {}).name) || promptTpl;
    const upTpl = (port.upscale && port.upscale.template) || "off";
    const interpTpl = (port.interp && port.interp.template) || "off";
    const upOn = upTpl !== "off";
    const interpOn = interpTpl !== "off";
    const upAvailable = templatesFor("upscale", type, false).length > 0;
    const interpAvailable = templatesFor("interp", type, false).length > 0;
    const backends = port.backends || {};
    const currentWf = selectedWorkflow(port);
    const wfKind = currentWf.split(":")[0];
    const kind = ["local", "cloud", "cli", "tela"].includes(wfKind) ? wfKind
      : (backends.cli ? "cli" : (backends.cloud ? "cloud" : "local"));
    // 未显式选择时跟随端口生成后端：本地 → 本地，云端 / CLI → 云端（CLI 的超分走 RunningHub）
    const postDefault = kind === "local" ? "local" : "cloud";
    const upBackend = (port.upscale && port.upscale.backend) || postDefault;
    const interpBackend = (port.interp && port.interp.backend) || postDefault;
    const modelKey = port.updream_model || "";
    const liveItem = (state.portStatus || {})[String(port.id)];
    const online = liveItem ? !!liveItem.online : null;
    const runningWf = (liveItem && liveItem.status && liveItem.status.active_workflow) || "";
    const wfId = currentWf.split(":")[1] || "";
    const cfgWf = ((options.workflows || []).find((wf) => String(wf.id) === String(wfId)) || {}).name || "";
    const pendingRestart = !!(online && cfgWf && runningWf && runningWf !== cfgWf);
    const stateClass = online === null ? "unknown" : (online ? (pendingRestart ? "warn" : "on") : "off");
    const stateTitle = online === null ? "状态未知"
      : (online ? (pendingRestart ? "运行中，但配置已改，需重启端口" : "运行中") : "未监听");
    const opsInfo = isNew ? { slots: 0, ops: 0 } : pipelineParamOpsInfo(portPipelines, port.id);
    const opsCell = isNew
      ? '<span class="port-param-badge muted">—</span>'
      : (opsInfo.slots
        ? `<button class="port-param-badge has-ops" data-port-mapping="${esc(port.id)}"
             title="该端口工作流已配置 ${opsInfo.slots} 个参数处理槽位、共 ${opsInfo.ops} 个动作；点击打开参数链路">处理 ${opsInfo.slots} 项</button>`
        : `<span class="port-param-badge" title="该端口绑定的工作流没有参数处理动作，可在参数链路 02 处理站添加">无处理</span>`);
    return `<tr data-port-row data-original-id="${isNew ? "" : esc(port.id)}" data-kind="${kind}">
      <td class="port-id-cell">
        <div class="port-id-row">
          ${isNew ? "" : `<span class="port-drag" draggable="true" title="拖动调整顺序">⠿</span>`}
          <span class="port-state ${stateClass}" data-port-state="${esc(port.id)}" title="${esc(stateTitle)}"></span>
          <input class="port-id mono" data-f="id" type="text" value="${esc(port.id)}">
          <select data-f="type" hidden>
            <option value="video" ${type === "video" ? "selected" : ""}>视频</option>
            <option value="image" ${type === "image" ? "selected" : ""}>图片</option>
          </select>
          <button class="port-type-tag" type="button" data-type-switch data-kind="${type}" title="点击切换视频 / 图片（会重置端口协议）">${typeText}</button>
        </div>
      </td>
      <td>
        <select class="port-updream port-model-mini" data-f="updream_model"
          title="端口级 UPdream 模型；跟随表示使用「参数链路」里的媒体级选择">${updreamModelOptions(type, modelKey)}</select>
      </td>
      <td class="port-opt-cell">
        <div class="port-inline">
          <label class="port-check" title="提示词优化"><input type="checkbox" data-f="enhancer" aria-label="提示词优化" ${promptOn ? "checked" : ""}></label>
          <select class="port-tpl" data-f="prompt-template" ${promptOn ? "" : "disabled"} title="${esc(promptTplLabel || "默认")}">${promptOptions(type, promptTpl)}</select>
        </div>
      </td>
      <td class="port-backend-cell">
        <div class="port-backend">
          ${[["local", "本地", "本机 ComfyUI"], ["cloud", "云端", "云端 RunningHub"],
             ["cli", "CLI", "本机 CLI 模型"]]
            .map(([key, label, title]) => `<button type="button" class="port-be ${key === kind ? "on" : ""}"
              data-backend="${key}" title="${title}">${label}</button>`).join("")}
        </div>
      </td>
      <td>
        <select class="port-wf" data-f="workflow" title="当前：${esc(cfgWf || "未选择")}">${workflowOptions(type, currentWf, kind)}</select>
      </td>
      <td class="port-param-cell">${opsCell}</td>
      <td class="port-opt-cell">
        <div class="port-inline" data-opt-wrap="upscale" ${type === "image" ? "hidden" : ""}>
          <label class="port-check" title="超分"><input type="checkbox" data-f="upscale" aria-label="超分" ${upOn ? "checked" : ""} ${upAvailable ? "" : "disabled"}></label>
          <select class="port-opt-tpl" data-f="upscale-template" title="${esc(upTpl || "关闭")}" ${upOn && upAvailable ? "" : "disabled"} ${upAvailable ? "" : "disabled"}>${optionalTemplateOptions("upscale", type, upTpl, upBackend)}</select>
        </div>
        <span class="faint port-opt-na" data-opt-na="upscale" ${type === "image" ? "" : "hidden"}>—</span>
      </td>
      <td class="port-opt-cell">
        <div class="port-inline" data-opt-wrap="interp" ${type === "image" ? "hidden" : ""}>
          <label class="port-check" title="插帧"><input type="checkbox" data-f="interp" aria-label="插帧" ${interpOn ? "checked" : ""} ${interpAvailable ? "" : "disabled"}></label>
          <select class="port-opt-tpl" data-f="interp-template" title="${esc(interpTpl || "关闭")}" ${interpOn && interpAvailable ? "" : "disabled"} ${interpAvailable ? "" : "disabled"}>${optionalTemplateOptions("interp", type, interpTpl, interpBackend)}</select>
        </div>
        <span class="faint port-opt-na" data-opt-na="interp" ${type === "image" ? "" : "hidden"}>—</span>
      </td>
      <td class="port-name-cell">
        <div class="port-inline">
          <input class="port-name" data-f="name" type="text" title="${esc(port.label || (isNew ? "新端口" : `端口 ${port.id}`))}" value="${esc(port.label || (isNew ? "新端口" : `端口 ${port.id}`))}">
          <button class="btn sm port-sync-btn" data-sync-name title="按所选工作流/CLI 模型自动命名">↻</button>
        </div>
      </td>
      <td class="port-enable-cell">
        <label class="port-check" title="${port.enabled !== false ? "已启用" : "已停用"}"><input type="checkbox" data-f="enabled" ${port.enabled !== false ? "checked" : ""}></label>
      </td>
      <td>
        <div class="port-actions">
          ${isNew ? `<button class="btn sm primary" data-port-save>创建</button>
            <button class="btn sm ghost" data-port-cancel>取消</button>`
            : `<button class="btn sm" data-port-mapping="${esc(port.id)}" title="打开该端口的参数链路（传入 / 处理 / 传出）">链路</button>
               <button class="btn sm" data-port-updream title="打开 UPdream API 配置">API</button>
               <button class="btn sm danger" data-port-delete>删除</button>`}
        </div>
      </td>
    </tr>`;
  };

  const groups = [["video", "视频端口"], ["image", "图片端口"]];
  const lockedOps = pipelineParamOpsInfo(portPipelines, "8099");
  const lockedOpsCell = lockedOps.slots
    ? `<span class="port-param-badge has-ops" style="cursor:default" title="固定共享端口已配置 ${lockedOps.slots} 个参数处理槽位、${lockedOps.ops} 个动作">处理 ${lockedOps.slots} 项</span>`
    : '<span class="port-param-badge muted" title="固定共享端口没有参数处理动作">无处理</span>';
  const fixedWf = (options.workflows || []).find(
    (wf) => String(wf.id) === "comfyui_local_h3_ultrafast4v80") || {};
  const fixedWfName = fixedWf.name || "MinimaxH3 UltraFast v8 5步";
  const lockedPortRow = `
    <tr class="p2p-port-locked" data-p2p-locked-port>
      <td class="port-id-cell">
        <div class="port-id-row">
          <span class="port-drag" title="固定端口，不可拖动">⠿</span>
          <span class="port-state on" title="固定共享端口，始终启用"></span>
          <input class="port-id mono" type="text" value="8099" readonly aria-label="固定端口">
          <button class="port-type-tag" type="button" disabled title="视频端口">视频</button>
        </div>
      </td>
      <td>
        <select class="port-updream port-model-mini" disabled title="固定使用 Seedance 2.0">
          <option>Seedance 2.0</option>
        </select>
      </td>
      <td class="port-opt-cell">
        <div class="port-inline">
          <label class="port-check" title="不支持提示词优化"><input type="checkbox" disabled aria-label="提示词优化"></label>
          <select class="port-tpl" disabled title="默认"><option>默认</option></select>
        </div>
      </td>
      <td class="port-backend-cell">
        <div class="port-backend">
          <button type="button" class="port-be on" disabled title="仅使用本机算力">本地</button>
          <button type="button" class="port-be" disabled>云端</button>
          <button type="button" class="port-be" disabled>CLI</button>
        </div>
      </td>
      <td>
        <select class="port-wf" disabled title="固定工作流，不支持切换">
          <option selected>${esc(fixedWfName)}</option>
        </select>
      </td>
      <td class="port-param-cell">${lockedOpsCell}</td>
      <td class="port-opt-cell">
        <div class="port-inline">
          <label class="port-check" title="固定开启"><input type="checkbox" checked disabled aria-label="超分"></label>
          <select class="port-opt-tpl" disabled title="默认"><option>默认</option></select>
        </div>
      </td>
      <td class="port-opt-cell">
        <div class="port-inline">
          <label class="port-check" title="固定开启"><input type="checkbox" checked disabled aria-label="插帧"></label>
          <select class="port-opt-tpl" disabled title="默认"><option>默认</option></select>
        </div>
      </td>
      <td class="port-name-cell">
        <div class="port-inline">
          <input class="port-name" type="text" value="共享算力H3" readonly title="默认 720P · 16:9 · 5s · 最多 9 张参考图">
        </div>
      </td>
      <td class="port-enable-cell">
        <label class="port-check" title="固定启用"><input type="checkbox" checked disabled></label>
      </td>
      <td><span class="faint">—</span></td>
    </tr>`;
  const rows = groups.map(([type, label]) => {
    const list = ports.filter((port) => (port.type || "video") === type);
    const draft = state.portDraft && (state.portDraft.type || "video") === type
      ? rowHtml(state.portDraft, true) : "";
    const body = (type === "video" ? lockedPortRow : "")
      + list.map((port) => rowHtml(port, false)).join("") + draft;
    const count = list.length + (type === "video" ? 1 : 0);
    return `<tr class="port-group-row" data-group="${esc(type)}"><td colspan="11">${label}<span class="port-group-count">${count}</span></td></tr>`
      + (body || `<tr><td colspan="11"><div class="empty">没有${label}</div></td></tr>`);
  }).join("");
  view.innerHTML = `
    <div class="card ports-page" style="padding:0">
      <div class="ports-head">
        <div>
          <div class="card-title">端口列表</div>
          <div class="card-sub">一行对应一个端口和一个工作流；可直接在列表内编辑，修改即自动保存，业务端口重启后生效。P2P 共享算力行会一并同步到 UPdream。拖动表头分隔线可调整列宽（双击恢复默认）。</div>
        </div>
        <div style="display:flex;align-items:center;gap:8px">
          <button class="btn primary" id="btn-add-port">新增端口</button>
          <button class="btn" id="btn-import-updream">导入到 UPdream</button>
          <button class="btn danger" id="btn-reset-updream">同步到 UPdream</button>
        </div>
      </div>
      <div class="table-wrap" style="border-left:0;border-right:0;border-bottom:0;border-radius:0">
        <table class="port-table">
          <colgroup>
            <col class="col-port"><col class="col-model"><col class="col-prompt"><col class="col-backend"><col class="col-workflow">
            <col class="col-param"><col class="col-up"><col class="col-interp"><col class="col-name"><col class="col-enable"><col class="col-actions">
          </colgroup>
          <thead><tr><th>端口</th><th title="该端口使用的 UPdream 模型；跟随表示使用「参数链路」里的媒体级选择">UPdream 模型</th><th title="提示词优化（LLM 改写）">提示词优化</th><th title="本机 ComfyUI / 云端 RunningHub / 本机 CLI 模型 / 本机 Tela 引擎">后端</th><th>工作流</th><th title="该端口工作流的参数处理动作数（来自参数链路 02 处理站），点击徽标直达">参数处理</th><th title="超分辨率后处理">超分</th><th title="插帧后处理">插帧</th><th>名称</th><th>启用</th><th>操作</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </div>
  `;

  initPortColumns(view);

  const togglePrompt = (row) => {
    const on = row.querySelector('[data-f="enhancer"]').checked;
    row.querySelector('[data-f="prompt-template"]').disabled = !on;
  };
  const refreshTypeControls = (row) => {
    const type = row.querySelector('[data-f="type"]').value;
    const wfSelect = row.querySelector('[data-f="workflow"]');
    const currentWf = wfSelect.value;
    wfSelect.innerHTML = workflowOptions(type, "");
    if ([...wfSelect.options].some((opt) => opt.value === currentWf)) wfSelect.value = currentWf;
    const updreamSelect = row.querySelector('[data-f="updream_model"]');
    if (updreamSelect) {
      const currentModel = updreamSelect.value;
      const keep = updreamModels.some((model) => model.key === currentModel
        && (model.type || "video") === type) ? currentModel : "";
      updreamSelect.innerHTML = updreamModelOptions(type, keep);
    }
    const promptSelect = row.querySelector('[data-f="prompt-template"]');
    const currentTpl = promptSelect.value;
    promptSelect.innerHTML = promptOptions(type, "");
    if ([...promptSelect.options].some((opt) => opt.value === currentTpl)) promptSelect.value = currentTpl;
    const promptOption = promptSelect.options[promptSelect.selectedIndex];
    promptSelect.title = promptOption ? promptOption.textContent : "";
    for (const key of ["upscale", "interp"]) {
      const box = row.querySelector(`[data-f="${key}"]`);
      const wrap = row.querySelector(`[data-opt-wrap="${key}"]`);
      const na = row.querySelector(`[data-opt-na="${key}"]`);
      const available = templatesFor(key, type, false).length > 0;
      if (wrap) wrap.hidden = type === "image";
      if (na) na.hidden = type !== "image";
      box.disabled = !available || type === "image";
      if (!available || type === "image") box.checked = false;
      const templateSelect = row.querySelector(`[data-f="${key}-template"]`);
      const currentTemplate = templateSelect.value;
      templateSelect.innerHTML = optionalTemplateOptions(key, type, "");
      if ([...templateSelect.options].some((opt) => opt.value === currentTemplate)) {
        templateSelect.value = currentTemplate;
      }
      templateSelect.disabled = !available;
      templateSelect.disabled = !box.checked || !available || type === "image";
    }
  };

  $$("[data-port-row]", view).forEach((row) => {
    row.querySelector('[data-f="type"]').addEventListener("change", () => refreshTypeControls(row));
    row.querySelector('[data-f="enhancer"]').addEventListener("change", () => togglePrompt(row));
    row.querySelector('[data-f="prompt-template"]').addEventListener("change", (event) => {
      const option = event.target.options[event.target.selectedIndex];
      event.target.title = option ? option.textContent : "";
    });
    for (const key of ["upscale", "interp"]) {
      row.querySelector(`[data-f="${key}"]`).addEventListener("change", (event) => {
        const templateSelect = row.querySelector(`[data-f="${key}-template"]`);
        templateSelect.disabled = !event.target.checked || event.target.disabled;
      });
    }
    row.querySelector("[data-sync-name]").addEventListener("click", () => {
      const value = row.querySelector('[data-f="workflow"]').value;
      if (!value) {
        toast("请先选择工作流", "err");
        return;
      }
      let name = "";
      if (value.startsWith("cli:")) {
        const key = value.slice(4);
        const model = ((state.cliRegistry || {}).models || []).find((item) => item.key === key);
        name = (model && (model.label || model.key)) || key;
      } else {
        const workflowId = value.slice(value.indexOf(":") + 1);
        const workflow = (options.workflows || []).find((item) => String(item.id) === workflowId);
        name = (workflow && workflow.name) || workflowId;
      }
      const backend = value.slice(0, Math.max(0, value.indexOf(":")));
      const prefix = backend === "cloud" ? "[云端] "
        : (backend === "cli" ? "[CLI] " : (backend === "tela" ? "[Tela] " : "[本地] "));
      name = (name || "").replace(/^\[(云端|本地|CLI|Tela)\]\s*/, "");
      const fullName = name ? prefix + name : "";
      row.querySelector('[data-f="name"]').value = fullName;
      toast(fullName ? `已按工作流自动命名：${fullName}` : "未能识别名称", fullName ? "ok" : "err");
      if (row.dataset.originalId) {
        clearTimeout(autoSaveTimers.get(row));
        saveRow(row, { silent: true });
      }
    });
    if (row.dataset.originalId) {
      row.querySelectorAll("[data-f]").forEach((control) => {
        control.addEventListener("change", () => {
          if (control.dataset.f === "type") {
            clearTimeout(autoSaveTimers.get(row));
            saveRow(row, { silent: true }).then(() => renderPortsBody(view));
          } else {
            scheduleAutoSave(row);
          }
        });
      });
    }
  });

  const rowType = (row) => (row.querySelector('[data-f="type"]').value || "video");
  let dragPortId = "";
  $$("[data-port-row]", view).forEach((row) => {
    const handle = $(".port-drag", row);
    if (!handle) return;
    handle.addEventListener("dragstart", (event) => {
      dragPortId = row.dataset.originalId || "";
      if (!dragPortId) return;
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", dragPortId);
      row.classList.add("dragging");
    });
    handle.addEventListener("dragend", () => {
      row.classList.remove("dragging");
      $$("[data-port-row]", view).forEach((item) => item.classList.remove("drop-before", "drop-after"));
      dragPortId = "";
    });
    row.addEventListener("dragover", (event) => {
      if (!dragPortId || row.dataset.originalId === dragPortId) return;
      const draggingRow = $(`[data-port-row][data-original-id="${dragPortId}"]`, view);
      if (!draggingRow || rowType(draggingRow) !== rowType(row)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
      const rect = row.getBoundingClientRect();
      const after = event.clientY > rect.top + rect.height / 2;
      row.classList.toggle("drop-before", !after);
      row.classList.toggle("drop-after", after);
    });
    row.addEventListener("dragleave", () => {
      row.classList.remove("drop-before", "drop-after");
    });
    row.addEventListener("drop", async (event) => {
      if (!dragPortId) return;
      event.preventDefault();
      const draggingRow = $(`[data-port-row][data-original-id="${dragPortId}"]`, view);
      const after = row.classList.contains("drop-after");
      if (!draggingRow || draggingRow === row || rowType(draggingRow) !== rowType(row)) return;
      const list = [...ports];
      const fromIdx = list.findIndex((item) => String(item.id) === dragPortId);
      if (fromIdx < 0) return;
      const [moved] = list.splice(fromIdx, 1);
      let insertIdx = list.findIndex((item) => String(item.id) === row.dataset.originalId);
      if (insertIdx < 0) return;
      insertIdx += after ? 1 : 0;
      list.splice(insertIdx, 0, moved);
      state.ports.ports = list;
      try {
        await api("/ports/reorder", {
          method: "POST",
          body: { ids: list.map((item) => String(item.id)) },
        });
        toast("端口顺序已保存", "ok");
      } catch (err) {
        toast(err.message, "err");
        state.ports = await api("/ports");
      }
      await renderPortsBody(view);
    });
  });

  const autoSaveTimers = new WeakMap();
  const scheduleAutoSave = (row) => {
    clearTimeout(autoSaveTimers.get(row));
    autoSaveTimers.set(row, setTimeout(() => saveRow(row, { silent: true }), 300));
  };

  const saveRow = async (row, opts = {}) => {
    const silent = !!opts.silent;
    if (row.dataset.saving === "1") {
      if (silent) scheduleAutoSave(row);
      return;
    }
    const originalId = row.dataset.originalId;
    const base = originalId ? portMap.get(originalId) : state.portDraft;
    if (!base) return;
    const id = row.querySelector('[data-f="id"]').value.trim();
    const label = row.querySelector('[data-f="name"]').value.trim() || `端口 ${id}`;
    if (!/^\d+$/.test(id)) {
      toast("端口号必须是数字", "err");
      return;
    }
    const type = row.querySelector('[data-f="type"]').value;
    const workflowValue = row.querySelector('[data-f="workflow"]').value;
    if (!workflowValue) {
      toast("请选择工作流或 CLI 模型", "err");
      return;
    }
    const separator = workflowValue.indexOf(":");
    const kind = workflowValue.slice(0, separator);
    const workflowId = workflowValue.slice(separator + 1);
    const telaWf = kind === "tela"
      ? (options.workflows || []).find((wf) => String(wf.id) === workflowId && wf.tela)
      : null;
    if (kind === "tela" && !telaWf) {
      toast("Tela 工作流不存在或未配置", "err");
      return;
    }
    const enhancerOn = row.querySelector('[data-f="enhancer"]').checked;
    let promptTemplate = row.querySelector('[data-f="prompt-template"]').value;
    if (enhancerOn && !promptTemplate) {
      promptTemplate = (templatesFor("prompt", type, true)[0] || {}).id || "";
    }
    const pickTemplate = (field, current, preferred) => {
      const items = templatesFor(field, type, false).map((tpl) => tpl.id);
      if (!items.length) return "off";
      if (items.includes(current)) return current;
      if (items.includes(preferred)) return preferred;
      return items[0];
    };
    const upscaleOn = type !== "image" && row.querySelector('[data-f="upscale"]').checked;
    const interpOn = type !== "image" && row.querySelector('[data-f="interp"]').checked;
    const splitPost = (value, fallback, preferred) => {
      const raw = String(value || "");
      const [tpl, backend] = raw.split("@");
      return {
        template: (tpl || "").trim() || pickTemplate(fallback, (base[fallback] || {}).template, preferred),
        backend: backend === "local" ? "local" : (backend === "cloud" ? "cloud" : ""),
      };
    };
    const upscalePick = splitPost(row.querySelector('[data-f="upscale-template"]').value, "upscale", "rtx");
    const interpPick = splitPost(row.querySelector('[data-f="interp-template"]').value, "interp", "rtx_2x");
    const baseLong = base.long_video || {};
    const payload = {
      id,
      original_id: originalId,
      label,
      enabled: (() => {
        const box = row.querySelector('[data-f="enabled"]');
        return box ? box.checked : base.enabled !== false;
      })(),
      type,
      protocol: typeProtocol(type),
      backends: {
        local: kind === "local",
        cloud: kind === "cloud",
        cli: kind === "cli" || kind === "tela",
        local_concurrency: Number((base.backends || {}).local_concurrency || 1),
      },
      default_workflow: {
        local: kind === "local" ? workflowId : "",
        cloud: kind === "cloud" ? workflowId : "",
        cli: kind === "tela" ? workflowId : "",
      },
      updream_model: row.querySelector('[data-f="updream_model"]').value || "",
      cli_model: {
        type,
        model: kind === "tela" ? (telaWf.variant || telaWf.id || workflowId)
          : (kind === "cli" ? workflowId : ""),
      },
      enhancer: {
        ...(base.enhancer || {}),
        enabled: enhancerOn,
        template: promptTemplate,
      },
      upscale: {
        ...(base.upscale || {}),
        template: upscaleOn ? upscalePick.template : "off",
        backend: upscalePick.backend,
      },
      interp: {
        ...(base.interp || {}),
        template: interpOn ? interpPick.template : "off",
        backend: interpPick.backend,
      },
      long_video: {
        ...baseLong,
        enabled: false,
        mode: baseLong.mode || "keyword",
        keyword: baseLong.keyword || "长视频：",
        template: baseLong.template || "long_video_default",
        max_total_seconds: baseLong.max_total_seconds || 90,
      },
    };
    const button = row.querySelector("[data-port-save]");
    const buttonText = button ? button.textContent : "";
    if (button) {
      button.disabled = true;
      button.textContent = "保存中…";
    }
    row.dataset.saving = "1";
    try {
      const result = await api("/ports", { method: "POST", body: payload });
      const saved = (result && result.port) || { id, label };
      if (silent) {
        const savedId = String(saved.id || id);
        if (originalId && originalId !== savedId) portMap.delete(originalId);
        portMap.set(savedId, saved);
        row.dataset.originalId = savedId;
        row.querySelector('[data-f="id"]').value = savedId;
        row.querySelector('[data-f="name"]').value = saved.label || label;
        return;
      }
      toast(`端口 ${id} 已保存`, "ok");
      state.portDraft = null;
      await renderPortsBody(view);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      delete row.dataset.saving;
      if (button) {
        button.disabled = false;
        button.textContent = buttonText;
      }
    }
  };

  $("#btn-add-port").addEventListener("click", () => {
    state.portDraft = {
      __isNew: true,
      id: nextPortId(ports),
      label: "新端口",
      enabled: true,
      type: "video",
      protocol: typeProtocol("video"),
      backends: { local: false, cloud: false, cli: false, local_concurrency: 1 },
      default_workflow: { local: "", cloud: "", cli: "" },
      updream_model: "",
      cli_model: { type: "video", model: "" },
      enhancer: { enabled: false, template: "" },
      upscale: { template: "off" },
      interp: { template: "off" },
      long_video: { enabled: false, mode: "keyword", keyword: "长视频：", template: "long_video_default", max_total_seconds: 90 },
    };
    renderPortsBody(view);
  });
  const showUpdreamResult = (title, res, lead) => {
    const rows = (res.results || []).map((item) => `
      <tr>
        <td>${esc(item.port)}</td>
        <td>${item.action === "inserted" ? "新增" : (item.action === "skipped" ? "跳过" : "更新")}</td>
        <td>${esc(item.name || "")}</td>
        <td class="small">${esc(item.provider || "—")} · ${esc(item.model || "—")}</td>
        <td>${esc(item.base_url || "")}</td>
      </tr>`).join("");
    const client = res.client || {};
    const clientText = client.restarted
      ? "Updream 已自动重启，可直接查看「API 配置」。"
      : (client.ok === false
        ? "Updream 重启失败：" + (client.error || "未知错误")
        : "Updream 未在运行，已跳过重启。");
    openModal({
      title,
      center: true,
      wide: true,
      body: `<div class="small muted" style="margin-bottom:10px">${esc(lead)}${esc(clientText)}</div>
        <div class="table-wrap"><table><thead><tr><th>端口</th><th>动作</th><th>名称</th><th>厂商 · 模型</th><th>地址</th></tr></thead><tbody>${rows}</tbody></table></div>`,
      footer: `<button class="btn primary" data-close="1">知道了</button>`,
    });
  };

  $("#btn-import-updream").addEventListener("click", async () => {
    if (!ports.length) {
      toast("没有端口可导入", "err");
      return;
    }
    const button = $("#btn-import-updream");
    button.disabled = true;
    try {
      const res = await api("/updream/import", { method: "POST", body: {} });
      if (!res.ok) {
        toast(res.error || "导入失败", "err");
        return;
      }
      showUpdreamResult("已同步到 updream", res,
        `新增 ${res.inserted} 条，更新 ${res.updated || 0} 条，跳过 ${res.skipped} 条。`);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      button.disabled = false;
    }
  });

  $("#btn-reset-updream").addEventListener("click", async () => {
    if (!ports.length) {
      toast("没有端口可写入", "err");
      return;
    }
    if (!(await uiConfirm(
      "将删除 Updream 中全部 API 配置，再按当前 " + ports.length + " 个端口重新写入。\n"
      + "自定义名称会丢失（API Key 尽量沿用旧值），继续？",
      { title: "同步到updream", okText: "开始同步" }))) return;
    const button = $("#btn-reset-updream");
    button.disabled = true;
    try {
      const res = await api("/updream/reset", { method: "POST", body: {} });
      if (!res.ok) {
        toast(res.error || "重建失败", "err");
        return;
      }
      showUpdreamResult("已同步到updream", res,
        `已删除 ${res.deleted} 条，重新写入 ${res.inserted} 条。`);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      button.disabled = false;
    }
  });
  $$("[data-port-mapping]", view).forEach((button) => {
    button.addEventListener("click", () => {
      const portId = button.dataset.portMapping;
      if (portId) location.hash = "#/mapping/" + encodeURIComponent(portId);
    });
  });

  $$("[data-port-inmodel]", view).forEach((button) => {
    button.addEventListener("click", () => { location.hash = "#/updream-models"; });
  });

  // 后端四态：本地 / 云端 / CLI / Tela；切过去后按新后端重建工作流候选，并落库
  $$("[data-backend]", view).forEach((button) => {
    button.addEventListener("click", async () => {
      const row = button.closest("[data-port-row]");
      if (!row) return;
      const kind = button.dataset.backend;
      if (row.dataset.kind === kind) return;
      const typeSelect = row.querySelector('[data-f="type"]');
      const type = typeSelect ? typeSelect.value : "video";
      const select = row.querySelector('[data-f="workflow"]');
      const html = workflowOptions(type, "", kind);
      if (!html.includes('value="' + kind + ':')) {
        toast("该后端还没有可用的工作流或 CLI 模型", "err");
        return;
      }
      row.dataset.kind = kind;
      $$("[data-backend]", row).forEach((b) => b.classList.toggle("on", b.dataset.backend === kind));
      select.innerHTML = html;
      const first = [...select.options].find((opt) => opt.value && opt.value.startsWith(kind + ":"));
      if (first) {
        select.value = first.value;
        await saveRow(row);
      }
    });
  });

  $$("[data-type-switch]", view).forEach((button) => {
    button.addEventListener("click", async () => {
      const row = button.closest("[data-port-row]");
      const select = row ? row.querySelector('[data-f="type"]') : null;
      if (!select) return;
      const next = select.value === "image" ? "video" : "image";
      if (!(await uiConfirm(
        "切换为" + (next === "image" ? "图片" : "视频") + "端口会重置协议与字段映射，已配置的映射可能需要重做。继续？",
        { title: "切换端口类型", okText: "切换" }))) return;
      select.value = next;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
  });

  // 增强项收进弹层
  // 运行状态灯：5 秒轮询一次，只更新灯不重绘表格
  const refreshPortStates = async () => {
    try {
      const live = await api("/ports/status");
      const map = {};
      for (const item of live.ports || []) map[String(item.id)] = item;
      state.portStatus = map;
      $$("[data-port-state]", view).forEach((dot) => {
        const item = map[dot.dataset.portState];
        const online = item ? !!item.online : null;
        dot.className = "port-state " + (online === null ? "unknown" : (online ? "on" : "off"));
        dot.title = online === null ? "状态未知" : (online ? "运行中" : "未监听");
      });
    } catch (err) {
      /* 轮询失败静默，保留上一次状态 */
    }
  };
  clearInterval(state.portStateTimer);
  state.portStateTimer = setInterval(refreshPortStates, 5000);
  $$("[data-port-save]", view).forEach((button) => {
    button.addEventListener("click", () => saveRow(button.closest("[data-port-row]")));
  });
  $$("[data-port-cancel]", view).forEach((button) => {
    button.addEventListener("click", () => {
      state.portDraft = null;
      renderPortsBody(view);
    });
  });
  const openUpdreamConfig = (port, isLocal) => {
    const portId = String(port.id || "").trim();
    const configText = updreamPortConfigText(port, isLocal);
    const body = `
      <div class="small muted" style="margin-bottom:10px">在 UPdream 的「API 配置」里新建或编辑配置，按以下值填写；也可直接点「复制全部」。</div>
      <pre class="updream-config-text">${esc(configText)}</pre>`;
    const modal = openModal({
      title: `UPdream 端口配置 · ${portId}`,
      body,
      wide: true,
      footer: `<button class="btn" data-copy-updream>复制全部</button><button class="btn primary" data-close="1">关闭</button>`,
    });
    $("[data-copy-updream]", modal).addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(configText);
      } catch (err) {
        const area = document.createElement("textarea");
        area.value = configText;
        document.body.appendChild(area);
        area.select();
        document.execCommand("copy");
        area.remove();
      }
      toast("UPdream 配置已复制", "ok");
    });
  };

  $$("[data-port-delete]", view).forEach((button) => {
    button.addEventListener("click", async () => {
      const row = button.closest("[data-port-row]");
      const portId = row.dataset.originalId;
      if (!portId) return;
      try {
        await api("/ports/" + encodeURIComponent(portId), { method: "DELETE" });
        toast("端口已删除", "ok");
        await renderPortsBody(view);
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });
  $$("[data-port-updream]", view).forEach((button) => {
    button.addEventListener("click", () => {
      const row = button.closest("[data-port-row]");
      const port = portMap.get(row.dataset.originalId);
      if (!port) return;
      const workflowValue = row.querySelector('[data-f="workflow"]').value || "";
      openUpdreamConfig({
        ...port,
        id: row.querySelector('[data-f="id"]').value.trim() || port.id,
        label: row.querySelector('[data-f="name"]').value.trim() || port.label,
        type: row.querySelector('[data-f="type"]').value || port.type,
      }, workflowValue.startsWith("local:"));
    });
  });
}





/* ---------------- 端口映射设置 ---------------- */

const MAPPING_MANAGED_KEYS = [
  "prompt_node", "prompt_field", "negative_prompt_node", "negative_prompt_field",
  "resolution_node", "resolution_field", "resolution_ratio_field", "default_resolution",
  "dimension_node", "width_field", "height_field",
  "megapixels_node", "megapixels_field", "resolution_mp_field",
  "duration_node", "duration_field", "duration_unit",
  "seed_node", "seed_field",
  "ref_image_nodes", "ref_video_nodes", "ref_audio_nodes",
  "first_frame_node", "last_frame_node", "mask_node", "save_node",
];

const MAPPING_READONLY_SLOTS = new Set([
  "quality", "count", "generate_type", "audio_capability", "model",
]);

function mappingDeriveCliBindings(cliMapping) {
  const out = {};
  for (const [slot, param] of Object.entries(cliMapping || {})) {
    if (param) out[slot] = { kind: "cli", param: String(param) };
  }
  return out;
}

function mappingCompileCliBindings(bindings, cleared) {
  const out = {};
  for (const [slot, binding] of Object.entries(bindings || {})) {
    if (binding && binding.param) out[slot] = String(binding.param);
  }
  for (const slot of cleared || []) {
    if (!out[slot]) out[slot] = "";
  }
  return out;
}

function mappingDeriveBindings(mapping) {
  const src = mapping || {};
  const out = {};
  const addSingle = (slot, nodeKey, fieldKey, extra = {}) => {
    const node = src[nodeKey];
    if (!node) return;
    out[slot] = {
      kind: "single",
      node: String(node),
      field: fieldKey && src[fieldKey] ? String(src[fieldKey]) : "",
      ...extra,
    };
  };
  addSingle("prompt", "prompt_node", "prompt_field");
  addSingle("negative_prompt", "negative_prompt_node", "negative_prompt_field");
  addSingle("seed", "seed_node", "seed_field");
  addSingle("save", "save_node", "");
  addSingle("first_frame", "first_frame_node", "");
  addSingle("last_frame", "last_frame_node", "");
  addSingle("mask", "mask_node", "");
  if (src.duration_node) {
    out.duration = {
      kind: "single",
      node: String(src.duration_node),
      field: src.duration_field ? String(src.duration_field) : "length",
      unit: src.duration_unit || "frames",
    };
  }
  if (src.dimension_node) {
    out.size = {
      kind: "pair",
      node: String(src.dimension_node),
      widthField: src.width_field || "width",
      heightField: src.height_field || "height",
    };
  }
  if (src.megapixels_node) {
    out.megapixels = {
      kind: "single",
      node: String(src.megapixels_node),
      field: src.megapixels_field ? String(src.megapixels_field) : "megapixels",
      mode: "node",
    };
  } else if (src.resolution_node && src.resolution_mp_field) {
    out.megapixels = {
      kind: "single",
      node: String(src.resolution_node),
      field: String(src.resolution_mp_field),
      mode: "resolution",
    };
  }
  if (src.resolution_node) {
    out.resolution = {
      kind: "single",
      node: String(src.resolution_node),
      field: src.resolution_field ? String(src.resolution_field) : "",
      defaultResolution: src.default_resolution ? String(src.default_resolution) : "",
    };
    if (src.resolution_ratio_field) {
      out.ratio = {
        kind: "single",
        node: String(src.resolution_node),
        field: String(src.resolution_ratio_field),
      };
    }
  }
  for (const [slot, key] of [["reference_images", "ref_image_nodes"],
    ["reference_videos", "ref_video_nodes"],
    ["reference_audios", "ref_audio_nodes"]]) {
    const nodes = (src[key] || []).map(String).filter(Boolean);
    if (nodes.length) out[slot] = { kind: "list", nodes };
  }
  return out;
}

function mappingCompileBindings(bindings, baseMapping) {
  const out = {};
  for (const [key, value] of Object.entries(baseMapping || {})) {
    if (!MAPPING_MANAGED_KEYS.includes(key)) out[key] = value;
  }
  const setSingle = (slot, nodeKey, fieldKey, unitKey) => {
    const binding = bindings[slot];
    if (!binding || !binding.node) return;
    out[nodeKey] = String(binding.node);
    if (fieldKey && binding.field) out[fieldKey] = String(binding.field);
    if (unitKey) out[unitKey] = binding.unit === "seconds" ? "seconds" : "frames";
  };
  setSingle("prompt", "prompt_node", "prompt_field");
  setSingle("negative_prompt", "negative_prompt_node", "negative_prompt_field");
  setSingle("seed", "seed_node", "seed_field");
  setSingle("duration", "duration_node", "duration_field", "duration_unit");
  setSingle("save", "save_node");
  setSingle("first_frame", "first_frame_node");
  setSingle("last_frame", "last_frame_node");
  setSingle("mask", "mask_node");
  const resolution = bindings.resolution;
  const ratio = bindings.ratio;
  const resolutionNode = (resolution && resolution.node) || (ratio && ratio.node) || "";
  if (resolutionNode) {
    out.resolution_node = String(resolutionNode);
    if (resolution && resolution.field) out.resolution_field = String(resolution.field);
    if (ratio && ratio.field) out.resolution_ratio_field = String(ratio.field);
    if (resolution && resolution.defaultResolution) {
      out.default_resolution = String(resolution.defaultResolution);
    }
  }
  if (bindings.size && bindings.size.node) {
    out.dimension_node = String(bindings.size.node);
    out.width_field = bindings.size.widthField || "width";
    out.height_field = bindings.size.heightField || "height";
  }
  const megapixels = bindings.megapixels;
  if (megapixels && megapixels.node) {
    if (megapixels.mode === "resolution") {
      out.resolution_node = out.resolution_node || String(megapixels.node);
      out.resolution_mp_field = megapixels.field || "megapixels";
    } else {
      out.megapixels_node = String(megapixels.node);
      out.megapixels_field = megapixels.field || "megapixels";
    }
  }
  for (const [slot, key] of [["reference_images", "ref_image_nodes"],
    ["reference_videos", "ref_video_nodes"],
    ["reference_audios", "ref_audio_nodes"]]) {
    const binding = bindings[slot];
    if (binding && Array.isArray(binding.nodes) && binding.nodes.length) {
      out[key] = binding.nodes.map(String);
    }
  }
  return out;
}


const MAPPING_FIELD_CN = {
  prompt: "提示词", text: "文本", clip_l: "文本编码", t5xxl: "文本编码",
  image: "图片", video: "视频", audio: "音频", mask: "蒙版",
  width: "宽度", height: "高度", size: "尺寸",
  resolution: "分辨率", megapixels: "百万像素",
  aspect_ratio: "画面比例", ratio: "比例",
  length: "时长（帧）", num_frames: "帧数", duration: "时长", fps: "帧率",
  seed: "随机种子", noise_seed: "随机种子", quality: "质量", value: "数值",
};


const MAPPING_TYPE_CN = {
  text: "文本", media: "媒体", media_list: "媒体列表", enum: "枚举",
  number: "数值", int: "整数", bool: "布尔", size: "尺寸", node: "节点",
};

function mappingTypeCn(type) {
  return MAPPING_TYPE_CN[String(type || "")] || "参数";
}






/* ---------------- 映射工作台：三页共用页头 ---------------- */

const MAPPING_STAGES = [
  { key: "updream-models", no: "01", label: "传入", hint: "模型参数 → 标准槽位" },
  { key: "pipelines", no: "02", label: "处理", hint: "改值 / 单位换算" },
  { key: "mapping", no: "03", label: "传出", hint: "标准槽位 → 后端字段" },
];

// 传入 → 处理 → 传出：三页共用同一套阶段导航，点击可互相跳转

// context：左侧上下文与下拉；actions：右侧按钮；meta：统计胶囊行

function wbStat(value, label, tone = "") {
  return `<span class="wb-stat ${tone}"><b>${esc(String(value))}</b>${esc(label)}</span>`;
}


/* ---------------- UPdream 传入管理 ---------------- */



/* ---------------- 工作流库 ---------------- */

let workflowLibHost = null;
let workflowLibSource = "";
let cliLibHost = null;

async function renderWorkflows(view, fixedSource) {
  workflowLibHost = view;
  workflowLibSource = fixedSource || "";
  const data = await api("/workflows");
  state.workflows = (data.workflows || []).filter(
    (wf) => !fixedSource || wf.backend === fixedSource);
  const videos = state.workflows.filter((wf) => (wf.type || "video") === "video");
  const images = state.workflows.filter((wf) => wf.type === "image");
  const otherWfs = fixedSource === "runninghub"
    ? [] : state.workflows.filter((wf) => wf.type === "other");
  let settings = null;
  try { settings = await api("/settings"); } catch (err) { settings = null; }
  function otherCategoryRows() {
    if (!settings || fixedSource !== "runninghub") return [];
    const ids = (settings.cloud && settings.cloud.workflow_ids) || {};
    return [
      ["rtx_sr", "RTX 超分", "超分"],
      ["rtx_interp", "RTX 补帧", "插帧"],
      ["rtx_sr_interp", "RTX 超分 + 补帧", "超分 + 插帧"],
      ["seedvr2", "SeedVR2 超分", "超分"],
      ["relayvsr", "RelayVSR 超分", "超分"],
    ].map(([key, name, caps]) => ({
      id: key,
      name,
      caps,
      kindLabel: "RunningHub 云端工作流",
      idText: ids[key] || "未配置",
      statusText: ids[key] ? "已配置" : "未配置",
      statusTone: ids[key] ? "ok" : "off",
      fileText: "云端引用",
    }));
  }
  const others = otherCategoryRows();
  const missingFiles = state.workflows.filter((wf) =>
    (wf.files || []).some((file) => file.kind !== "ui_file" && !file.exists)).length;
  const configuredOthers = others.filter((item) => item.statusText === "已配置").length;
  const libTiles = fixedSource === "runninghub"
    ? [
      {
        name: "云端工作流",
        value: state.workflows.length,
        badge: badge("RunningHub", "cloud"),
        desc: "RunningHub 云端工作流；生成任务按端口绑定直接提交到云端执行。",
        meta: `视频 ${videos.length} 个 · 图片 ${images.length} 个`,
      },
      {
        name: "视频工作流",
        value: videos.length,
        desc: "可绑定视频端口，使用 Seedance 异步协议回传结果。",
        meta: "云端执行 · 可并发",
      },
      {
        name: "图片工作流",
        value: images.length,
        desc: "可绑定图片端口，使用 OpenAI Images 同步协议。",
        meta: "云端执行 · 同步返回",
      },
      {
        name: "超分与插帧",
        value: `${configuredOthers}/${others.length}`,
        tone: configuredOthers === others.length && others.length ? "ok" : (configuredOthers ? "warn" : ""),
        badge: badge(configuredOthers ? "部分已配置" : "未配置", configuredOthers ? "warn" : "off"),
        desc: "云端超分与插帧工作流 ID；未配置时对应后处理能力不可用。",
        meta: "在「端口管理 → 超分 / 插帧」调整",
      },
    ]
    : [
      {
        name: "工作流总数",
        value: state.workflows.length,
        badge: badge("本地 ComfyUI", "local"),
        desc: "已发布的本地工作流；可在右侧直接导入新的 API JSON。",
        meta: `视频 ${videos.length} 个 · 图片 ${images.length} 个 · 其他 ${otherWfs.length} 个`,
      },
      {
        name: "视频工作流",
        value: videos.length,
        desc: "支持长视频的工作流可通过端口启用分段生成。",
        meta: "Seedance 异步协议",
      },
      {
        name: "图片工作流",
        value: images.length,
        desc: "图片生成与编辑工作流，只能绑定图片端口。",
        meta: "OpenAI Images 协议",
      },
      {
        name: "文件完整性",
        value: missingFiles ? `${missingFiles} 个缺失` : "完整",
        tone: missingFiles ? "warn" : "ok",
        badge: badge(missingFiles ? "需要补齐" : "可用", missingFiles ? "warn" : "ok"),
        desc: "检查工作流引用的模型与节点文件；缺失时任务会在运行阶段失败。",
        meta: missingFiles ? "请补齐模型或节点文件" : "引用的文件均在位",
      },
    ];
  view.innerHTML = `
    <div class="base-layout lib-layout">
      <div class="base-main" id="lib-main"></div>
      <aside class="base-side wide" id="lib-import"></aside>
    </div>`;
  const scanPanel = fixedSource === "runninghub" ? "" : `
    <div class="card" style="padding:14px 18px;margin:14px 0 0;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
      <div>
        <div class="card-title">工作流探测</div>
        <div class="card-sub">扫描 ComfyUI 的 user\\default\\workflows；UI 工作流自动转 API，只处理新增或改动过的文件</div>
      </div>
      <button class="btn primary" id="btn-wf-scan" type="button">探测新增工作流</button>
    </div>`;
  $("#lib-main").innerHTML = sectionHead("工作流概览",
    fixedSource === "runninghub"
      ? "RunningHub 工作流在云端执行；这里管理云端工作流与超分/插帧使用的云端 ID，导入入口在右侧。"
      : "本地 ComfyUI 工作流在这里集中管理；导入后会自动解析映射并发布，右侧可上传新的 API JSON。")
    + overviewTiles(libTiles) + scanPanel + `
    <div class="card" style="padding:0;margin-top:14px">
      <div class="wf-group-head">
        <span class="wf-group-badge">视频</span>
        <span class="wf-group-sub">Seedance 异步协议 · 共 ${videos.length} 个</span>
      </div>
      <div class="table-wrap" style="border-left:0;border-right:0;border-bottom:0;border-radius:0">
        <table class="wf-table">
          <thead><tr><th>名称 / ID</th><th title="本机 ComfyUI 或云端 RunningHub">来源</th><th title="取自「传出」映射：标准槽位实际连到的工作流字段">能力</th><th title="已发布 / 已归档">状态</th><th title="工作流引用的模型与节点文件是否在位">文件</th><th></th></tr></thead>
          <tbody id="wf-video-tbody"></tbody>
        </table>
      </div>
    </div>
    <div class="card" style="padding:0;margin-top:14px">
      <div class="wf-group-head">
        <span class="wf-group-badge image">图片</span>
        <span class="wf-group-sub">OpenAI Images 同步协议 · 共 ${images.length} 个</span>
      </div>
      <div class="table-wrap" style="border-left:0;border-right:0;border-bottom:0;border-radius:0">
        <table class="wf-table">
          <thead><tr><th>名称 / ID</th><th title="本机 ComfyUI 或云端 RunningHub">来源</th><th title="取自「传出」映射：标准槽位实际连到的工作流字段">能力</th><th title="已发布 / 已归档">状态</th><th title="工作流引用的模型与节点文件是否在位">文件</th><th></th></tr></thead>
          <tbody id="wf-image-tbody"></tbody>
        </table>
      </div>
    </div>
    <div class="card" style="padding:0;margin-top:14px">
      <div class="wf-group-head">
        <span class="wf-group-badge other">功能</span>
        <span class="wf-group-sub">超分 / 插帧引擎 · 共 ${others.length + otherWfs.length} 个</span>
      </div>
      <div class="table-wrap" style="border-left:0;border-right:0;border-bottom:0;border-radius:0">
        <table class="wf-table">
          <thead><tr><th>名称 / ID</th><th title="本机 ComfyUI 或云端 RunningHub">来源</th><th title="取自「传出」映射：标准槽位实际连到的工作流字段">能力</th><th title="已发布 / 已归档">状态</th><th title="工作流引用的模型与节点文件是否在位">文件</th><th></th></tr></thead>
          <tbody id="wf-other-tbody"></tbody>
        </table>
      </div>
      <div class="hint" style="padding:0 18px 14px">${fixedSource === "runninghub"
        ? "超分/插帧使用云端工作流，workflow_id 与参数在「端口管理 → 超分 / 插帧」标签调整。"
        : "RTX 条目可点「修复」自动部署节点、nvvfx 依赖与工作流；超分/插帧参数在「端口管理 → 超分 / 插帧」标签调整。"}</div>
    </div>
    <div class="hint" style="margin-top:10px">重命名会同时更新旧版 WebUI 显示名称；「导出」会生成可迁移的 JSON（含映射与工作流文件内容）。「修复」会自动检查缺失模型与节点，按 data/model_sources.json / ComfyUI Manager 清单下载或安装；RTX 超分/补帧为内置工作流，不支持重命名与删除。</div>
  `;

  // 能力列的统计来源：wf.mapping 就是「传出」映射（标准槽位 → 工作流字段）
  const CAP_NAMES = {
    prompt: "提示词", negative_prompt: "负向", resolution: "分辨率",
    megapixels: "像素", duration: "时长", seed: "种子",
    images: "参考图", videos: "参考视频", audios: "参考音频",
    switch: "切换", save: "输出", first_frame: "首帧", last_frame: "尾帧",
  };
  const mappingCaps = (wf) => {
    const map = wf.mapping || {};
    const count = (key) => (Array.isArray(map[key]) ? map[key].length : 0);
    const tags = [];
    for (const [key, val] of Object.entries(map)) {
      if (!Array.isArray(val) || !val.length) continue;
      tags.push(CAP_NAMES[key] || key);
    }
    return { total: tags.length, images: count("images"), audios: count("audios"), videos: count("videos"), tags };
  };

  function rowHtml(wf) {
    const caps = wf.capabilities || {};
    const files = wf.files || [];
    const missing = files.filter((f) => f.kind !== "ui_file" && !f.exists);
    const isOther = wf.type === "other";
    // RTX 超分/补帧是内置工作流，不提供重命名和删除
    const isRtxBuiltin = isOther && /rtx/i.test(String(wf.variant || "") + " " + String(wf.id || ""));
    const capsLine = isOther
      ? (caps.label || "超分 / 插帧")
      : ((wf.type || "video") === "image"
        ? (caps.edit ? "支持编辑" : "仅生成")
        : `${caps.long_video ? "支持长视频" : "不支持长视频"} · ${caps.edit ? "支持编辑" : "仅生成"}`);
    return `<tr>
        <td>
          <div class="wf-name" style="font-weight:600" title="${esc(wf.name)}">${esc(wf.name)}${workflowTypeText(wf) ? `<span class="gen-type">（${esc(workflowTypeText(wf))}）</span>` : ""}</div>
          <div class="mono faint wf-id" title="${esc(wf.id)}">${esc(wf.id)}</div>
          ${wf.variant_group ? `<div class="small faint wf-variant" title="${esc(wf.variant_group + " / " + (wf.variant || "standard"))}">${esc(wf.variant_group)} / ${esc(wf.variant || "standard")}</div>` : ""}
        </td>
        <td>${sourceBadge(wf.backend)}</td>
        <td class="small wf-caps">
          ${isOther
            ? `<div>${esc(caps.label || "超分 / 插帧")}</div><div class="faint">超分 / 插帧引擎</div>`
            : (() => {
                const mc = mappingCaps(wf);
                if (!mc.total) {
                  return `<div class="faint">未配置传出映射</div>`;
                }
                const hasMedia = (mc.images + mc.audios + mc.videos) > 0;
                const media = hasMedia
                  ? `图${mc.images} · 音${mc.audios} · 视频${mc.videos}`
                  : `共 ${mc.total} 项参数`;
                const shown = mc.tags.slice(0, 5);
                const rest = mc.tags.length - shown.length;
                return `<div class="cap-media">${media}</div>
                  <div class="faint">${shown.join(" · ")}${rest > 0 ? ` +${rest}` : ""}</div>`;
              })()}
        </td>
        <td>${wf.archived ? badge("已归档", "off") : badge("已发布", "ok")}${wf.cloud && wf.cloud.workflow_id ? `<div class="small mono faint wf-status-id" title="${esc(wf.cloud.workflow_id)}">${esc(wf.cloud.workflow_id)}</div>` : ""}</td>
        <td class="small wf-file">${missing.length ? badge(missing.length + " 个缺失", "err") : badge("完整", "ok")}<div class="mono faint">${esc(files[0] ? files[0].path : (wf.backend === "comfyui" ? "-" : "云端引用"))}</div></td>
        <td class="right">
          <div class="row-actions" style="justify-content:flex-end">
            ${wf.repair ? `<button class="btn sm" data-wf-repair="${esc(wf.repair)}">修复</button>`
              : (wf.backend === "comfyui" ? `<button class="btn sm" data-wf-fix="${esc(wf.id)}" title="自动检查并下载缺失模型、安装缺失节点">修复</button>` : "")}
            <button class="btn sm" data-wf-detail="${esc(wf.id)}">详情</button>
            ${isRtxBuiltin ? "" : `<button class="btn sm" data-wf-rename="${esc(wf.id)}">重命名</button>`}
            <button class="btn sm" data-wf-export="${esc(wf.id)}">导出</button>
            ${isRtxBuiltin ? "" : `<button class="btn sm danger" data-wf-delete="${esc(wf.id)}">删除</button>`}
          </div>
        </td>
      </tr>`;
  }

  function otherRowHtml(item) {
    return `<tr>
        <td>
          <div class="wf-name" style="font-weight:600">${esc(item.name)}</div>
          <div class="mono faint wf-id" title="${esc(item.idText)}">${esc(item.idText)}</div>
        </td>
        <td>${sourceBadge(fixedSource)}</td>
        <td class="small wf-caps">
          <div>${esc(item.caps)}</div>
          <div class="faint">${esc(item.kindLabel)}</div>
        </td>
        <td>${badge(item.statusText, item.statusTone)}</td>
        <td class="small wf-file"><span class="faint">${esc(item.fileText)}</span></td>
        <td class="right">
          <div class="row-actions" style="justify-content:flex-end">
            <button class="btn sm" data-open-ports-tab="upscale">设置</button>
          </div>
        </td>
      </tr>`;
  }

  function drawRows() {
    $("#wf-video-tbody").innerHTML = videos.map(rowHtml).join("")
      || `<tr><td colspan="6"><div class="empty">暂无视频工作流</div></td></tr>`;
    $("#wf-image-tbody").innerHTML = images.map(rowHtml).join("")
      || `<tr><td colspan="6"><div class="empty">暂无图片工作流</div></td></tr>`;
    const otherRows = fixedSource === "runninghub"
      ? others.map(otherRowHtml).join("")
      : otherWfs.map(rowHtml).join("");
    $("#wf-other-tbody").innerHTML = otherRows
      || `<tr><td colspan="6"><div class="empty">暂无其他类别工作流</div></td></tr>`;
    bindWorkflowActions();
  }

  function bindWorkflowActions() {
    $$("[data-open-ports-tab]").forEach((node) => node.addEventListener("click", () => {
      const tab = node.dataset.openPortsTab || "ports";
      location.hash = tab === "upscale" ? "#/ports-upscale" : "#/ports";
    }));
    $$("[data-wf-repair]").forEach((node) => node.addEventListener("click", async () => {
      const action = node.dataset.wfRepair;
      const label = node.textContent;
      node.disabled = true;
      node.textContent = "修复中…";
      try {
        const data = await api("/repair/" + encodeURIComponent(action), { method: "POST" });
        showRepairResult(data);
        await renderWorkflows(workflowLibHost || $("#view"), fixedSource);
      } catch (err) {
        toast(err.message, "err");
      } finally {
        node.disabled = false;
        node.textContent = label;
      }
    }));
    $$("[data-wf-fix]").forEach((node) => node.addEventListener("click", async () => {
      const workflowId = node.dataset.wfFix;
      const label = node.textContent;
      node.disabled = true;
      node.textContent = "检查中…";
      try {
        const start = await api("/workflows/" + encodeURIComponent(workflowId) + "/repair", { method: "POST" });
        if (!start.ok) throw new Error(start.error || "无法开始修复");
        toast("修复任务已开始，可离开此页面等待完成", "ok");
        let job = null;
        while (true) {
          await new Promise((resolve) => setTimeout(resolve, 2000));
          const data = await api("/repair/status?job=" + encodeURIComponent(start.job_id));
          job = data.job || null;
          if (!job) break;
          node.textContent = `修复中 ${job.progress || 0}%`;
          if (job.status !== "running") break;
        }
        if (job) {
          showRepairResult({
            ...job,
            title: job.ok ? "工作流修复完成" : "工作流修复未完成",
          });
        }
        await renderWorkflows(workflowLibHost || $("#view"), fixedSource);
      } catch (err) {
        toast(err.message, "err");
      } finally {
        node.disabled = false;
        node.textContent = label;
      }
    }));
    $$("[data-wf-detail]").forEach((node) => node.addEventListener("click", () => openWorkflowDetail(node.dataset.wfDetail)));
    $$("[data-wf-rename]").forEach((node) => node.addEventListener("click", () => openRenameWorkflow(node.dataset.wfRename)));
    $$("[data-wf-export]").forEach((node) => node.addEventListener("click", async () => {
      try {
        const data = await api("/export/workflow/" + encodeURIComponent(node.dataset.wfExport));
        downloadJson(data, node.dataset.wfExport + ".json");
        toast("工作流已导出为 JSON", "ok");
      } catch (err) {
        toast(err.message, "err");
      }
    }));
    $$("[data-wf-delete]").forEach((node) => node.addEventListener("click", async () => {
      const id = node.dataset.wfDelete;
      try {
        await api("/workflows/" + encodeURIComponent(id), { method: "DELETE" });
        toast("工作流已删除", "ok");
        await renderWorkflows(workflowLibHost || $("#view"), fixedSource);
      } catch (err) {
        toast(err.message, "err");
      }
    }));
  }

  const scanButton = $("#btn-wf-scan");
  if (scanButton) scanButton.addEventListener("click", async () => {
    scanButton.disabled = true;
    scanButton.textContent = "探测中…";
    try {
      const data = await api("/workflows/scan", {
        method: "POST",
        body: { import: true, bind_ports: true, sync_updream: true, start_ports: true },
      });
      showWorkflowScanResult(data);
      await renderWorkflows(workflowLibHost || $("#view"), fixedSource);
    } catch (err) {
      toast(err.message, "err");
      scanButton.disabled = false;
      scanButton.textContent = "探测新增工作流";
    }
  });

  drawRows();
  await renderImport($("#lib-import"), fixedSource);
}

function showWorkflowScanResult(data) {
  const imported = data.imported || [];
  const failed = data.failed || [];
  const skipped = data.skipped || [];
  const portMap = {};
  (data.ports || []).forEach((item) => { portMap[item.workflow_id] = item.id; });
  const importedRows = imported.map((item) => `<tr>
      <td>${esc(item.name)}</td>
      <td class="mono small">${esc(item.id)}</td>
      <td class="mono">${esc(portMap[item.id] || "-")}</td>
    </tr>`).join("");
  const failedRows = failed.map((item) => `<tr>
      <td class="mono small" style="word-break:break-all">${esc(item.file)}</td>
      <td class="small">${esc(item.error)}</td>
    </tr>`).join("");
  const skippedRows = skipped.map((item) => `<tr>
      <td class="mono small" style="word-break:break-all">${esc(item.file)}</td>
      <td class="small muted">${esc(item.reason)}</td>
    </tr>`).join("");
  openModal({
    title: "工作流探测结果",
    wide: true,
    body: `<div class="hint">扫描 ${data.scanned || 0} 个 · 新增导入 ${imported.length} 个 · 跳过 ${skipped.length} 个 · 待手动导出 ${failed.length} 个</div>
      ${imported.length ? `<div class="card-sub" style="margin-top:12px">已导入并自动建端口</div>
        <div class="table-wrap"><table><thead><tr><th>名称</th><th>工作流 ID</th><th>端口</th></tr></thead><tbody>${importedRows}</tbody></table></div>` : ""}
      ${failed.length ? `<div class="card-sub" style="margin-top:12px">需要手动导出 API 格式</div>
        <div class="table-wrap"><table><thead><tr><th>文件</th><th>原因</th></tr></thead><tbody>${failedRows}</tbody></table></div>
        <div class="hint" style="margin-top:8px">原始文件副本：<span class="mono">${esc(data.need_api_dir || "-")}</span><br>
        在 ComfyUI 里「导出（API）」后，把 JSON 放进 <span class="mono">${esc(data.inbox || "-")}</span>，再点一次探测即可自动导入。</div>` : ""}
      ${skipped.length ? `<details style="margin-top:12px"><summary class="small muted">查看跳过项（${skipped.length}）</summary>
        <div class="table-wrap"><table><thead><tr><th>文件</th><th>原因</th></tr></thead><tbody>${skippedRows}</tbody></table></div></details>` : ""}`,
    footer: `<button class="btn primary" data-close="1">知道了</button>`,
  });
}

const REPAIR_STATUS = {
  ok: ["正常", "ok"],
  deployed: ["已部署", "info"],
  installed: ["已安装", "ok"],
  missing: ["缺失", "off"],
  warn: ["提示", "warn"],
  error: ["失败", "err"],
};

function showRepairResult(data) {
  const steps = data.steps || [];
  const rows = steps.map((step) => {
    const [text, tone] = REPAIR_STATUS[step.status] || [step.status || "-", ""];
    return `<div style="display:flex;gap:10px;align-items:flex-start">
      <div style="min-width:92px">${badge(text, tone)}</div>
      <div style="flex:1">
        <div>${esc(step.label || step.key || "")}</div>
        <div class="small faint mono" style="word-break:break-all">${esc(step.detail || "")}</div>
      </div>
    </div>`;
  }).join("");
  openModal({
    title: data.title || (data.ok ? "修复完成" : "修复未完成"),
    body: `${data.package ? `<div class="small muted" style="margin-bottom:10px">修复包：<span class="mono">${esc(data.package)}</span></div>` : ""}
      <div style="display:flex;flex-direction:column;gap:10px">${rows || '<div class="empty">没有执行步骤</div>'}</div>`,
    footer: `<button class="btn primary" data-close="1">知道了</button>`,
  });
}

function openRenameWorkflow(workflowId) {
  const wf = (state.workflows || []).find((item) => item.id === workflowId);
  const body = `<div class="field"><label>工作流 ID</label><input type="text" value="${esc(workflowId)}" readonly></div>
    <div class="field"><label>新名称</label><input id="rename-value" type="text" value="${esc(wf ? wf.name : "")}"></div>`;
  const modal = openModal({
    title: "重命名工作流",
    body,
    footer: `<button class="btn ghost" data-close="1">取消</button><button class="btn primary" id="rename-save">保存</button>`,
  });
  $("#rename-value", modal).focus();
  $("#rename-save", modal).addEventListener("click", async () => {
    try {
      const name = $("#rename-value", modal).value.trim();
      if (!name) throw new Error("名称不能为空");
      await api("/workflows/" + encodeURIComponent(workflowId) + "/rename", { method: "POST", body: { name } });
      toast("已重命名", "ok");
      closeModal();
      await renderWorkflows(workflowLibHost || $("#view"), workflowLibSource || "comfyui");
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function openWorkflowDetail(workflowId) {
  try {
    const data = await api("/workflows/" + encodeURIComponent(workflowId));
    const wf = data.workflow || {};
    const summary = data.summary || {};
    const registry = data.registry || {};
    const caps = summary.capabilities || {};
    const isImage = (wf.type || "video") === "image";
    const capText = wf.type === "other"
      ? (caps.label || "超分 / 插帧")
      : [
        "图 " + (caps.max_images || 0),
        "音 " + (caps.max_audios || 0),
        "视频 " + (caps.max_videos || 0),
        isImage ? "" : (caps.long_video ? "支持长视频" : "不支持长视频"),
        caps.edit ? "支持编辑" : "仅生成",
      ].filter(Boolean).join(" · ");
    const nodeOptions = data.node_options || {};
    const MAP_LABELS = {
      prompt_node: "提示词节点", prompt_field: "提示词字段",
      negative_prompt_node: "负向提示词节点", negative_prompt_field: "负向提示词字段",
      ref_image_nodes: "参考图节点", ref_audio_nodes: "参考音频节点", ref_video_nodes: "参考视频节点",
      resolution_node: "分辨率节点", resolution_field: "分辨率字段",
      resolution_ratio_field: "比例字段", ratio_labels: "比例标签",
      dimension_node: "宽高节点", width_field: "宽字段", height_field: "高字段",
      megapixels_node: "像素节点", megapixels_field: "像素字段",
      resolution_mp_field: "分辨率像素字段", resolution_mp_map: "像素映射",
      secondary_resolution_node: "次级分辨率节点", secondary_megapixels_ratio: "次级像素比例",
      default_resolution: "默认分辨率", default_megapixels: "默认像素",
      duration_node: "时长节点", duration_field: "时长字段", duration_unit: "时长单位", fps: "帧率",
      seed_node: "种子节点", seed_field: "种子字段",
      save_node: "输出节点", expand_switch_node: "扩展开关节点",
      postprocess: "后处理",
    };
    const NODE_KEYS = new Set([
      "prompt_node", "negative_prompt_node", "resolution_node", "dimension_node",
      "megapixels_node", "secondary_resolution_node", "duration_node", "seed_node",
      "save_node", "expand_switch_node",
    ]);
    const LIST_KEYS = new Set(["ref_image_nodes", "ref_audio_nodes", "ref_video_nodes"]);
    const FIELD_PARENTS = {
      prompt_field: "prompt_node",
      negative_prompt_field: "negative_prompt_node",
      resolution_field: "resolution_node",
      resolution_ratio_field: "resolution_node",
      megapixels_field: "resolution_node",
      resolution_mp_field: "resolution_node",
      width_field: "dimension_node",
      height_field: "dimension_node",
      duration_field: "duration_node",
      seed_field: "seed_node",
    };
    const FIELD_DEFAULTS = {
      prompt_field: ["prompt", "text", "value"],
      negative_prompt_field: ["negative_prompt", "negative", "text"],
      resolution_field: ["aspect_ratio", "resolution", "value"],
      resolution_ratio_field: ["aspect_ratio"],
      megapixels_field: ["megapixels", "select"],
      resolution_mp_field: ["megapixels"],
      width_field: ["width"],
      height_field: ["height"],
      duration_field: ["length", "duration", "frames", "value"],
      seed_field: ["noise_seed", "seed"],
    };
    const fieldLabel = (key) => `<label>${esc(MAP_LABELS[key] || key)}${MAP_LABELS[key] ? ` <span class="mono faint">${esc(key)}</span>` : ""}</label>`;
    const nodeOptionTags = (nodes, value) => {
      const has = nodes.some((node) => String(node.id) === String(value));
      return `<option value="">不启用</option>
        ${value && !has ? `<option value="${esc(value)}" selected>${esc(value)}（文件外）</option>` : ""}
        ${nodes.map((node) => `<option value="${esc(node.id)}" ${String(node.id) === String(value) ? "selected" : ""}>${esc(node.id)} · ${esc(node.title || node.class_type)}</option>`).join("")}`;
    };
    const nodeInputs = (nodes, nodeId) => {
      const node = nodes.find((item) => String(item.id) === String(nodeId));
      return (node && node.inputs) || [];
    };
    const fieldOptionTags = (fields, value) => {
      const has = fields.includes(String(value));
      return `<option value="">不设置</option>
        ${value && !has ? `<option value="${esc(value)}" selected>${esc(value)}（当前）</option>` : ""}
        ${fields.map((field) => `<option value="${esc(field)}" ${String(field) === String(value) ? "selected" : ""}>${esc(field)}</option>`).join("")}`;
    };
    const listField = (key, value, nodes) => {
      const values = Array.isArray(value) ? value : [];
      if (!nodes.length) {
        return `<div class="field" style="grid-column:1/-1">${fieldLabel(key)}<input data-map-key="${esc(key)}" type="text" value="${esc(values.join(", "))}" placeholder="节点 ID，逗号分隔"></div>`;
      }
      const rows = values.map((id) => `<div class="row-actions" data-map-row="1" style="flex-wrap:nowrap;margin-bottom:6px">
        <select data-map-list-select="${esc(key)}" style="flex:1">${nodeOptionTags(nodes, id)}</select>
        <button type="button" class="btn sm" data-map-row-remove>移除</button>
      </div>`).join("");
      return `<div class="field" style="grid-column:1/-1">${fieldLabel(key)}
        <div data-map-list-box="${esc(key)}">${rows}</div>
        <div><button type="button" class="btn sm" data-map-row-add="${esc(key)}">添加节点</button></div>
      </div>`;
    };
    const mapField = (key, value, nodes, source) => {
      if (LIST_KEYS.has(key)) return listField(key, value, nodes);
      if (NODE_KEYS.has(key)) {
        return `<div class="field">${fieldLabel(key)}${nodes.length
          ? `<select data-map-key="${esc(key)}" data-map-node-select="${esc(key)}">${nodeOptionTags(nodes, value)}</select>`
          : `<input data-map-key="${esc(key)}" type="text" value="${esc(value == null ? "" : value)}">`}</div>`;
      }
      if (FIELD_PARENTS[key]) {
        const fields = nodes.length ? nodeInputs(nodes, source[FIELD_PARENTS[key]]) : [];
        return `<div class="field">${fieldLabel(key)}${fields.length
          ? `<select data-map-key="${esc(key)}" data-map-field-select="${esc(key)}" data-map-parent="${esc(FIELD_PARENTS[key])}">${fieldOptionTags(fields, value)}</select>`
          : `<input data-map-key="${esc(key)}" type="text" value="${esc(value == null ? "" : value)}">`}</div>`;
      }
      if (Array.isArray(value)) {
        return `<div class="field">${fieldLabel(key)}<input data-map-key="${esc(key)}" type="text" value="${esc(value.join(", "))}" placeholder="逗号分隔"></div>`;
      }
      if (value && typeof value === "object") {
        return `<div class="field" style="grid-column:1/-1">${fieldLabel(key)}<textarea data-map-key="${esc(key)}" class="mono" rows="4">${esc(JSON.stringify(value, null, 2))}</textarea></div>`;
      }
      return `<div class="field">${fieldLabel(key)}<input data-map-key="${esc(key)}" type="text" value="${esc(value == null ? "" : value)}"></div>`;
    };
    const mapScopes = [{ key: "", label: "基础映射", mapping: wf.mapping || {} }]
      .concat(Object.entries(wf.variants || {}).map(([name, variant]) => ({
        key: name, label: "变体 · " + name, mapping: (variant || {}).mapping || {},
      })));
    const firstFilled = Math.max(0, mapScopes.findIndex(
      (scope) => Object.keys(scope.mapping || {}).length));
    const mappingHtml = mapScopes.map((scope, index) => {
      const source = scope.mapping || {};
      const nodes = nodeOptions[scope.key] || [];
      const keys = [
        ...Object.keys(MAP_LABELS).filter((key) => key in source),
        ...Object.keys(source).filter((key) => !(key in MAP_LABELS)),
      ];
      return `<details class="map-scope" data-map-scope-box="${esc(scope.key)}" ${index === firstFilled ? "open" : ""}>
        <summary>${esc(scope.label)} <span class="small muted">${keys.length} 个槽位 · ${nodes.length} 个节点</span></summary>
        ${keys.length ? `<div class="grid cols-3" style="margin-top:10px">${keys.map((key) => mapField(key, source[key], nodes, source)).join("")}</div>` : `<div class="empty" style="margin-top:8px">该范围没有映射槽位</div>`}
        ${keys.length ? `<div style="display:flex;justify-content:flex-end;margin-top:8px"><button class="btn sm primary" data-map-save="${esc(scope.key)}">保存映射</button></div>` : ""}
      </details>`;
    }).join("");
    const mapping = summary.mapping || {};
    const files = summary.files || [];
    const inspect = data.file_inspect || {};
    const slotCounts = Object.entries(mapping).filter(([, v]) => Array.isArray(v) && v.length)
      .map(([key, v]) => `${key}: ${v.length}`).join(" · ") || "无槽位";
    const fileRows = files.map((file) => `<tr>
      <td class="mono small">${esc(file.path)}</td>
      <td>${esc(file.kind || "")}${file.variant ? " / " + esc(file.variant) : ""}</td>
      <td>${file.exists ? badge("存在", "ok") : badge("缺失", "err")}</td>
      <td class="small">${fmtBytes(file.size)}</td>
    </tr>`).join("");
    const classRows = Object.entries(inspect.class_types || {})
      .map(([name, count]) => `<span class="badge">${esc(name)} × ${count}</span>`).join(" ") || "-";
    const tuning = data.tuning || null;
    const tuningSettings = data.tuning_settings || {};
    const tuningValues = Object.assign({}, (tuning && tuning.defaults) || {},
      (tuningSettings && tuningSettings.values) || {});
    const tuningLevel = Math.min((tuning && tuning.levels ? tuning.levels.length : 5),
      Math.max(1, Number(tuningSettings.level) || 3));
    const tuneFieldHtml = (field) => {
      const value = tuningValues[field.key] !== undefined ? tuningValues[field.key] : "";
      const attrs = `data-tune-key="${esc(field.key)}" data-tune-type="${esc(field.type || "text")}"`;
      let input;
      if (field.type === "select") {
        input = `<select ${attrs}>${(field.options || []).map((opt) =>
          `<option value="${esc(opt)}"${String(opt) === String(value) ? " selected" : ""}>${esc(opt)}</option>`).join("")}</select>`;
      } else if (field.type === "number") {
        const step = field.step ? ` step="${esc(field.step)}"` : (field.integer ? ' step="1"' : ' step="any"');
        input = `<input type="number"${field.min !== undefined ? ` min="${esc(field.min)}"` : ""}${field.max !== undefined ? ` max="${esc(field.max)}"` : ""}${step} ${attrs} value="${esc(value)}">`;
      } else {
        input = `<input type="text" ${attrs} value="${esc(value)}">`;
      }
      return `<div class="field"><label>${esc(field.label || field.key)}</label>${input}${
        field.help ? `<div class="hint">${esc(field.help)}</div>` : ""}</div>`;
    };
    const tuningHtml = tuning ? `
      <div class="section-title">${esc(tuning.title || "质量 / 速度")} <span class="line"></span></div>
      <div class="small muted" style="margin-bottom:8px">${esc(tuning.note || "")}</div>
      <div class="tune-slider-box">
        <input id="wf-tune-level" type="range" min="1" max="${(tuning.levels || []).length}" step="1" value="${tuningLevel}">
        <div class="tune-scale" id="wf-tune-scale">
          ${(tuning.levels || []).map((item, index) => `<span data-tune-level="${index + 1}" class="${index + 1 === tuningLevel ? "active" : ""}">${esc(item.label || index + 1)}</span>`).join("")}
        </div>
        <div class="hint" id="wf-tune-hint">${esc(((tuning.levels || [])[tuningLevel - 1] || {}).hint || "")}</div>
      </div>
      <div class="grid cols-3" id="wf-tune-fields">${(tuning.fields || []).map(tuneFieldHtml).join("")}</div>
      <div style="display:flex;justify-content:flex-end;margin-top:8px">
        <button class="btn primary" id="wf-tune-save">保存调节</button>
      </div>` : "";
    const body = `
      <dl class="kv">
        <dt>ID</dt><dd class="mono">${esc(wf.id || "")}</dd>
        <dt>名称</dt><dd>${esc(wf.name || "")}</dd>
        <dt>类型 / 来源</dt><dd>${typeBadge(wf.type || "")} ${sourceBadge(wf.backend || "")}</dd>
        <dt>变体</dt><dd>${esc((wf.variant_group || "") + " / " + (wf.variant || "standard"))}</dd>
        <dt>描述</dt><dd>${esc(wf.description || "-")}</dd>
        <dt>能力</dt><dd>${esc(capText)}</dd>
        <dt>云端配置</dt><dd class="mono">${esc((summary.cloud || {}).workflow_id || "未配置")} / ${esc((summary.cloud || {}).endpoint_type || "")} / ${esc((summary.cloud || {}).instance_type || "")}</dd>
        <dt>引用端口</dt><dd>${(data.ports || []).map((id) => badge(id, "info")).join(" ") || "-"}</dd>
        <dt>归档状态</dt><dd>${registry.archived ? badge("已归档", "off") : badge("已发布", "ok")}</dd>
      </dl>
      <div class="section-title">能力设置 <span class="line"></span></div>
      <div class="small muted" style="margin-bottom:8px">自动识别可能不准，可手动覆盖参考素材上限与能力开关；保存后立即刷新工作流列表。</div>
      <div class="grid cols-3">
        <div class="field"><label>参考图上限</label><input id="wf-cap-images" type="number" min="0" max="99" value="${esc(caps.max_images || 0)}"></div>
        <div class="field"><label>参考音频上限</label><input id="wf-cap-audios" type="number" min="0" max="99" value="${esc(caps.max_audios || 0)}"></div>
        <div class="field"><label>参考视频上限</label><input id="wf-cap-videos" type="number" min="0" max="99" value="${esc(caps.max_videos || 0)}"></div>
      </div>
      <div style="display:flex;gap:20px;flex-wrap:wrap;align-items:center">
        ${isImage ? "" : `<label class="check-line"><input id="wf-cap-long" type="checkbox" ${caps.long_video ? "checked" : ""}> 支持长视频</label>`}
        <label class="check-line"><input id="wf-cap-edit" type="checkbox" ${caps.edit ? "checked" : ""}> 支持编辑</label>
      </div>
      <div style="display:flex;justify-content:flex-end;margin-top:4px">
        <button class="btn primary" id="wf-cap-save">保存能力</button>
      </div>
      ${tuningHtml}
      <div class="section-title">文件 <span class="line"></span></div>
      <div class="table-wrap"><table><thead><tr><th>路径</th><th>用途</th><th>状态</th><th>大小</th></tr></thead><tbody>${fileRows || `<tr><td colspan="4"><div class="empty">无文件（云端或 CLI 工作流）</div></td></tr>`}</tbody></table></div>
      <div class="section-title">映射槽位 <span class="line"></span></div>
      <div class="small muted">${esc(slotCounts)}</div>
      <div class="chip-list" style="margin-top:8px">${classRows}</div>
      <div class="section-title">UPdream 传入的数据槽位 <span class="line"></span></div>
      <div class="table-wrap" style="margin-top:8px"><table class="small">
        <thead><tr><th>UPdream 数据</th><th>含义</th><th>ComfyUI 对应槽位</th></tr></thead>
        <tbody>
          <tr><td class="mono">text / prompt</td><td>提示词</td><td class="mono">prompt_node / prompt_field</td></tr>
          <tr><td class="mono">images[]</td><td>参考图，按传入顺序</td><td class="mono">ref_image_nodes</td></tr>
          <tr><td class="mono">videos[]</td><td>参考视频，按传入顺序</td><td class="mono">ref_video_nodes</td></tr>
          <tr><td class="mono">audios[]</td><td>参考音频，按传入顺序</td><td class="mono">ref_audio_nodes</td></tr>
          <tr><td class="mono">ratio / aspect_ratio</td><td>画面比例</td><td class="mono">resolution_node / resolution_ratio_field</td></tr>
          <tr><td class="mono">resolution / megapixels</td><td>分辨率或像素上限</td><td class="mono">resolution_node / resolution_field / megapixels_field</td></tr>
          <tr><td class="mono">duration</td><td>视频时长</td><td class="mono">duration_node / duration_field</td></tr>
          <tr><td class="mono">seed</td><td>种子（请求携带时）</td><td class="mono">seed_node / seed_field</td></tr>
        </tbody>
      </table></div>
      <div class="small muted" style="margin-top:8px">UPdream 没传的槽位会保持工作流默认值；下面的节点下拉来自当前工作流文件，可直接选择对应槽位。</div>
      ${mappingHtml}
      ${inspect.ok === false ? `<div class="error-box" style="margin-top:12px">${esc(inspect.error || "工作流文件无法解析")}</div>` : ""}
      <div class="section-title">Registry <span class="line"></span></div>
      <pre class="json">${esc(shortJson(registry))}</pre>
    `;
    const modal = openModal({
      title: "工作流详情",
      body,
      wide: true,
      footer: `<button class="btn ghost" data-close="1">关闭</button>`,
    });
    $("#wf-cap-save", modal).addEventListener("click", async () => {
      const button = $("#wf-cap-save", modal);
      button.disabled = true;
      button.textContent = "保存中…";
      const payload = {
        max_images: Number($("#wf-cap-images", modal).value) || 0,
        max_audios: Number($("#wf-cap-audios", modal).value) || 0,
        max_videos: Number($("#wf-cap-videos", modal).value) || 0,
        edit: $("#wf-cap-edit", modal).checked,
      };
      if (!isImage) payload.long_video = $("#wf-cap-long", modal).checked;
      try {
        await api("/workflows/" + encodeURIComponent(workflowId) + "/capabilities",
          { method: "POST", body: payload });
        toast("能力设置已保存", "ok");
        closeModal();
        await renderWorkflows(workflowLibHost || $("#view"), workflowLibSource || "comfyui");
      } catch (err) {
        toast(err.message, "err");
        button.disabled = false;
        button.textContent = "保存能力";
      }
    });
    if (tuning) {
      const levelInput = $("#wf-tune-level", modal);
      const applyLevel = (level) => {
        const item = (tuning.levels || [])[level - 1] || {};
        Object.entries(item.values || {}).forEach(([key, value]) => {
          const input = modal.querySelector(`[data-tune-key="${key}"]`);
          if (input) input.value = value;
        });
        $$("#wf-tune-scale span", modal).forEach((span) => {
          span.classList.toggle("active", Number(span.dataset.tuneLevel) === level);
        });
        const hint = $("#wf-tune-hint", modal);
        if (hint) hint.textContent = item.hint || "";
      };
      levelInput.addEventListener("input", () => applyLevel(Number(levelInput.value) || 3));
      $("#wf-tune-save", modal).addEventListener("click", async () => {
        const button = $("#wf-tune-save", modal);
        button.disabled = true;
        const values = {};
        $$("#wf-tune-fields [data-tune-key]", modal).forEach((input) => {
          const key = input.dataset.tuneKey;
          if (input.dataset.tuneType === "number") {
            if (input.value !== "") values[key] = Number(input.value);
          } else {
            values[key] = input.value;
          }
        });
        try {
          await api(`/workflows/${encodeURIComponent(workflowId)}/tuning`,
            { method: "POST", body: { level: Number(levelInput.value) || 3, values } });
          toast("质量 / 速度调节已保存", "ok");
          button.textContent = "已保存";
          setTimeout(() => {
            button.textContent = "保存调节";
            button.disabled = false;
          }, 1200);
        } catch (err) {
          toast(err.message, "err");
          button.disabled = false;
        }
      });
    }
    const refreshFieldSelect = (fieldSelect) => {
      const scopeBox = fieldSelect.closest("[data-map-scope-box]");
      if (!scopeBox) return;
      const nodes = nodeOptions[scopeBox.dataset.mapScopeBox] || [];
      const parent = scopeBox.querySelector(
        `select[data-map-node-select="${fieldSelect.dataset.mapParent}"]`);
      const fields = nodeInputs(nodes, parent ? parent.value : "");
      const current = fieldSelect.value;
      fieldSelect.innerHTML = fieldOptionTags(fields, current);
      if (!current) {
        const preferred = (FIELD_DEFAULTS[fieldSelect.dataset.mapKey] || [])
          .find((field) => fields.includes(field));
        if (preferred) fieldSelect.value = preferred;
      }
    };
    $$("[data-map-node-select]", modal).forEach((select) => {
      select.addEventListener("change", () => {
        const scopeBox = select.closest("[data-map-scope-box]");
        $$("[data-map-field-select]", scopeBox).forEach((fieldSelect) => {
          if (fieldSelect.dataset.mapParent === select.dataset.mapNodeSelect) {
            fieldSelect.value = "";
            refreshFieldSelect(fieldSelect);
          }
        });
      });
    });
    modal.addEventListener("click", (event) => {
      const add = event.target.closest("[data-map-row-add]");
      if (add) {
        const scopeBox = add.closest("[data-map-scope-box]");
        const key = add.dataset.mapRowAdd;
        const nodes = nodeOptions[scopeBox.dataset.mapScopeBox] || [];
        const listBox = scopeBox.querySelector(`[data-map-list-box="${key}"]`);
        const row = document.createElement("div");
        row.className = "row-actions";
        row.dataset.mapRow = "1";
        row.style.cssText = "flex-wrap:nowrap;margin-bottom:6px";
        row.innerHTML = `<select data-map-list-select="${esc(key)}" style="flex:1">${nodeOptionTags(nodes, "")}</select>
          <button type="button" class="btn sm" data-map-row-remove>移除</button>`;
        listBox.appendChild(row);
        return;
      }
      const remove = event.target.closest("[data-map-row-remove]");
      if (remove) {
        const row = remove.closest("[data-map-row]");
        if (row) row.remove();
      }
    });
    $$("[data-map-save]", modal).forEach((button) => button.addEventListener("click", async () => {
      const scope = button.dataset.mapSave;
      const box = button.closest("[data-map-scope-box]");
      const original = ((scope ? ((wf.variants || {})[scope] || {}).mapping : wf.mapping) || {});
      const mapping = JSON.parse(JSON.stringify(original));
      let badKey = "";
      $$("[data-map-list-box]", box).forEach((listBox) => {
        const key = listBox.dataset.mapListBox;
        const values = $$("select", listBox).map((select) => select.value).filter(Boolean);
        if (values.length) mapping[key] = values; else delete mapping[key];
      });
      $$("[data-map-key]", box).forEach((input) => {
        const key = input.dataset.mapKey;
        const raw = input.value.trim();
        const old = original[key];
        if (Array.isArray(old)) {
          const list = raw ? raw.split(/[,，\s]+/).filter(Boolean) : [];
          if (list.length) mapping[key] = list; else delete mapping[key];
        } else if (old && typeof old === "object") {
          if (!raw) { delete mapping[key]; return; }
          try { mapping[key] = JSON.parse(raw); } catch (err) { badKey = key; }
        } else if (!raw) {
          delete mapping[key];
        } else if (typeof old === "number") {
          const num = Number(raw);
          if (Number.isNaN(num)) badKey = key; else mapping[key] = num;
        } else if (typeof old === "boolean") {
          mapping[key] = raw === "true" || raw === "1";
        } else {
          mapping[key] = raw;
        }
      });
      if (badKey) {
        toast("「" + (MAP_LABELS[badKey] || badKey) + "」格式不正确", "err");
        return;
      }
      button.disabled = true;
      button.textContent = "保存中…";
      try {
        await api("/workflows/" + encodeURIComponent(workflowId) + "/mapping",
          { method: "POST", body: { scope, mapping } });
        toast("映射槽位已保存", "ok");
        closeModal();
        await renderWorkflows(workflowLibHost || $("#view"), workflowLibSource || "comfyui");
      } catch (err) {
        toast(err.message, "err");
        button.disabled = false;
        button.textContent = "保存映射";
      }
    }));

  } catch (err) {
    toast(err.message, "err");
  }
}

/* ---------------- 模板中心 ---------------- */

const MAPPING_SLOTS = [
  ["prompt", "提示词", "prompt_node / prompt_field"],
  ["negative_prompt", "负向提示词", "negative_prompt_node / negative_prompt_field"],
  ["ratio / megapixels", "比例与像素", "resolution_node / resolution_field / megapixels_field"],
  ["width / height", "宽高", "dimension_node / width_field / height_field"],
  ["duration", "时长/帧数", "duration_node / duration_field / duration_unit"],
  ["seed", "种子", "seed_node / seed_field"],
  ["images", "参考图", "ref_image_nodes"],
  ["audios", "参考音频", "ref_audio_nodes"],
  ["save", "输出节点", "save_node"],
];

const PROMPT_CATEGORIES = {
  long: { label: "长视频拆段逻辑", kind: "long_video", media: "video",
          hint: "端口勾选「长视频」后，任务按这里选中的规则拆段。" },
  video: { label: "视频提示词优化", kind: "prompt", media: "video",
           hint: "端口开启「提示词优化」后，从下拉中选择这里维护的模板。" },
  image: { label: "图片提示词优化", kind: "prompt", media: "image",
           hint: "图片端口开启「提示词优化」后，从下拉中选择这里维护的模板。" },
};

const PROMPT_ROUTE_CATEGORY = {
  "prompts-longvideo": "long",
  "prompts-video": "video",
  "prompts-image": "image",
};

/* ---------------- LLM 端点（OpenAI 兼容，两处 LLM 共用） ---------------- */

async function loadLlmEndpoints() {
  const data = await api("/llm/endpoints");
  return data.endpoints || [];
}

function openLlmEndpointDialog(endpoint, onSaved) {
  const row = endpoint || { id: "", name: "", base_url: "", kind: "openai", builtin: false };
  const isComfy = (row.kind || "openai") === "comfyui";
  const isNew = !row.id;
  openModal({
    title: isNew ? "新增 OpenAI 兼容端点" : "编辑 LLM 端点",
    body: `
      <div class="field"><label>名称</label><input id="ep-name" type="text" value="${esc(row.name || "")}" placeholder="例如 RunningHub 云端 LLM"></div>
      ${isComfy ? `<div class="hint">ComfyUI 本地端点使用运行状态里的 ComfyUI 地址，不需要 Base URL 与 Key。</div>` : `
        <div class="field"><label>Base URL</label><input id="ep-url" type="text" value="${esc(row.base_url || "")}" placeholder="https://api.example.com/v1"></div>
        <div class="field"><label>API Key</label><input id="ep-key" type="password" value="" placeholder="${esc(row.api_key_set ? "已配置：" + (row.api_key_masked || "") + "，留空不变" : "可留空")}"></div>
      `}
      <div class="hint" id="ep-result">点击「测试并保存」：连接成功后才会加入可选列表。</div>
    `,
    footer: `<button class="btn ghost" data-close="1">取消</button><button class="btn primary" id="ep-save">测试并保存</button>`,
  });
  $("#ep-save").addEventListener("click", async () => {
    const name = $("#ep-name").value.trim();
    const baseUrl = $("#ep-url") ? $("#ep-url").value.trim() : "";
    const apiKey = $("#ep-key") ? $("#ep-key").value : "";
    if (!name) { $("#ep-result").textContent = "请填写名称"; return; }
    if (!isComfy && !baseUrl) { $("#ep-result").textContent = "请填写 Base URL"; return; }
    $("#ep-save").disabled = true;
    $("#ep-result").textContent = "测试中…";
    try {
      const result = await api("/llm/endpoints", {
        method: "POST",
        body: {
          id: row.id || "",
          name,
          kind: row.kind || "openai",
          base_url: baseUrl,
          api_key: apiKey,
          verify: true,
        },
      });
      if (!result.ok) {
        $("#ep-result").textContent = "测试未通过：" + (result.error || "无法连接");
        return;
      }
      toast("LLM 端点已保存", "ok");
      closeModal();
      if (onSaved) await onSaved(result.endpoints || []);
    } catch (err) {
      $("#ep-result").textContent = err.message;
    } finally {
      const button = $("#ep-save");
      if (button) button.disabled = false;
    }
  });
}

async function renderTemplates(view, prefetched) {
  const data = prefetched && prefetched.data ? prefetched.data : await api("/templates");
  state.templates = data.templates || {};
  let endpoints = (prefetched && prefetched.endpoints) || [];
  if (!endpoints.length) {
    try { endpoints = await loadLlmEndpoints(); } catch (err) { endpoints = []; }
  }
  const category = (prefetched && prefetched.category) || state.promptCategory || "video";
  state.promptCategory = category;
  const meta = PROMPT_CATEGORIES[category] || PROMPT_CATEGORIES.video;
  const items = (state.templates[meta.kind] || [])
    .filter((t) => t.media === "both" || t.media === meta.media || meta.kind === "long_video");
  const refresh = () => renderTemplates(view, { data: null, endpoints, category });
  const scrollY = window.scrollY;
  const restoreScroll = () => {
    const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    window.scrollTo(0, Math.min(scrollY, maxScroll));
  };
  if (!items.length) {
    view.innerHTML = `<div id="tpl-main"></div>`;
    $("#tpl-main", view).innerHTML = `
      ${sectionHead(meta.label, meta.hint)}
      <div class="card">
        <div class="empty">该分类还没有模板。</div>
        <div style="display:flex;justify-content:flex-end">
          <button class="btn sm" id="ptpl-new">新增模板</button>
        </div>
      </div>`;
    $("#ptpl-new").addEventListener("click", () => openTemplateCreate(meta.kind));
    restoreScroll();
    return;
  }
  const selectedId = items.some((t) => t.id === state.promptTemplateId)
    ? state.promptTemplateId : items[0].id;
  state.promptTemplateId = selectedId;
  const options = items.map((t) =>
    `<option value="${esc(t.id)}" ${t.id === selectedId ? "selected" : ""}>${esc(t.name || t.id)}${t.builtin ? "" : "（自定义）"}</option>`).join("");
  const tpl = items.find((t) => t.id === selectedId);
  const llmEndpoints = endpoints.filter((item) =>
    meta.kind !== "long_video" || (item.kind || "openai") !== "comfyui");
  const currentLlm = (tpl && tpl.llm_endpoint) || "";
  const knownLlm = new Set(llmEndpoints.map((item) => item.id));
  const llmOptions = `<option value="">跟随系统（运行环境 LLM）</option>`
    + llmEndpoints.map((item) =>
      `<option value="${esc(item.id)}" ${item.id === currentLlm ? "selected" : ""}>${esc(item.name || item.id)}</option>`).join("")
    + (currentLlm && !knownLlm.has(currentLlm)
      ? `<option value="${esc(currentLlm)}" selected>${esc(currentLlm)}（当前）</option>` : "");
  let content = "";
  if (tpl && tpl.file) {
    try {
      const res = await api("/templates/" + meta.kind + "/" + encodeURIComponent(tpl.id) + "/content");
      content = res.content || "";
    } catch (err) {
      content = "（读取失败：" + err.message + "）";
    }
  }
  // 等模板内容准备好后再一次性替换 DOM，避免切换分类时整块清空导致闪烁和滚动跳顶
  view.innerHTML = `<div id="tpl-main"></div>`;
  $("#tpl-main", view).innerHTML = `
    ${sectionHead(meta.label, meta.hint)}
    <div class="card">
      <div class="ptpl-toolbar">
        <span class="ptpl-toolbar-label">模板</span>
        <select id="ptpl-select">${options}</select>
        <div class="ptpl-toolbar-actions">
          <button class="btn sm" id="ptpl-new">新增模板</button>
          <button class="btn sm" id="ptpl-rename">重命名</button>
          <button class="btn sm danger" id="ptpl-del">删除模板</button>
        </div>
      </div>
      <div class="base-layout ptpl-layout">
        <div class="base-main">
          <div class="ptpl-editor-head">
            <label>模板内容</label>
            <span class="hint" id="ptpl-count">${content.length} 字符</span>
          </div>
          <textarea id="ptpl-content" class="ptpl-editor">${esc(content)}</textarea>
          <span class="hint">${tpl && tpl.file ? "文件：" + esc(tpl.file) : "参数模板"}</span>
        </div>
        <aside class="base-side">
          <div class="llm-side-panel">
            <div class="ptpl-side-head">LLM 设置</div>
            <select id="ptpl-llm">${llmOptions}</select>
            <div id="ptpl-llm-full"></div>
          </div>
          <div class="ptpl-meta">
            <div class="ptpl-side-head">模板信息</div>
            <div class="ptpl-meta-list">
              <div class="ptpl-meta-row"><span>分类</span><b>${esc(meta.label)}</b></div>
              <div class="ptpl-meta-row"><span>模板 ID</span><b>${esc(tpl.id)}</b></div>
              <div class="ptpl-meta-row"><span>来源</span><b>${tpl.builtin ? "内置模板" : "自定义模板"}</b></div>
              <div class="ptpl-meta-row"><span>文件</span><b class="mono">${esc(tpl.file || "参数模板")}</b></div>
            </div>
          </div>
        </aside>
      </div>
      <div class="ptpl-footer">
        <button class="btn ghost" id="ptpl-reload">重新读取</button>
        <button class="btn primary" id="ptpl-save">保存模板</button>
      </div>
    </div>
  `;
  const contentEl = $("#ptpl-content");
  const countEl = $("#ptpl-count");
  if (contentEl && countEl) {
    contentEl.addEventListener("input", () => {
      countEl.textContent = contentEl.value.length + " 字符";
    });
  }
  $("#ptpl-select").addEventListener("change", () => {
    state.promptTemplateId = $("#ptpl-select").value;
    refresh();
  });
  $("#ptpl-llm").addEventListener("change", async () => {
    const value = $("#ptpl-llm").value;
    try {
      await api("/templates/" + meta.kind + "/" + encodeURIComponent(selectedId), {
        method: "POST",
        body: { llm_endpoint: value, llm_model: "" },
      });
      if (tpl) {
        tpl.llm_endpoint = value;
        tpl.llm_model = "";
      }
      renderTemplateLlmPanel(tpl, llmEndpoints);
      toast(value ? "LLM 设置已保存" : "已改为跟随系统", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });
  renderTemplateLlmPanel(tpl, llmEndpoints);
  $("#ptpl-reload").addEventListener("click", () => refresh());
  $("#ptpl-new").addEventListener("click", () => openTemplateCreate(meta.kind));
  $("#ptpl-rename").addEventListener("click", async () => {
    if (!tpl) return;
    const next = (prompt("新的模板名称", tpl.name || tpl.id) || "").trim();
    if (!next || next === tpl.name) return;
    try {
      await api("/templates/" + meta.kind + "/" + encodeURIComponent(tpl.id), {
        method: "POST",
        body: { name: next },
      });
      toast("模板已重命名", "ok");
      await refresh();
    } catch (err) {
      toast(err.message, "err");
    }
  });
  $("#ptpl-save").addEventListener("click", async () => {
    try {
      const body = { name: (tpl && tpl.name) || selectedId, media: meta.media };
      const endpointId = $("#ptpl-llm") ? $("#ptpl-llm").value : "";
      body.llm_endpoint = endpointId;
      if (endpointId) {
        const modelEl = $("#ptpl-llm-model");
        if (modelEl) body.llm_model = modelEl.value;
        const numberField = (selector, key) => {
          const el = $(selector);
          if (!el) return;
          const raw = el.value.trim();
          body[key] = raw === "" ? null : Number(raw);
        };
        numberField("#ptpl-llm-temp", "llm_temperature");
        numberField("#ptpl-llm-maxtokens", "llm_max_tokens");
        numberField("#ptpl-llm-timeout", "llm_timeout");
        const unloadEl = $("#ptpl-llm-unload");
        if (unloadEl) body.llm_unload_after = unloadEl.checked;
      }
      await api("/templates/" + meta.kind + "/" + encodeURIComponent(selectedId), {
        method: "POST",
        body,
      });
      if (tpl && tpl.file) {
        await api("/templates/" + meta.kind + "/" + encodeURIComponent(selectedId) + "/content", {
          method: "POST",
          body: { content: $("#ptpl-content").value },
        });
      }
      toast("模板已保存", "ok");
      await refresh();
    } catch (err) {
      toast(err.message, "err");
    }
  });
  const delBtn = $("#ptpl-del");
  if (delBtn && tpl && tpl.builtin) {
    delBtn.disabled = true;
    delBtn.title = "内置模板不可删除；可重命名或改内容";
  }
  $("#ptpl-del").addEventListener("click", async () => {
    if (!tpl) return;
    if (tpl.builtin) {
      toast("内置模板不可删除，可重命名或改内容", "err");
      return;
    }
    let users = [];
    try {
      const portData = await api("/ports");
      users = (portData.ports || []).filter((p) => {
        const section = meta.kind === "prompt" ? p.enhancer
          : meta.kind === "upscale" ? p.upscale
          : meta.kind === "interp" ? p.interp : p.long_video;
        return (section || {}).template === tpl.id;
      });
    } catch (err) {}
    const portText = users.map((p) => p.id).join("、");
    const message = users.length
      ? "模板正在被端口 " + portText + " 使用。删除后这些端口会切回默认模板，确定继续？"
      : "确定删除模板 " + (tpl.name || tpl.id) + "？";
    if (!(await uiConfirm(message))) return;
    try {
      const res = await api("/templates/" + meta.kind + "/" + encodeURIComponent(tpl.id)
        + (users.length ? "?force=1" : ""), { method: "DELETE" });
      const detached = res && res.detached_ports ? res.detached_ports : [];
      toast(detached.length ? "模板已删除，端口 " + detached.join("、") + " 已切回默认模板" : "模板已删除", "ok");
      state.promptTemplateId = "";
      await refresh();
    } catch (err) {
      toast(err.message, "err");
    }
  });
  restoreScroll();
}

function renderTemplateLlmPanel(tpl, endpoints) {
  const container = $("#ptpl-llm-full");
  if (!container) return;
  const endpointId = (tpl && tpl.llm_endpoint) || "";
  if (!endpointId) {
    container.innerHTML = `<div class="ptpl-llm-note">跟随系统：使用「运行状态 → 运行环境 LLM」，当前模板不单独覆盖连接与参数。</div>`;
    return;
  }
  const endpoint = endpoints.find((item) => item.id === endpointId);
  if (!endpoint) {
    container.innerHTML = `<div class="ptpl-llm-note err">未找到该 LLM 服务，请到「运行状态 → 连接配置」检查。</div>`;
    return;
  }
  const isComfy = (endpoint.kind || "openai") === "comfyui";
  const isLocal = /127\.0\.0\.1:1234|localhost:1234/.test(endpoint.base_url || "");
  const num = (value) => value === null || value === undefined || value === "" ? "" : esc(value);
  const tplModel = String((tpl && tpl.llm_model) || "");
  container.innerHTML = `
    <div class="field"><label>服务</label>
      <div class="small">${esc(endpoint.name || endpoint.id)} ${isComfy ? badge("ComfyUI", "warn") : badge("OpenAI 兼容", "info")}</div>
      <div class="hint mono" style="word-break:break-all">${esc(endpoint.base_url || "（由 ComfyUI 地址决定）")}</div>
    </div>
    ${isComfy ? `
      <div class="field"><label>模型</label><div class="small">固定 Qwen3-VL（ComfyUI 工作流）</div></div>
    ` : `
      <div class="field"><label>模型</label>
        <div style="display:flex;gap:6px;align-items:center">
          <select id="ptpl-llm-model" style="flex:1;min-width:0"><option value="">加载中…</option></select>
          <button class="btn sm ghost" id="ptpl-llm-models" type="button">刷新</button>
        </div>
        <span class="hint" id="ptpl-llm-models-hint"></span>
      </div>
    `}
    <div class="field"><label>Temperature</label>
      <input id="ptpl-llm-temp" type="number" step="0.1" min="0" max="2" placeholder="留空则不发送" value="${num(tpl && tpl.llm_temperature)}">
    </div>
    <div class="field"><label>Max Tokens</label>
      <input id="ptpl-llm-maxtokens" type="number" min="1" placeholder="留空则不发送" value="${num(tpl && tpl.llm_max_tokens)}">
    </div>
    <div class="field"><label>Timeout（秒）</label>
      <input id="ptpl-llm-timeout" type="number" min="1" placeholder="120" value="${num(tpl && tpl.llm_timeout)}">
    </div>
    ${isLocal ? `<label class="check-line"><input id="ptpl-llm-unload" type="checkbox" ${!tpl || tpl.llm_unload_after !== false ? "checked" : ""}> 优化后卸载模型</label>` : ""}
    <div class="form-actions" style="justify-content:flex-start">
      <button class="btn ghost" id="ptpl-llm-test" type="button">测试连接</button>
    </div>
    <div class="hint" id="ptpl-llm-test-result"></div>
    <div class="hint" style="margin-top:8px">修改后点击下方「保存模板」生效。</div>
  `;
  const loadModels = async (currentModel, notify) => {
    const select = $("#ptpl-llm-model");
    if (!select) return;
    const hint = $("#ptpl-llm-models-hint");
    if (hint) hint.textContent = "读取模型中…";
    try {
      const result = await api("/llm/models", {
        method: "POST",
        body: { endpoint_id: endpoint.id },
      });
      const models = result.models || [];
      select.innerHTML = `<option value="">自动（第一个可用模型）</option>`
        + models.map((name) => `<option value="${esc(name)}">${esc(name)}</option>`).join("")
        + (currentModel && !models.includes(currentModel)
          ? `<option value="${esc(currentModel)}">${esc(currentModel)}（当前）</option>` : "");
      select.value = currentModel || "";
      if (hint) {
        hint.textContent = result.ok
          ? `${models.length} 个模型；留空自动选择第一个`
          : (result.error || "读取模型列表失败");
      }
      if (notify) toast(result.ok ? `读取到 ${models.length} 个模型` : (result.error || "读取失败"), result.ok ? "ok" : "err");
    } catch (err) {
      select.innerHTML = currentModel
        ? `<option value="${esc(currentModel)}">${esc(currentModel)}</option>` : `<option value="">自动（第一个可用模型）</option>`;
      if (hint) hint.textContent = err.message;
      if (notify) toast(err.message, "err");
    }
  };
  if (!isComfy) {
    loadModels(tplModel, false);
    $("#ptpl-llm-models").addEventListener("click", () => {
      loadModels(($("#ptpl-llm-model") || {}).value || "", true);
    });
  }
  $("#ptpl-llm-test").addEventListener("click", async () => {
    const resultEl = $("#ptpl-llm-test-result");
    const model = isComfy ? "" : (($("#ptpl-llm-model") || {}).value || "");
    resultEl.textContent = "测试中…";
    try {
      const result = await api("/test/enhancer", {
        method: "POST",
        body: { endpoint_id: endpoint.id, model },
      });
      resultEl.textContent = result.ok
        ? `在线 · ${(result.models || []).length} 个模型 · ${result.latency_ms || 0}ms`
        : `失败：${result.error || "无法连接"}`;
    } catch (err) {
      resultEl.textContent = err.message;
    }
  });
}

function openTemplateCreate(kind) {
  const isFile = kind === "prompt" || kind === "long_video";
  const fileOptions = [];
  for (const items of Object.values(state.templates || {})) {
    for (const item of items || []) {
      if (item.file && !fileOptions.includes(item.file)) fileOptions.push(item.file);
    }
  }
  const body = `
    <div class="field-row">
      <div class="field"><label>模板 ID</label><input id="new-tpl-id" type="text" placeholder="例如 video_short_drama"></div>
      <div class="field"><label>名称</label><input id="new-tpl-name" type="text" placeholder="例如 短剧提示词"></div>
    </div>
    <div class="field-row">
      <div class="field"><label>适用类型</label>
        <select id="new-tpl-media">
          <option value="video">视频</option>
          <option value="image">图片</option>
          <option value="both">通用</option>
        </select>
      </div>
      ${isFile ? `<div class="field"><label>从现有文件复制（可选）</label><input id="new-tpl-source" type="text" list="tpl-file-list" placeholder="prompt_rules_video.md"><datalist id="tpl-file-list">${fileOptions.map((f) => `<option value="${esc(f)}">`).join("")}</datalist></div>` : `<div class="field"><label>初始参数</label><input id="new-tpl-params" type="text" value="{}" placeholder='{"params": {}}'></div>`}
    </div>
    <div class="hint">${isFile ? "会复制源文件到 data/templates/" + kind + "/，之后独立编辑。" : "创建后可继续编辑 JSON 参数。"}</div>
  `;
  const modal = openModal({
    title: "新建" + (kind === "long_video" ? "长视频模板" : "提示词模板"),
    body,
    footer: `<button class="btn ghost" data-close="1">取消</button><button class="btn primary" id="new-tpl-save">创建</button>`,
  });
  $("#new-tpl-save", modal).addEventListener("click", async () => {
    try {
      const id = $("#new-tpl-id", modal).value.trim();
      if (!id) throw new Error("模板 ID 不能为空");
      const payload = {
        kind,
        id,
        name: $("#new-tpl-name", modal).value.trim() || id,
        media: $("#new-tpl-media", modal).value,
        builtin: false,
      };
      if (isFile) {
        payload.source_file = $("#new-tpl-source", modal).value.trim();
      } else {
        try {
          payload.params = JSON.parse($("#new-tpl-params", modal).value || "{}");
        } catch (err) {
          throw new Error("初始参数不是合法 JSON");
        }
      }
      await api("/templates", { method: "POST", body: payload });
      toast("模板已创建", "ok");
      closeModal();
      await renderPrompts($("#view"), state.promptCategory);
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

/* ---------------- 目录选择（运行状态共用） ---------------- */

async function openComfyDirBrowser(startPath, onPick) {
  const modal = openModal({
    title: "选择 ComfyUI 安装目录",
    wide: true,
    body: `
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
        <button class="btn sm ghost" id="dir-prev" type="button">上一级</button>
        <input id="dir-current-path" type="text" placeholder="粘贴或输入目录路径后按回车" style="flex:1;min-width:260px;font-size:12px">
      </div>
      <div class="dir-list" id="dir-list">${loadingHtml("读取目录…")}</div>
      <div class="hint" id="dir-status" style="margin-top:10px"></div>`,
    footer: `<button class="btn ghost" data-close="1" type="button">取消</button>
             <button class="btn primary" id="btn-dir-use" type="button">使用此目录</button>`,
  });
  const listNode = $("#dir-list", modal);
  const statusNode = $("#dir-status", modal);
  const pathNode = $("#dir-current-path", modal);
  let current = "";
  let parent = "";

  function paint(result) {
    current = result.current || "";
    parent = result.parent || "";
    pathNode.value = current;
    $("#dir-prev", modal).disabled = !parent;
    const entries = result.entries || [];
    listNode.innerHTML = entries.length
      ? entries.map((entry, index) => `
          <div class="dir-row" data-index="${index}">
            <span class="dir-name">${esc(entry.name)}</span>
            ${entry.launcher ? `<span class="dir-tag">含启动文件</span>` : ""}
            <span class="dir-arrow">›</span>
          </div>`).join("")
      : `<div class="dir-empty">没有可进入的子目录</div>`;
    listNode.querySelectorAll(".dir-row").forEach((row) => {
      row.addEventListener("click", () => {
        const entry = entries[Number(row.dataset.index)];
        if (entry) load(entry.path);
      });
    });
    statusNode.className = "hint";
    statusNode.textContent = result.launcher
      ? "当前目录包含 run_nvidia_gpu.bat，可点击「使用此目录」。"
      : "当前目录未检测到 run_nvidia_gpu.bat，请继续进入 ComfyUI_windows_portable 目录。";
  }

  async function load(path) {
    listNode.innerHTML = loadingHtml("读取目录…");
    statusNode.textContent = "";
    try {
      const result = await api("/fs/dirs?path=" + encodeURIComponent(path || ""));
      paint(result);
    } catch (err) {
      listNode.innerHTML = `<div class="dir-empty">${esc(err.message)}</div>`;
    }
  }

  $("#dir-prev", modal).addEventListener("click", () => { if (parent) load(parent); });
  pathNode.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    load(pathNode.value.trim());
  });
  $("#btn-dir-use", modal).addEventListener("click", async () => {
    const target = (pathNode.value || "").trim() || current;
    if (!target) {
      statusNode.className = "hint err";
      statusNode.textContent = "请先进入一个目录，再点击「使用此目录」。";
      return;
    }
    statusNode.className = "hint";
    statusNode.textContent = "正在校验目录…";
    try {
      const result = await api("/comfyui/validate-dir", {
        method: "POST",
        body: { path: target },
      });
      if (!result.ok) {
        statusNode.className = "hint err";
        statusNode.textContent = `该目录不可用：${result.error || "缺少 run_nvidia_gpu.bat"}`;
        return;
      }
      const chosen = result.absolute || result.path || current;
      closeModal();
      if (typeof onPick === "function") onPick(chosen);
      toast("ComfyUI 目录可用", "ok");
    } catch (err) {
      statusNode.className = "hint err";
      statusNode.textContent = err.message;
    }
  });

  load(startPath);
}

/* ---------------- 长视频 ---------------- */

const LV_STATUS = {
  queued: ["等待中", "off"],
  running: ["运行中", "warn"],
  succeeded: ["已完成", "ok"],
  failed: ["失败", "err"],
  canceled: ["已取消", "off"],
};

function longVideoTaskHtml(task) {
  const [label, tone] = LV_STATUS[task.status] || [task.status || "-", ""];
  const progress = task.progress || {};
  let meta = `端口 ${esc(task.port)} · ${esc(fmtTime(task.created_at))}`;
  if (task.stage) meta += ` · ${esc(task.stage)}`;
  if (progress.total) meta += ` · ${esc(String(progress.done || 0))}/${esc(String(progress.total))}`;
  const video = task.video_url
    ? `<div style="margin-top:6px"><a class="small" href="${esc(task.video_url)}" target="_blank" rel="noopener">查看成片</a></div>`
    : "";
  const error = task.error
    ? `<div class="error-box" style="margin-top:6px">${esc(task.error)}</div>`
    : "";
  return `<div class="lv-task">
    <div style="flex:1;min-width:0">
      <div class="lv-task-prompt">${esc(task.prompt || "")}</div>
      <div class="small faint">${meta}</div>
      ${error}${video}
    </div>
    <div style="display:flex;align-items:center;gap:8px">
      ${badge(label, tone)}
      ${["queued", "running"].includes(task.status)
        ? `<button class="btn sm ghost" data-lv-cancel="${esc(task.id)}">取消</button>` : ""}
    </div>
  </div>`;
}

function longVideoStatsHtml(counts) {
  const data = counts || {};
  return overviewTiles([
    {
      name: "运行中",
      value: data.running || 0,
      tone: data.running ? "warn" : "",
      desc: "正在生成的任务；完成后自动进入「已完成」。",
      meta: "实时进度见右侧队列",
    },
    {
      name: "等待中",
      value: data.queued || 0,
      tone: data.queued ? "warn" : "",
      desc: "排队等待端口空闲的任务，按提交顺序执行。",
      meta: "可随时取消",
    },
    {
      name: "已完成",
      value: data.succeeded || 0,
      tone: "ok",
      desc: "成功产出视频的任务，可在任务卡片里查看成片。",
      meta: "支持一键清空已完成记录",
    },
    {
      name: "失败",
      value: data.failed || 0,
      tone: data.failed ? "err" : "",
      desc: "生成失败的任务，失败原因显示在任务卡片内。",
      meta: data.failed ? "查看错误后可重新提交" : "暂无失败任务",
    },
  ]);
}

async function refreshLongVideoTasks() {
  const box = $("#lv-tasks");
  if (!box) return;
  try {
    const data = await api("/longvideo/tasks");
    const counts = data.counts || {};
    const countsBox = $("#lv-counts");
    if (countsBox) {
      countsBox.textContent = `运行中 ${counts.running || 0} · 等待中 ${counts.queued || 0} · 已完成 ${counts.succeeded || 0} · 失败 ${counts.failed || 0}`;
    }
    const statsBox = $("#lv-stats");
    if (statsBox) statsBox.innerHTML = longVideoStatsHtml(counts);
    const tasks = data.tasks || [];
    box.innerHTML = tasks.length
      ? tasks.map(longVideoTaskHtml).join("")
      : '<div class="empty">暂无任务</div>';
  } catch (err) {
    /* 轮询失败保持上一次结果 */
  }
}

async function renderLongVideo(view) {
  const [snapshot, portStatus, taskData] = await Promise.all([
    api("/config"),
    api("/ports/status").catch(() => ({ ports: [] })),
    api("/longvideo/tasks").catch(() => ({ tasks: [], counts: {} })),
  ]);
  const base = snapshot.base || {};
  const statusMap = {};
  (portStatus.ports || []).forEach((item) => { statusMap[String(item.id)] = item; });
  const ports = (snapshot.ports || []).filter((item) =>
    item.enabled !== false && (item.type || "video") === "video");
  const portOptions = ports.map((item) => {
    const st = statusMap[String(item.id)] || {};
    return `<option value="${esc(item.id)}">${esc(item.id)} · ${esc(item.label || item.id)}${st.online ? "（在线）" : "（未监听）"}</option>`;
  }).join("");
  const counts = taskData.counts || {};
  const tasks = taskData.tasks || [];

  view.innerHTML = `
    ${sectionHead("任务概览", "长视频会按段提交到所选端口并在后台执行；提交后可在右侧队列查看进度、取消任务或打开成片。")}
    <div id="lv-stats">${longVideoStatsHtml(counts)}</div>
    <div class="grid cols-2" style="grid-template-columns:minmax(0,0.85fr) minmax(0,1.35fr);margin-top:14px">
      <div class="card">
        <div class="card-head"><div class="card-title">提交任务</div></div>
        <div class="field">
          <label>运行端口</label>
          <select id="lv-port" ${ports.length ? "" : "disabled"}>
            ${portOptions || '<option value="">没有可用的视频端口</option>'}
          </select>
          <div class="hint">端口来自「环境配置 → 端口管理」，只列出已启用的视频端口。</div>
        </div>
        <div class="field">
          <label>画面描述</label>
          <textarea id="lv-prompt" rows="5" placeholder="描述画面、动作、镜头与风格；后续版本会接入环境配置的 LLM 自动拆段"></textarea>
        </div>
        <div class="field-row">
          <div class="field"><label>单段时长（秒）</label><input id="lv-duration" type="number" min="1" max="60" value="5"></div>
          <div class="field"><label>画幅</label>
            <select id="lv-ratio"><option value="16:9">16:9</option><option value="9:16">9:16</option><option value="1:1">1:1</option></select>
          </div>
        </div>
        <div class="form-actions">
          <button class="btn primary" id="lv-submit" ${ports.length ? "" : "disabled"}>提交任务</button>
        </div>
        <div class="hint" style="margin-top:8px">当前先实现单任务提交与队列；LLM 拆段、分段并发生成与拼接在后续版本接入。</div>
      </div>

      <div class="card">
        <div class="card-head">
          <div><div class="card-title">任务队列</div><div class="card-sub" id="lv-counts">运行中 ${counts.running || 0} · 等待中 ${counts.queued || 0} · 已完成 ${counts.succeeded || 0} · 失败 ${counts.failed || 0}</div></div>
          <button class="btn sm ghost" id="lv-clear">清空已完成</button>
        </div>
        <div id="lv-tasks">
          ${tasks.length ? tasks.map(longVideoTaskHtml).join("") : '<div class="empty">暂无任务</div>'}
        </div>
      </div>
    </div>`;

  $("#lv-tasks").addEventListener("click", async (event) => {
    const btn = event.target.closest("[data-lv-cancel]");
    if (!btn) return;
    btn.disabled = true;
    try {
      await api("/longvideo/tasks/" + encodeURIComponent(btn.dataset.lvCancel) + "/cancel",
        { method: "POST", body: {} });
      toast("任务已取消", "ok");
      await refreshLongVideoTasks();
    } catch (err) {
      toast(err.message, "error");
      btn.disabled = false;
    }
  });

  $("#lv-clear").addEventListener("click", async () => {
    try {
      const res = await api("/longvideo/tasks/clear", { method: "POST", body: {} });
      toast(`已清空 ${res.removed || 0} 个任务`, "ok");
      await refreshLongVideoTasks();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#lv-submit").addEventListener("click", async () => {
    const port = $("#lv-port").value;
    const prompt = $("#lv-prompt").value.trim();
    if (!port) { toast("请先选择运行端口", "error"); return; }
    if (!prompt) { toast("请填写画面描述", "error"); return; }
    const button = $("#lv-submit");
    button.disabled = true;
    try {
      await api("/longvideo/tasks", {
        method: "POST",
        body: {
          port,
          prompt,
          duration: Number($("#lv-duration").value || 5),
          ratio: $("#lv-ratio").value,
        },
      });
      $("#lv-prompt").value = "";
      toast("任务已提交，可在右侧队列查看进度", "ok");
      await refreshLongVideoTasks();
    } catch (err) {
      toast(err.message, "error");
    } finally {
      button.disabled = false;
    }
  });

  state.longVideoTimer = setInterval(refreshLongVideoTasks, 2000);
}

/* ---------------- 运行状态 ---------------- */

/* ---------------- 算力共享（P2P） ---------------- */

function p2pStatusText(status) {
  return { preparing: "准备中", sent: "已发送", queued: "排队中", running: "执行中", done: "已完成", failed: "失败" }[status] || status;
}

function p2pBadge(data) {
  if (data && data.running) {
    const busy = data.node && data.node.busy;
    return `<span class="p2p-badge ${busy ? "busy" : "on"}">${busy ? "🔥 共享中 · 有任务" : "🟢 共享中 · 空闲"}</span>`;
  }
  return `<span class="p2p-badge off">💤 未参与互换</span>`;
}

function p2pSelfPeer(data) {
  if (!data || !data.running) return null;
  const cfg = data.config || {};
  const node = data.node || {};
  return {
    self: true,
    node_id: node.node_id || cfg.node_id || "local",
    name: cfg.display_name || node.name || "本机",
    ip: data.public_address || "",
    http_port: data.listen_port || cfg.listen_port,
    share_compute: node.share_compute != null ? node.share_compute : cfg.share_compute,
    share_project: node.share_project != null ? node.share_project : cfg.share_project,
    busy: !!node.busy,
    age: 0,
    url: (data.tunnel || {}).url || "",
  };
}

function p2pPeerRows(peers, self) {
  const all = self ? [self, ...(peers || [])] : (peers || []);
  if (!all.length) {
    return `<tr><td colspan="5" class="p2p-empty">🌱 还没发现其他节点。确保对方也已开启共享并填写同一个房间号，列表会自动刷新。</td></tr>`;
  }
  const shown = all.slice(0, 10);
  const hidden = all.length - shown.length;
  return shown.map((peer) => `
    <tr class="${peer.self ? "p2p-self-row" : ""}">
      <td><strong>${esc(peer.name || peer.node_id)}</strong>${peer.self ? ` <span class="p2p-badge on">本机</span>` : ""}${peer.via === "registry" ? ` <span class="p2p-badge off">公网</span>` : ""}${peer.relay ? ` <span class="p2p-badge off">中转</span>` : ""}${peer.url ? ` <span class="p2p-badge off">隧道</span>` : ""}<div class="small muted">${esc(peer.node_id)}</div></td>
      <td class="mono">${peer.url ? `<span title="${esc(peer.url)}">公网隧道</span>` : peer.ip ? `${esc(peer.ip)}:${esc(peer.http_port)}` : (peer.self && peer.http_port ? `127.0.0.1:${esc(peer.http_port)}` : "文件中转")}</td>
      <td>${peer.share_compute ? (peer.busy ? `<span class="p2p-badge busy">忙碌</span>` : `<span class="p2p-badge on">空闲</span>`) : `<span class="p2p-badge off">不接任务</span>`}</td>
      <td>${peer.share_project ? "已共享" : "未共享"}</td>
      <td class="small muted">${peer.self ? "本机" : `${esc(peer.age)}s 前`}</td>
    </tr>`).join("")
    + (hidden > 0 ? `<tr><td colspan="5" class="p2p-more">还有 ${hidden} 台机器已隐藏</td></tr>` : "");
}

function p2pDateTime(ts) {
  if (!ts) return "-";
  const d = new Date(ts * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function p2pMediaKind(name) {
  const lower = String(name || "").toLowerCase();
  if (/\.(mp4|webm|mov)$/.test(lower)) return "video";
  if (/\.(png|jpg|jpeg|webp|gif|avif)$/.test(lower)) return "image";
  return "file";
}

function p2pOutputUrl(job, file, peer) {
  if (file.url) return file.url;
  if (!file.filename) return "";
  const query = `filename=${encodeURIComponent(file.filename)}&subfolder=${encodeURIComponent(file.subfolder || "")}&type=${encodeURIComponent(file.type || "output")}`;
  if (peer) {
    const base = peer.url ? String(peer.url).replace(/\/$/, "")
      : (peer.ip ? `http://${peer.ip}:${peer.http_port}` : "");
    if (base) return `${base}/p2p/view?${query}`;
  }
  return `/api/v2/p2p/view?${query}`;
}

function p2pHistoryRows(jobs, peerMap) {
  if (!jobs || !jobs.length) {
    return `<div class="p2p-empty">🎬 还没有生成记录。开启共享后，本机执行和伙伴提交的任务都会留在这里。</div>`;
  }
  return jobs.map((job) => {
    const peer = peerMap.get(job.__peerKey || "");
    const assets = job.assets || job.asset_files || [];
    const missing = job.asset_errors || [];
    const missingHtml = missing.length
      ? `<div class="p2p-history-warn">参考图 ${assets.length} 张，${missing.length} 张未获取：${esc(missing.slice(0, 3).map((item) => item.reason || "未知原因").join("；"))}</div>`
      : "";
    const postHtml = job.postprocess_error
      ? `<div class="p2p-history-warn">超分插帧未完成：${esc(job.postprocess_error)}</div>`
      : "";
    const files = job.files || [];
    const assetHtml = assets.length ? `<div class="p2p-history-assets">${assets.map((asset) => {
      const name = asset.name || "";
      const url = `/api/v2/p2p/asset?job=${encodeURIComponent(job.id)}&name=${encodeURIComponent(name)}`;
      return p2pMediaKind(name) === "image"
        ? `<a class="p2p-asset-thumb" href="${esc(url)}" target="_blank" rel="noopener" title="${esc(name)}"><img src="${esc(url)}&w=160" alt="${esc(name)}" loading="lazy" decoding="async"></a>`
        : `<a class="p2p-asset-chip" href="${esc(url)}" target="_blank" rel="noopener">📎 ${esc(name)}</a>`;
    }).join("")}</div>` : "";
    const outputHtml = files.length ? `<div class="p2p-history-output">${files.map((file) => {
      const url = p2pOutputUrl(job, file, peer);
      if (!url) return "";
      const kind = p2pMediaKind(file.filename || file.name || url);
      const name = file.filename || file.name || "结果";
      if (kind === "video") {
        return `<div class="p2p-output-media"><video controls preload="none" src="${esc(url)}"></video><a class="p2p-output-name" href="${esc(url)}" target="_blank" rel="noopener">${esc(name)}</a></div>`;
      }
      if (kind === "image") {
        // 输出图同样只加载缩略图，点击才打开原图
        const thumb = url.includes("/p2p/view?") ? `${url}&w=640` : url;
        return `<a class="p2p-output-media" href="${esc(url)}" target="_blank" rel="noopener"><img src="${esc(thumb)}" alt="${esc(name)}" loading="lazy" decoding="async"></a>`;
      }
      return `<a class="btn ghost" href="${esc(url)}" target="_blank" rel="noopener">下载 ${esc(name)}</a>`;
    }).join("")}</div>` : "";
    const source = job.mode === "relay" ? `中转 · ${job.target || "对方节点"}`
      : job.from ? `来自 ${job.from}` : "本机执行";
    const used = job.finished && job.started
      ? `${Math.max(1, Math.round(job.finished - job.started))}s` : "";
    return `<article class="p2p-history-item${outputHtml ? " has-output" : ""}">
      <div class="p2p-history-top">
        <span class="p2p-job-state ${esc(job.status)}">${esc(p2pStatusText(job.status))}</span>
        <span class="p2p-history-time">${esc(p2pDateTime(job.created))}</span>
      </div>
      <div class="p2p-history-prompt" title="${esc(job.prompt || "")}">${esc(job.prompt || "")}</div>
      <div class="p2p-history-meta">
        <span>${esc(job.ratio || "-")} · ${esc(String(job.duration || "-"))}s · ${esc(job.resolution || "-")}</span>
        <span>${esc(source)}</span>
        ${job.seed ? `<span>种子 ${esc(job.seed)}</span>` : ""}
        ${used ? `<span>耗时 ${esc(used)}</span>` : ""}
      </div>
      ${missingHtml}
      ${postHtml}
      ${assetHtml}
      ${outputHtml}
      ${job.error ? `<div class="p2p-history-error" title="${esc(job.error)}">${esc(job.error)}</div>` : ""}
    </article>`;
  }).join("");
}

function p2pPeerMap(peers) {
  const map = new Map();
  (peers || []).forEach((peer) => map.set(peer.node_id, peer));
  return map;
}

function p2pHistorySignature(jobs) {
  return JSON.stringify((jobs || []).map((job) => ({
    id: job.id, status: job.status, error: job.error || "",
    prompt: job.prompt || "", seed: job.seed || "", finished: job.finished || 0,
    assets: (job.assets || job.asset_files || []).map((item) => item.name || ""),
    files: (job.files || []).map((item) => [item.filename || "", item.subfolder || "", item.type || "", item.url || ""]),
  })));
}

function p2pCaptureVideos(box) {
  return Array.from(box.querySelectorAll("video")).map((video) => ({
    src: video.currentSrc || video.src,
    time: video.currentTime || 0,
    playing: !video.paused && !video.ended,
  })).filter((item) => item.playing);
}

function p2pRestoreVideos(box, saved) {
  if (!saved || !saved.length) return;
  box.querySelectorAll("video").forEach((video) => {
    const src = video.currentSrc || video.src;
    const item = saved.find((entry) => entry.src === src);
    if (!item) return;
    try { video.currentTime = item.time; } catch (err) { /* ignore */ }
    if (item.playing) video.play().catch(() => {});
  });
}

async function refreshP2p(view) {
  if (!view || !document.body.contains(view)) {
    if (state.p2pTimer) { clearInterval(state.p2pTimer); state.p2pTimer = null; }
    return;
  }
  let data = null;
  try { data = await api("/p2p/status"); } catch (err) { return; }
  state.p2pLast = data;
  state.p2pPeers = data.peers || [];
  const badge = $("#p2p-status-badge", view);
  if (badge) badge.innerHTML = p2pBadge(data);
  const nodeState = $("#p2p-node-state", view);
  if (nodeState) {
    const net = data.network || {};
    nodeState.textContent = data.running
      ? `👥 在线 ${net.online || 1} 台 · 开启算力共享 ${net.sharing || 0} 台`
      : "😴 共享已关闭 · 开启后去看看别人在生成什么";
  }
  const count = $("#p2p-peer-count", view);
  if (count) count.textContent = String((data.network || {}).online || state.p2pPeers.length);
  const tbody = $("#p2p-peers-body", view);
  if (tbody) tbody.innerHTML = p2pPeerRows(state.p2pPeers, p2pSelfPeer(data));
  const relayJobs = (data.relay_jobs || []).map((job) => ({ ...job, __relay: true }));
  const jobs = [...(data.node ? data.node.jobs || [] : []), ...relayJobs];
  jobs.sort((a, b) => (b.created || 0) - (a.created || 0));
  const historyBox = $("#p2p-history-list", view);
  if (historyBox) {
    const signature = p2pHistorySignature(jobs);
    if (historyBox.dataset.signature !== signature) {
      const savedVideos = p2pCaptureVideos(historyBox);
      historyBox.innerHTML = p2pHistoryRows(jobs, p2pPeerMap(state.p2pPeers));
      historyBox.dataset.signature = signature;
      p2pRestoreVideos(historyBox, savedVideos);
    }
  }
  const historyCount = $("#p2p-history-count", view);
  if (historyCount) historyCount.textContent = String(jobs.length);
}

function bindP2p(view) {
  const save = async (patch, message) => {
    try {
      await api("/p2p/config", { method: "POST", body: patch });
      toast(message || "已保存");
      await renderP2p(view);
    } catch (err) {
      toast(err.message, "err");
    }
  };

  const enabled = $("#p2p-enabled", view);
  if (enabled) {
    enabled.addEventListener("change", async () => {
      enabled.disabled = true;
      try {
        await api(enabled.checked ? "/p2p/quick-start" : "/p2p/quick-stop", { method: "POST", body: {} });
        toast(enabled.checked ? "已加入互换，正在连接其他节点" : "共享已关闭");
        await renderP2p(view);
      } catch (err) {
        toast(err.message, "err");
        enabled.checked = !enabled.checked;
        enabled.disabled = false;
      }
    });
  }
  const roomSave = $("#p2p-room-save", view);
  if (roomSave) {
    roomSave.addEventListener("click", () => {
      const room = $("#p2p-room", view).value.trim();
      if (!room) { toast("请填写房间号", "err"); return; }
      save({ mqtt_room: room }, "房间号已保存");
    });
  }
}

async function renderP2p(view) {
  let data = null;
  try {
    data = await api("/p2p/status");
  } catch (err) {
    view.innerHTML = errorHtml(err.message || String(err));
    return;
  }
  state.p2pLast = data;
  state.p2pPeers = data.peers || [];
  const cfg = data.config || {};
  const on = !!cfg.enabled;
  const relayJobs = (data.relay_jobs || []).map((job) => ({ ...job, __relay: true }));
  const jobs = [...(data.node ? data.node.jobs || [] : []), ...relayJobs];
  jobs.sort((a, b) => (b.created || 0) - (a.created || 0));

  view.innerHTML = `
    <div class="p2p-page">
      <div class="card p2p-hero">
        <div class="p2p-hero-grid">
          <div class="p2p-hero-main">
            <div class="p2p-hero-head">
              <div>
                <div class="card-title">公益 P2P 算力互换 🎈</div>
                <div class="p2p-share-warn"><b>注意！</b>你的工作流和参考图以及输出会一起共享给别人！！</div>
                <div class="card-sub">😎 你出一份闲置算力，就能借用别人的显卡和工作流——看看大家正在生成什么，人越多越好玩！</div>
              </div>
              <span id="p2p-status-badge">${p2pBadge(data)}</span>
            </div>
            <label class="p2p-switch">
              <input type="checkbox" id="p2p-enabled" ${on ? "checked" : ""}>
              <span class="p2p-switch-track"><span class="p2p-switch-dot"></span></span>
              <span class="p2p-switch-text">${on ? "🟢 共享中 · 可互借算力" : "开启共享 · 参与互换 🚀"}</span>
            </label>
            <div class="p2p-room-row">
              <label class="small muted" for="p2p-room">房间号</label>
              <input id="p2p-room" type="text" maxlength="64" value="${esc(cfg.mqtt_room || "updream-p2p-v1")}" placeholder="updream-p2p-v1">
              <button class="btn" type="button" id="p2p-room-save">保存</button>
              <span class="small muted">🔑 和伙伴填同一个房间号，就能互相串门用算力</span>
            </div>
            <div class="p2p-node-state" id="p2p-node-state">${data.running
              ? `👥 在线 ${(data.network || {}).online || 1} 台 · 开启算力共享 ${(data.network || {}).sharing || 0} 台`
              : "😴 共享已关闭 · 开启后去看看别人在生成什么"}</div>
            <ul class="p2p-notes">
              <li>🤝 <strong>等价交换</strong>：共享出自己的算力，同时获得使用其他节点算力和工作流工程的权利。</li>
              <li>🎁 <strong>完全免费</strong>：不收费、不记积分、不绑定账号，只靠大家互相贡献；人越多，可用的算力越大。</li>
              <li>👀 <strong>看看别人在生成什么</strong>：开启后大家互相串门，把任务丢给有空闲显卡的伙伴就行，围观和参与都随意～</li>
              <li>🔒 <strong>固定共享配置</strong>：只跑内置 UltraFast v8 工作流；默认 720P · 16:9 · 5 秒、随机种子，提交方可自带参数；提示词优化关闭，超分与插帧开启，只用本机算力。参考图最多 9 张。在 UPdream 里选「P2P 共享算力」端口即可传参提交。</li>
              <li>😴 <strong>闲置时贡献</strong>：接单任务进入本机 ComfyUI 队列，忙时关掉开关即可停止，不影响日常使用。</li>
              <li>🙈 <strong>隐私提醒</strong>：传输不加密，请不要提交敏感素材或提示词。</li>
            </ul>
          </div>
          <aside class="p2p-flow-card">
            <div class="p2p-flow-head">流程链路原理</div>
            <ol class="p2p-flow-steps">
              <li><span class="p2p-flow-idx">1</span><div><strong>开启共享</strong><p>本机加入互换网络，对外提供空闲显卡和共享工作流。</p></div></li>
              <li><span class="p2p-flow-idx">2</span><div><strong>自动发现</strong><p>同房间号的节点通过局域网广播或公共 MQTT 互相找到，不经过中心服务器。</p></div></li>
              <li><span class="p2p-flow-idx">3</span><div><strong>任务直达</strong><p>任务直连对方节点，或经匿名文件中转；素材和提示词不会存到中心库。</p></div></li>
              <li><span class="p2p-flow-idx">4</span><div><strong>本地执行</strong><p>对方用本机 ComfyUI 跑固定共享工作流（默认 720P，超分 + 插帧），端口不暴露。</p></div></li>
              <li><span class="p2p-flow-idx">5</span><div><strong>结果回传</strong><p>视频或图片回传后进入任务历史，提示词、素材、结果都能回看。</p></div></li>
            </ol>
            <div class="p2p-flow-foot">去中心 · 免费公益 · 等价互换</div>
          </aside>
        </div>
      </div>

      <div class="p2p-main">
        <div class="card p2p-peers-card">
          <div class="card-head">
            <div>
              <div class="card-title">🛰️ 在线机器 · <span id="p2p-peer-count">${(data.network || {}).online || state.p2pPeers.length}</span></div>
              <div class="card-sub">含本机；开启共享的节点可以互相接单。列表每 4 秒自动刷新。</div>
            </div>
          </div>
          <div class="table-wrap">
            <table class="p2p-table">
              <thead><tr><th>节点</th><th>地址</th><th>算力</th><th>工程</th><th>最后广播</th></tr></thead>
              <tbody id="p2p-peers-body">${p2pPeerRows(state.p2pPeers, p2pSelfPeer(data))}</tbody>
            </table>
          </div>
        </div>

        <div class="card p2p-history-card">
          <div class="card-head">
            <div>
              <div class="card-title">🎬 任务历史 · <span id="p2p-history-count">${jobs.length}</span></div>
              <div class="card-sub">本机执行和伙伴提交的任务都会保留提示词、素材与生成结果。</div>
            </div>
          </div>
          <div id="p2p-history-list" class="p2p-history-list">${p2pHistoryRows(jobs, p2pPeerMap(state.p2pPeers))}</div>
        </div>
      </div>
    </div>
  `;

  bindP2p(view);
  if (state.p2pTimer) clearInterval(state.p2pTimer);
  state.p2pTimer = setInterval(() => refreshP2p(view), 4000);
}

/* ---------------- 任务队列（聚合所有入口） ---------------- */

const TASKS_SOURCE_LABEL = {
  comfy: "ComfyUI",
  p2p: "算力共享",
  longvideo: "长视频",
};

const TASKS_STATUS_LABEL = {
  queued: "排队中",
  running: "执行中",
  succeeded: "已完成",
  failed: "失败",
  canceled: "已取消",
};

function tasksStatusClass(status) {
  return status === "succeeded" ? "done" : (status || "");
}

function tasksFiltersHtml() {
  const counts = (state.tasksData && state.tasksData.counts) || {};
  const statuses = [
    ["all", "全部", ""],
    ["running", "执行中", counts.running || 0],
    ["queued", "排队中", counts.queued || 0],
    ["succeeded", "已完成", counts.succeeded || 0],
    ["failed", "失败", counts.failed || 0],
  ];
  const sources = [
    ["all", "全部来源"],
    ["comfy", "ComfyUI"],
    ["p2p", "算力共享"],
    ["longvideo", "长视频"],
  ];
  const chip = (group, id, label, count) => {
    const active = (group === "status" ? state.tasksStatus : state.tasksSource) === id;
    const suffix = count ? ` <b>${count}</b>` : "";
    return `<button type="button" class="tasks-chip${active ? " active" : ""}" data-value="${id}">${esc(label)}${suffix}</button>`;
  };
  return `<div class="tasks-chips" data-tasks-filter="status">${statuses
    .map(([id, label, count]) => chip("status", id, label, count)).join("")}</div>
    <div class="tasks-chips" data-tasks-filter="source">${sources
    .map(([id, label]) => chip("source", id, label, 0)).join("")}</div>`;
}

function tasksElapsedText(seconds) {
  const total = Math.round(Number(seconds) || 0);
  if (total <= 0) return "";
  if (total < 60) return `${total} 秒`;
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  if (minutes < 60) return rest ? `${minutes} 分 ${rest} 秒` : `${minutes} 分`;
  const hours = Math.floor(minutes / 60);
  const mins = minutes % 60;
  return mins ? `${hours} 小时 ${mins} 分` : `${hours} 小时`;
}

function tasksElapsedHtml(item) {
  if (!item || item.status === "queued") return "";
  const text = tasksElapsedText(item.elapsed);
  if (!text) return "";
  const running = item.status === "running";
  return `<span class="tasks-elapsed${running ? " running" : ""}" title="任务从创建到${running ? "当前" : "完成"}的耗时">${running ? "已运行" : "耗时"} ${esc(text)}</span>`;
}

function taskKey(item) {
  return `${item && item.source ? item.source : ""}|${item && item.id ? item.id : ""}`;
}

function tasksRows(items) {
  if (!items || !items.length) {
    return `<div class="p2p-empty">🧾 还没有匹配的任务。从任意端口或算力共享提交后，这里会实时出现。</div>`;
  }
  return items.map((item) => {
    const refs = (item.refs || []).map((ref) => {
      const name = ref.name || "";
      const full = ref.full || "";
      if (!full) return "";
      const thumb = ref.thumb || full;
      if ((ref.kind || p2pMediaKind(name)) === "image") {
        return `<a class="p2p-asset-thumb" href="${esc(full)}" target="_blank" rel="noopener" title="${esc(name)}"><img src="${esc(thumb)}" alt="${esc(name)}" loading="lazy" decoding="async"></a>`;
      }
      return `<a class="p2p-asset-chip" href="${esc(full)}" target="_blank" rel="noopener">📎 ${esc(name)}</a>`;
    }).join("");
    const outputs = (item.outputs || []).filter((out) => out.url);
    const params = (item.params || []).map((text) => `<span class="tasks-param">${esc(text)}</span>`).join("");
    const meta = (item.meta || []).map((text) => `<span>${esc(text)}</span>`).join("");
    const source = TASKS_SOURCE_LABEL[item.source] || item.source_label || item.source || "";
    const key = taskKey(item);
    const active = key === state.tasksSelected;
    return `<article class="p2p-history-item tasks-item${active ? " active" : ""}" data-task-key="${esc(key)}">
      <div class="p2p-history-top">
        <span class="tasks-source ${esc(item.source || "")}">${esc(source)}</span>
        <span class="p2p-job-state ${esc(tasksStatusClass(item.status))}">${esc(item.status_label || TASKS_STATUS_LABEL[item.status] || item.status || "-")}</span>
        ${tasksElapsedHtml(item)}
        <span class="p2p-history-time">${esc(p2pDateTime(item.created))}</span>
      </div>
      <div class="p2p-history-prompt" title="${esc(item.prompt || "")}">${esc(item.prompt || "(没有提示词)")}</div>
      ${params ? `<div class="tasks-params" title="生成参数">${params}</div>` : ""}
      <div class="p2p-history-meta">
        <span class="mono">${esc(item.id || "")}</span>
        ${meta}
      </div>
      ${refs ? `<div class="p2p-history-assets" title="输入参考图">${refs}</div>` : ""}
      ${outputs.length ? `<div class="tasks-output-hint">🎬 ${outputs.length} 个输出 · 在右侧预览</div>` : ""}
      ${item.error ? `<div class="p2p-history-error" title="${esc(item.error)}">${esc(item.error)}</div>` : ""}
    </article>`;
  }).join("");
}

function tasksSignature(items) {
  return JSON.stringify((items || []).map((item) => [
    item.source, item.id, item.status, item.prompt || "",
    item.elapsed || 0, item.params || [],
    (item.refs || []).map((ref) => [ref.name || "", ref.thumb || ""]),
    (item.outputs || []).map((out) => [out.name || "", out.url || ""]),
    item.meta || [], item.error || "",
  ]));
}

function tasksErrorHint(data) {
  const errors = (data && data.errors) || {};
  return Object.keys(errors)
    .map((key) => `${TASKS_SOURCE_LABEL[key] || key} 读取失败`)
    .join(" · ");
}

const TASKS_PREVIEW_WIDTH_STORAGE = "updream.tasksPreviewWidth.v1";
const TASKS_PREVIEW_WIDTH_DEFAULT = 400;

function tasksPreviewWidth() {
  let value = TASKS_PREVIEW_WIDTH_DEFAULT;
  try {
    const saved = Number(localStorage.getItem(TASKS_PREVIEW_WIDTH_STORAGE));
    if (saved >= 280 && saved <= 900) value = saved;
  } catch (err) { /* 忽略 */ }
  const max = Math.max(280, Math.min(900, window.innerWidth - 520));
  return Math.round(Math.max(280, Math.min(value, max)));
}

function startTasksSplitDrag(event, view) {
  if (event.button !== 0) return;
  const layout = $("#tasks-layout", view);
  const card = layout ? $(".tasks-preview-card", layout) : null;
  if (!layout || !card) return;
  event.preventDefault();
  const startX = event.clientX;
  const startWidth = card.getBoundingClientRect().width;
  const onMove = (moveEvent) => {
    const max = Math.max(280, Math.min(900, window.innerWidth - 520));
    const width = Math.max(280, Math.min(max, startWidth - (moveEvent.clientX - startX)));
    layout.style.setProperty("--tasks-preview-w", Math.round(width) + "px");
  };
  const onUp = () => {
    document.removeEventListener("mousemove", onMove);
    document.removeEventListener("mouseup", onUp);
    document.body.classList.remove("col-resizing");
    const width = Math.round(card.getBoundingClientRect().width);
    try { localStorage.setItem(TASKS_PREVIEW_WIDTH_STORAGE, String(width)); } catch (err) { /* 忽略 */ }
  };
  document.body.classList.add("col-resizing");
  document.addEventListener("mousemove", onMove);
  document.addEventListener("mouseup", onUp);
}

function renderTasksPreview(view) {
  const box = $("#tasks-preview-body", view);
  const title = $("#tasks-preview-title", view);
  if (!box) return;
  const items = state.tasksVisible || [];
  const item = items.find((entry) => taskKey(entry) === state.tasksSelected) || null;
  const outputs = item ? (item.outputs || []).filter((out) => out.url) : [];
  const index = outputs.length
    ? Math.min(Math.max(Number(state.tasksPreviewIndex) || 0, 0), outputs.length - 1)
    : 0;
  const signature = item
    ? `${taskKey(item)}|${index}|${outputs.map((out) => out.url).join("|")}|${item.status}`
    : "empty";
  if (box.dataset.signature === signature) return;
  box.dataset.signature = signature;
  if (title) title.textContent = item ? (item.prompt || "").slice(0, 42) : "";
  if (!item) {
    box.innerHTML = '<div class="hint">点击左侧任务，在这里预览视频 / 图片输出。</div>';
    return;
  }
  const out = outputs[index] || null;
  const media = out
    ? (out.kind === "video"
      ? `<video controls preload="metadata" src="${esc(out.url)}"></video>`
      : (out.kind === "image"
        ? `<a href="${esc(out.url)}" target="_blank" rel="noopener"><img src="${esc(out.thumb || out.url)}" alt="${esc(out.name || "")}" loading="lazy" decoding="async"></a>`
        : `<a class="btn ghost sm" href="${esc(out.url)}" target="_blank" rel="noopener">下载 ${esc(out.name || "结果")}</a>`))
    : `<div class="hint">${item.status === "running" ? "正在生成，完成后自动出现预览。"
      : (item.status === "queued" ? "排队中，等待生成。" : "该任务没有可预览的输出。")}</div>`;
  const thumbs = outputs.length > 1
    ? `<div class="tasks-preview-thumbs">${outputs.map((entry, i) =>
      `<button type="button" class="tasks-preview-thumb${i === index ? " active" : ""}" data-preview-index="${i}">${entry.kind === "video" ? "🎬" : (entry.kind === "image" ? "🖼" : "📎")} ${i + 1}</button>`).join("")}</div>`
    : "";
  const meta = [
    TASKS_SOURCE_LABEL[item.source] || item.source_label || item.source || "",
    item.status_label || TASKS_STATUS_LABEL[item.status] || item.status || "",
    tasksElapsedText(item.elapsed),
  ].filter(Boolean);
  box.innerHTML = `
    <div class="tasks-preview-media">${media}</div>
    ${thumbs}
    <div class="tasks-preview-prompt" title="${esc(item.prompt || "")}">${esc(item.prompt || "(没有提示词)")}</div>
    <div class="tasks-preview-meta">
      ${meta.map((text) => `<span>${esc(text)}</span>`).join("")}
      <span class="mono">${esc(item.id || "")}</span>
    </div>`;
  $$("[data-preview-index]", box).forEach((node) => node.addEventListener("click", () => {
    state.tasksPreviewIndex = Number(node.dataset.previewIndex) || 0;
    renderTasksPreview(view);
  }));
}

function ensureTaskSelection(items) {
  const exists = items.some((item) => taskKey(item) === state.tasksSelected);
  if (exists) return;
  const preferred = items.find((item) => (item.outputs || []).some((out) => out.url)) || items[0] || null;
  state.tasksSelected = preferred ? taskKey(preferred) : "";
  state.tasksPreviewIndex = 0;
}

function paintTasks(view) {
  const data = state.tasksData || { items: [], counts: {}, total: 0 };
  const all = data.items || [];
  const filtered = all.filter((item) =>
    (state.tasksSource === "all" || item.source === state.tasksSource) &&
    (state.tasksStatus === "all" || item.status === state.tasksStatus));
  state.tasksVisible = filtered;
  ensureTaskSelection(filtered);
  const countBox = $("#tasks-count", view);
  if (countBox) countBox.textContent = String(filtered.length);
  const totalBox = $("#tasks-total", view);
  if (totalBox) totalBox.textContent = String(data.total || all.length);
  const hint = $("#tasks-error-hint", view);
  if (hint) {
    const text = tasksErrorHint(data);
    hint.textContent = text;
    hint.hidden = !text;
  }
  const listBox = $("#tasks-list", view);
  if (!listBox) return;
  const signature = `${state.tasksSource}|${state.tasksStatus}|${state.tasksSelected}|${tasksSignature(filtered)}`;
  if (listBox.dataset.signature !== signature) {
    listBox.innerHTML = tasksRows(filtered);
    listBox.dataset.signature = signature;
  }
  renderTasksPreview(view);
}

function bindTasks(view) {
  const refresh = $("#tasks-refresh", view);
  if (refresh) refresh.addEventListener("click", () => refreshTasks(view, true));
  const list = $("#tasks-list", view);
  if (list) {
    list.addEventListener("click", (event) => {
      if (event.target.closest("a")) return;
      const card = event.target.closest("[data-task-key]");
      if (!card) return;
      const key = card.dataset.taskKey || "";
      if (key === state.tasksSelected) return;
      state.tasksSelected = key;
      state.tasksPreviewIndex = 0;
      $$("[data-task-key]", list).forEach((node) =>
        node.classList.toggle("active", node.dataset.taskKey === key));
      renderTasksPreview(view);
    });
  }
  const splitter = $("#tasks-splitter", view);
  if (splitter) {
    splitter.addEventListener("mousedown", (event) => startTasksSplitDrag(event, view));
    splitter.addEventListener("dblclick", () => {
      try { localStorage.removeItem(TASKS_PREVIEW_WIDTH_STORAGE); } catch (err) { /* 忽略 */ }
      const layout = $("#tasks-layout", view);
      if (layout) layout.style.setProperty("--tasks-preview-w", TASKS_PREVIEW_WIDTH_DEFAULT + "px");
    });
  }
  const filters = $("#tasks-filters", view);
  if (!filters) return;
  filters.addEventListener("click", (event) => {
    const button = event.target.closest("[data-value]");
    if (!button) return;
    const group = button.closest("[data-tasks-filter]");
    if (!group) return;
    if (group.dataset.tasksFilter === "status") state.tasksStatus = button.dataset.value;
    else state.tasksSource = button.dataset.value;
    $$(".tasks-chip", group).forEach((node) =>
      node.classList.toggle("active", node.dataset.value === button.dataset.value));
    paintTasks(view);
  });
}

async function refreshTasks(view, manual) {
  if (!view || !document.body.contains(view) || currentRoute() !== "tasks") {
    if (state.tasksTimer) { clearInterval(state.tasksTimer); state.tasksTimer = null; }
    return;
  }
  let data = null;
  try {
    data = await api("/tasks?limit=120");
  } catch (err) {
    if (manual) toast(err.message, "err");
    return;
  }
  state.tasksData = data;
  const updated = $("#tasks-updated", view);
  if (updated) {
    const stamp = new Date((data.updated || Date.now() / 1000) * 1000);
    updated.textContent = `更新于 ${stamp.toLocaleTimeString("zh-CN", { hour12: false })}`;
  }
  paintTasks(view);
  if (manual) toast("已刷新");
}

async function renderTasks(view) {
  let data = null;
  try {
    data = await api("/tasks?limit=120");
  } catch (err) {
    view.innerHTML = errorHtml(err.message || String(err));
    return;
  }
  state.tasksData = data;
  const stamp = new Date((data.updated || Date.now() / 1000) * 1000);
  view.innerHTML = `<div class="tasks-page">
    <div class="card tasks-toolbar-card">
      <div class="tasks-toolbar">
        <div>
          <div class="card-title">🧾 任务队列 · <span id="tasks-count">0</span><span class="small muted"> / <span id="tasks-total">0</span></span></div>
          <div class="card-sub">统一汇总 ComfyUI、算力共享与长视频队列；每条任务显示生成耗时与生成参数，参考图与输出图只加载 160/640 像素缩略图，点击查看原图。</div>
          <div class="tasks-error-hint" id="tasks-error-hint" hidden></div>
        </div>
        <div class="tasks-toolbar-actions">
          <span class="small muted" id="tasks-updated">更新于 ${stamp.toLocaleTimeString("zh-CN", { hour12: false })}</span>
          <button class="btn sm ghost" type="button" id="tasks-refresh">刷新</button>
        </div>
      </div>
      <div class="tasks-filters" id="tasks-filters">${tasksFiltersHtml()}</div>
    </div>
    <div class="tasks-layout" id="tasks-layout" style="--tasks-preview-w: ${tasksPreviewWidth()}px">
      <div class="card tasks-list-card">
        <div class="p2p-history-list tasks-list" id="tasks-list"></div>
      </div>
      <div class="tasks-splitter" id="tasks-splitter" title="拖动调整预览区宽度；双击恢复默认"></div>
      <aside class="card tasks-preview-card">
        <div class="tasks-preview-head">
          <div class="card-title">🎬 输出预览</div>
          <span class="small muted tasks-preview-title" id="tasks-preview-title"></span>
        </div>
        <div class="tasks-preview-body" id="tasks-preview-body">
          <div class="hint">点击左侧任务，在这里预览视频 / 图片输出。</div>
        </div>
      </aside>
    </div>
  </div>`;
  bindTasks(view);
  paintTasks(view);
  if (state.tasksTimer) clearInterval(state.tasksTimer);
  state.tasksTimer = setInterval(() => refreshTasks(view), 6000);
}


async function renderBases(view) {
  if (state.basesTimer) { clearTimeout(state.basesTimer); state.basesTimer = null; }
  const [snapshot, portStatus, diagData, scanStatus, updreamStatus] = await Promise.all([
    api("/config"),
    api("/ports/status").catch(() => ({ ports: [] })),
    api("/diagnostics").catch(() => ({})),
    api("/workflows/scan").catch(() => ({})),
    api("/updream/status").catch(() => ({})),
  ]);
  state.snapshot = snapshot;
  const monitorPorts = portStatus.ports || [];
  const comfyStatus = diagData.comfyui || {};
  const comfyStarting = !!comfyStatus.starting;
  const comfyElapsed = Number(comfyStatus.starting_elapsed_s || 0);
  const comfyTone = comfyStatus.ok ? "ok" : (comfyStarting ? "warn" : "err");
  const comfyStateText = comfyStatus.ok ? "在线" : (comfyStarting ? "启动中" : "离线");
  const llmStatus = diagData.llm || {};
  const rhStatus = diagData.runninghub || {};
  const dirsStatus = diagData.comfyui_dir || {};
  const cliStatus = diagData.cli || {};
  const updreamRunning = !!updreamStatus.running;
  const updreamPid = updreamStatus.pid;
  const updreamBadge = updreamRunning
    ? badge("运行中", "ok")
    : (updreamStatus.exe_exists ? badge("未运行", "warn") : badge("未找到客户端", "warn"));
  const base = snapshot.base || {};
  const comfy = base.comfyui || {};
  const llm = base.llm || {};
  let endpoints = [];
  try { endpoints = await loadLlmEndpoints(); } catch (err) { /* 端点列表读取失败时仍可保存 */ }
  const execEndpoints = endpoints.filter((item) => (item.kind || "openai") !== "comfyui");
  const currentEndpointId = String(llm.endpoint_id || "lmstudio");
  const endpointOptions = execEndpoints.map((item) =>
    `<option value="${esc(item.id)}" ${item.id === currentEndpointId ? "selected" : ""}>${esc(item.name)}</option>`).join("");
  const portRows = monitorPorts.map((port) => `<tr>
    <td class="mono">${esc(port.id)}</td>
    <td>${port.online ? badge("监听中", "ok") : badge("未监听", "warn")}</td>
    <td>${port.occupied ? badge("占用 PID " + port.pid, "warn") : badge("空闲", "off")}</td>
    <td class="small">${esc((port.status && port.status.active_workflow) || port.error || "")}</td>
    <td class="small mono">${esc((port.status && port.status.backend) || "")}</td>
    <td class="right" style="white-space:nowrap">
      <button class="btn sm" data-port-action="restart" data-port-id="${esc(port.id)}">重启</button>
      <button class="btn sm danger" data-port-action="stop" data-port-id="${esc(port.id)}">清理占用</button>
    </td>
  </tr>`).join("");
  const failedFiles = (scanStatus.files || []).filter((item) => item.status === "failed").map((item) => item.file).sort();
  const scanSignature = JSON.stringify([scanStatus.failed || 0, scanStatus.need_api_dir || "", failedFiles]);
  let scanIgnored = false;
  try {
    scanIgnored = localStorage.getItem("updream.scanIgnored") === scanSignature;
  } catch (err) {
    scanIgnored = false;
  }
  const onlinePorts = monitorPorts.filter((item) => item.online).length;
  const portTone = monitorPorts.length && onlinePorts === monitorPorts.length ? "ok" : (onlinePorts ? "warn" : "err");
  const llmTone = llmStatus.ok ? "ok" : "warn";
  const llmText = llmStatus.ok ? "在线" : (llmStatus.configured ? "离线" : "未配置");
  view.innerHTML = `<div class="run-status">
    <div class="status-toolbar">
      <div class="status-chips">
        <span class="status-chip ${comfyTone}"><i class="dot ${comfyTone}${comfyStarting ? " pulse" : ""}"></i>ComfyUI ${comfyStateText}</span>
        <span class="status-chip ${portTone}"><i class="dot ${portTone}"></i>端口 ${onlinePorts}/${monitorPorts.length}</span>
        <span class="status-chip ${llmTone}"><i class="dot ${llmTone}"></i>LLM ${llmText}</span>
      </div>
      <div class="status-actions">
        <button class="btn run-btn" id="status-rerun"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/></svg>重新运行</button>
        <button class="btn stop-btn" id="status-stop-all"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v9"/><path d="M6.3 6.3a8 8 0 1 0 11.4 0"/></svg>终止服务</button>
      </div>
    </div>
    ${(scanStatus.failed || 0) > 0 && !scanIgnored ? `<div class="notice-banner">
      <div class="notice-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.3 3.9 2.6 17.2A2 2 0 0 0 4.3 20h15.4a2 2 0 0 0 1.7-2.8L13.7 3.9a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg></div>
      <div class="notice-body">
        <div class="notice-title">有 ${scanStatus.failed} 个工作流需要手动导出 API</div>
        <div class="notice-sub" title="原始文件：${esc(scanStatus.need_api_dir || "-")}；在 ComfyUI 里「导出（API）」后放进 ${esc(scanStatus.inbox || "-")}，再点「工作流探测」即可自动导入。">原始文件：<span class="mono">${esc(scanStatus.need_api_dir || "-")}</span>；导出（API）后放进 <span class="mono">${esc(scanStatus.inbox || "-")}</span></div>
      </div>
      <div class="notice-actions">
        <button class="btn sm ghost" id="status-ignore-scan">忽略</button>
        <button class="btn sm primary" id="status-goto-scan">去处理</button>
      </div>
    </div>` : ""}

    ${sectionHead("底座与连接", "每列上半是实时状态、下半是连接配置；「测试连接」只验证连通性，点「保存」后写入。")}
    <div class="grid cols-3 dash-cols">
      <div class="dash-col">
<div class="card base-status-card">
        <div class="card-head"><div class="card-title">ComfyUI ${(diagData.comfyui_process || {}).pid ? badge("PID " + diagData.comfyui_process.pid, "ok") : ""}</div>${comfyStatus.ok ? badge("在线", "ok") : (comfyStarting ? badge("启动中", "warn") : badge("离线", "err"))}</div>
        <dl class="kv" style="grid-template-columns:110px 1fr"><dt>地址</dt><dd class="mono">${esc(comfyStatus.url || "-")}</dd><dt>版本</dt><dd>${esc(comfyStatus.version || "-")}</dd><dt>队列</dt><dd>${esc(comfyStatus.queue_running == null ? "-" : comfyStatus.queue_running + " 运行 / " + (comfyStatus.queue_pending || 0) + " 排队")}</dd><dt>延迟</dt><dd>${esc(comfyStatus.latency_ms ? comfyStatus.latency_ms + "ms" : "-")}</dd><dt>ComfyUI 目录</dt><dd class="mono">${esc(dirsStatus.path || "-")} ${dirsStatus.exists ? badge("存在", "ok") : badge("缺失", "warn")}</dd><dt>models 目录</dt><dd>${dirsStatus.models_dir ? badge("存在", "ok") : badge("缺失", "warn")}</dd></dl>
        ${comfyStarting ? `<div class="starting-box"><i class="dot warn pulse"></i><span>ComfyUI 正在启动，端口 ${esc(comfyStatus.url || "")} 尚未就绪${comfyElapsed ? "（已等待 " + comfyElapsed + " 秒）" : ""}；启动完成后会自动刷新。</span></div>` : (comfyStatus.error ? `<div class="error-box" style="margin-top:8px">${esc(comfyStatus.error)}</div>` : "")}
        <div class="base-actions">
          <button class="btn sm" data-comfy-action="restart" ${comfyStarting ? "disabled" : ""}>${comfyStarting ? "正在启动…" : "重启 ComfyUI"}</button>
          <button class="btn sm danger" data-comfy-action="stop">停止 ComfyUI</button>
        </div>
      </div>
<div class="card cfg-card">
        <div class="card-head"><div><div class="card-title">ComfyUI</div><div class="card-sub">任意位置、任意版本，只要 HTTP API 可达</div></div><span class="cfg-head-tail"><span class="badge warn cfg-dirty" id="dirty-comfy">未保存</span><span id="test-comfy-badge"></span></span></div>
        <div class="field-row">
          <div class="field"><label>地址</label><input id="base-comfy-url" type="text" value="${esc(comfy.url || "http://127.0.0.1:8188")}"></div>
          <div class="field"><label>等待超时（秒）</label><input id="base-comfy-wait" type="number" value="${esc(comfy.wait || 900)}"></div>
        </div>
        <div class="field" style="margin-top:12px">
          <label>安装目录（用于启动与模型迁移）</label>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <input id="base-comfy-dir" type="text" value="${esc(comfy.dir || "")}" placeholder="ComfyUI_windows_portable（默认相对程序目录）" style="flex:1;min-width:220px">
            <button class="btn" id="btn-comfy-pick" type="button">选择目录</button>
            <button class="btn ghost" id="btn-comfy-reset" type="button">恢复默认</button>
          </div>
          <div class="hint" id="comfy-dir-hint">默认使用程序目录下的 ComfyUI_windows_portable。</div>
        </div>
        <div class="form-actions">
          <button class="btn" id="btn-test-comfy">测试连接</button>
          <button class="btn primary" id="btn-save-comfy">保存</button>
        </div>
        <div id="comfy-test-result" class="small muted" style="margin-top:8px"></div>
      </div>
      </div>
      <div class="dash-col">
<div class="card">
        <div class="card-head"><div class="card-title">LLM</div>${llmStatus.ok ? badge("在线", "ok") : badge(llmStatus.configured ? "离线" : "未配置", "warn")}</div>
        <dl class="kv" style="grid-template-columns:110px 1fr"><dt>地址</dt><dd class="mono">${esc(llmStatus.base_url || "-")}</dd><dt>模型</dt><dd>${esc(llmStatus.model || "-")}</dd><dt>可用模型</dt><dd>${(llmStatus.models || []).length}</dd><dt>延迟</dt><dd>${esc(llmStatus.latency_ms ? llmStatus.latency_ms + "ms" : "-")}</dd><dt>RunningHub Key</dt><dd>${rhStatus.configured ? badge("已配置 · " + (rhStatus.source || ""), "ok") : badge("未配置", "warn")} <span class="mono small">${esc(rhStatus.masked || "")}</span></dd></dl>
        ${llmStatus.error ? `<div class="error-box" style="margin-top:8px">${esc(llmStatus.error)}</div>` : ""}
      </div>
<div class="card cfg-card">
        <div class="card-head"><div><div class="card-title">运行环境 LLM</div><div class="card-sub">用于工作流解析与映射建议，并作为提示词模板「跟随系统」时的默认 LLM</div></div><span class="cfg-head-tail"><span class="badge warn cfg-dirty" id="dirty-llm">未保存</span><span id="test-llm-badge"></span></span></div>
        <div class="field">
          <label>服务（OpenAI 兼容）</label>
          <div class="cfg-inline">
            <select id="base-llm-endpoint">${endpointOptions}</select>
            <button class="btn sm ghost" id="base-llm-add" type="button">新增</button>
            <button class="btn sm ghost" id="base-llm-edit" type="button">编辑</button>
            <button class="btn sm danger" id="base-llm-delete" type="button">删除</button>
          </div>
        </div>
        <div class="field" style="margin-top:12px">
          <label>模型（下拉选择）</label>
          <div class="cfg-inline">
            <select id="base-llm-model"></select>
            <button class="btn sm ghost" id="btn-llm-models" type="button">刷新模型列表</button>
          </div>
          <div class="hint" id="base-llm-models-hint"></div>
        </div>
        <details class="llm-adv">
          <summary>
            <span>高级参数</span>
            <span class="llm-adv-state">${llm.temperature != null || llm.max_tokens != null ? "已自定义" : "留空则不发送"}</span>
          </summary>
          <div class="field-row three">
            <div class="field"><label>Temperature</label><input id="base-llm-temp" type="number" step="0.1" min="0" max="2" placeholder="留空则不发送" value="${llm.temperature == null ? "" : esc(llm.temperature)}"></div>
            <div class="field"><label>Max Tokens</label><input id="base-llm-maxtokens" type="number" min="1" placeholder="留空则不发送" value="${llm.max_tokens == null ? "" : esc(llm.max_tokens)}"></div>
            <div class="field"><label>Timeout（秒）</label><input id="base-llm-timeout" type="number" min="1" placeholder="120" value="${llm.timeout == null ? "" : esc(llm.timeout)}"></div>
          </div>
          <div class="hint">Temperature 与 Max Tokens 留空时不会发送，由模型服务端使用自己的默认值；Timeout 只控制本地等待，留空按 120 秒。</div>
        </details>
        <div class="form-actions">
          <button class="btn" id="btn-test-llm">测试连接</button>
          <button class="btn primary" id="btn-save-llm">保存</button>
        </div>
        <div id="llm-test-result" class="small muted" style="margin-top:8px"></div>
      </div>
      </div>
      <div class="dash-col">
<div class="card base-status-card">
        <div class="card-head"><div class="card-title">updream</div>${updreamBadge}</div>
        <dl class="kv" style="grid-template-columns:110px 1fr">
          <dt>启动状态</dt><dd>${updreamRunning ? badge("运行中", "ok") + ` <span class="mono small">PID ${esc(String(updreamPid))}</span>` : (updreamStatus.exe_exists ? badge("未运行", "warn") : badge("未找到客户端", "warn"))}</dd>
          <dt>updream CLI</dt><dd class="mono">${esc(cliStatus.path || "-")} ${cliStatus.exists ? badge("存在", "ok") : badge("未找到", "warn")}</dd>
          <dt>Updream 客户端</dt><dd class="mono">${esc(updreamStatus.exe || "未找到")} ${updreamStatus.exe_exists ? badge("存在", "ok") : badge("未找到", "warn")}</dd>
          <dt>API 配置</dt><dd>${esc(updreamStatus.config_count == null ? "-" : updreamStatus.config_count)} 条</dd>
        </dl>
        <div class="base-actions">
          <button class="btn sm ghost" id="btn-restart-updream" type="button">重启</button>
        </div>
      </div>
<div class="card cfg-card">
        <div class="card-head"><div><div class="card-title">Updream 路径</div><div class="card-sub">updream CLI 与客户端可执行文件位置</div></div><span class="cfg-head-tail"><span class="badge warn cfg-dirty" id="dirty-updream">未保存</span></span></div>
        <div class="field">
          <label>updream CLI</label>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <input id="base-cli-path" type="text" value="${esc((updreamStatus.cli || {}).configured || "")}" placeholder="留空自动匹配，如 %USERPROFILE%\\bin\\updream.exe" style="flex:1;min-width:180px">
            <button class="btn sm ghost" id="btn-detect-cli" type="button">自动探测</button>
          </div>
          <div class="hint">${cliStatus.exists ? "已自动匹配：" + esc(cliStatus.path) : "未自动匹配到 CLI，可手动填写"}</div>
        </div>
        <div class="field" style="margin-top:12px">
          <label>Updream 客户端</label>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <input id="base-client-path" type="text" value="${esc(updreamStatus.configured_path || "")}" placeholder="留空自动探测 updream_web.exe" style="flex:1;min-width:180px">
            <button class="btn sm ghost" id="btn-detect-client" type="button">自动探测</button>
          </div>
          <div class="hint">${updreamStatus.exe_exists ? "已自动探测：" + esc(updreamStatus.exe) : "未探测到客户端，请手动填写"}</div>
        </div>
        <div class="form-actions">
          <button class="btn primary" id="btn-save-updream-paths">保存</button>
        </div>
        <div id="updream-path-result" class="small muted" style="margin-top:8px"></div>
      </div>
      </div>
    </div>

    <div class="section-title">端口监听 <span class="line"></span></div>
    <div class="diag-section-desc">每个端口都是一条独立的调用入口，显示实时监听与占用情况；重启或清理占用会中断该端口正在执行的任务。</div>
    <div class="card run-ports" style="padding:0"><div class="table-wrap"><table><thead><tr><th>端口</th><th>状态</th><th>占用</th><th>当前工作流</th><th>后端</th><th></th></tr></thead><tbody>${portRows || `<tr><td colspan="6"><div class="empty">无端口</div></td></tr>`}</tbody></table></div></div>
  </div>`;

  $$("[data-port-action]", view).forEach((button) => button.addEventListener("click", async () => {
    const action = button.dataset.portAction;
    const portId = button.dataset.portId;
    if (action === "stop" && !(await uiConfirm(`确定清理端口 ${portId} 的占用进程？正在跑的任务会中断。`))) return;
    if (action === "restart" && !(await uiConfirm(`确定重启端口 ${portId}？正在跑的任务会中断。`))) return;
    button.disabled = true;
    try {
      const res = await api("/process/port/" + encodeURIComponent(portId) + "/" + action, {
        method: "POST", body: {},
      });
      toast(res.message || (res.ok ? "操作完成" : "操作失败"), res.ok ? "ok" : "error");
      await renderBases($("#view"));
    } catch (err) {
      toast(err.message, "error");
      button.disabled = false;
    }
  }));

  $("#status-rerun").addEventListener("click", async () => {
    if (!(await uiConfirm("将重启 ComfyUI 和所有已配置端口，正在运行的任务会中断。确定重新运行？",
      { title: "重新运行", okText: "全部重启", tone: "primary" }))) return;
    const button = $("#status-rerun");
    button.disabled = true;
    button.textContent = "正在重启…";
    try {
      const res = await api("/process/restart-all", { method: "POST", body: {} });
      toast((res.message || "已重启全部服务") + "，服务正在启动，约需 10-30 秒", "ok");
      const refreshIfBases = () => {
        const route = (location.hash || "#/bases").replace(/^#\/?/, "") || "bases";
        if (route === "bases") renderBases($("#view"));
      };
      [3000, 10000, 22000].forEach((delay) => setTimeout(refreshIfBases, delay));
    } catch (err) {
      toast(err.message, "error");
      button.disabled = false;
      button.textContent = "重新运行";
    }
  });
  $("#status-stop-all").addEventListener("click", async () => {
    if (!(await uiConfirm("将停止 ComfyUI、所有业务端口，并关闭 8010 控制台本身。正在运行的任务会中断，停止后需重新运行 UpComfyUI 才能继续使用。确定终止服务？",
      { title: "终止服务", okText: "全部停止", tone: "danger" }))) return;
    const button = $("#status-stop-all");
    button.disabled = true;
    button.textContent = "正在停止…";
    try {
      const res = await api("/process/stop-all", { method: "POST", body: {} });
      if (res.console_shutdown) {
        $("#view").innerHTML = `<div class="card" style="margin-top:18px">
          <div class="section-title">控制台已停止</div>
          <p class="section-desc">ComfyUI 与所有业务端口已停止，8010 控制台已退出。请关闭此页面，双击 UpComfyUI.exe 重新启动。</p>
        </div>`;
        return;
      }
      toast(res.message || "已停止全部服务", "ok");
      setTimeout(() => renderBases($("#view")), 800);
    } catch (err) {
      toast(err.message, "error");
      button.disabled = false;
      button.textContent = "终止服务";
    }
  });
  $("#btn-restart-updream").addEventListener("click", async () => {
    if (!(await uiConfirm("确定重启 Updream 客户端？正在生成的任务可能会中断。",
      { title: "重启 Updream", okText: "重启", tone: "primary" }))) return;
    const button = $("#btn-restart-updream");
    button.disabled = true;
    button.textContent = "重启中…";
    try {
      const res = await api("/updream/restart", { method: "POST", body: {} });
      toast(res.message || (res.ok ? "Updream 已重启" : "重启失败"), res.ok ? "ok" : "error");
      setTimeout(() => renderBases($("#view")), 1800);
    } catch (err) {
      toast(err.message, "error");
    } finally {
      button.disabled = false;
      button.textContent = "重启";
    }
  });
  $("#btn-detect-cli").addEventListener("click", async () => {
    try {
      const res = await api("/updream/detect", { method: "POST", body: { cli: true } });
      if (res.path) {
        $("#base-cli-path").value = res.path;
        markDirty("updream");
        toast("已找到：" + res.path, "ok");
      } else {
        toast("未找到 updream CLI，请手动填写", "error");
      }
    } catch (err) {
      toast(err.message, "error");
    }
  });
  $("#btn-detect-client").addEventListener("click", async () => {
    try {
      const res = await api("/updream/detect", { method: "POST", body: {} });
      if (res.path) {
        $("#base-client-path").value = res.path;
        markDirty("updream");
        toast("已找到：" + res.path, "ok");
      } else {
        toast("未找到 updream_web.exe，请手动填写", "error");
      }
    } catch (err) {
      toast(err.message, "error");
    }
  });
  $("#btn-save-updream-paths").addEventListener("click", async () => {
    const cliPath = $("#base-cli-path").value.trim();
    const clientPath = $("#base-client-path").value.trim();
    try {
      const res = await api("/settings/updream", { method: "POST", body: { path: clientPath, cli: cliPath } });
      const cliOk = !!(res.cli && res.cli.exists);
      const clientOk = !!(res.status && res.status.exe_exists);
      $("#updream-path-result").textContent =
        `updream CLI：${cliOk ? "存在" : "未找到"} · 客户端：${clientOk ? "存在" : "未找到"}`;
      markClean("updream");
      toast(cliOk && clientOk ? "路径已保存" : "已保存，部分路径不存在", cliOk && clientOk ? "ok" : "error");
      setTimeout(() => renderBases($("#view")), 800);
    } catch (err) {
      toast(err.message, "error");
    }
  });
  const ignoreScan = $("#status-ignore-scan");
  if (ignoreScan) ignoreScan.addEventListener("click", () => {
    try {
      localStorage.setItem("updream.scanIgnored", scanSignature);
    } catch (err) {
      // 浏览器禁用本地存储时仅在本次页面隐藏
    }
    const card = ignoreScan.closest(".notice-banner");
    if (card) card.remove();
    toast("已忽略本次提醒；待导出工作流数量或文件变化后会再次提示", "ok");
  });
  const gotoScan = $("#status-goto-scan");
  if (gotoScan) gotoScan.addEventListener("click", () => {
    try { sessionStorage.setItem("updream.chainPane", "models"); } catch (err) { /* 忽略 */ }
    location.hash = "#/chain";
  });
  $$("[data-comfy-action]", view).forEach((button) => button.addEventListener("click", async () => {
    const action = button.dataset.comfyAction;
    if (!(await uiConfirm(action === "stop" ? "确定停止 ComfyUI？本地任务会中断。" : "确定重启 ComfyUI？"))) return;
    button.disabled = true;
    try {
      const res = await api("/process/comfyui/" + action, { method: "POST", body: {} });
      toast(res.message || (res.ok ? "操作完成" : "操作失败"), res.ok ? "ok" : "error");
      setTimeout(() => renderBases($("#view")), 1500);
    } catch (err) {
      toast(err.message, "error");
      button.disabled = false;
    }
  }));

  const dirtyBadges = {
    comfy: $("#dirty-comfy"),
    llm: $("#dirty-llm"),
    updream: $("#dirty-updream"),
  };
  const markDirty = (key) => {
    const node = dirtyBadges[key];
    if (node) node.classList.add("on");
  };
  const markClean = (key) => {
    const node = dirtyBadges[key];
    if (node) node.classList.remove("on");
  };
  const watchDirty = (key, selectors) => {
    selectors.forEach((selector) => {
      const node = $(selector);
      if (!node) return;
      const eventName = node.tagName === "SELECT" ? "change" : "input";
      node.addEventListener(eventName, () => markDirty(key));
    });
  };
  watchDirty("comfy", ["#base-comfy-url", "#base-comfy-wait", "#base-comfy-dir"]);
  watchDirty("llm", ["#base-llm-endpoint", "#base-llm-model", "#base-llm-temp",
    "#base-llm-maxtokens", "#base-llm-timeout"]);
  watchDirty("updream", ["#base-cli-path", "#base-client-path"]);

  $("#btn-test-comfy").addEventListener("click", async () => {
    const badgeNode = $("#test-comfy-badge");
    badgeNode.innerHTML = badge("测试中", "info");
    try {
      const result = await api("/test/comfyui", {
        method: "POST",
        body: { url: $("#base-comfy-url").value.trim() },
      });
      $("#comfy-test-result").textContent = result.ok
        ? `在线 · ${result.version || "未知版本"} · 队列 ${result.queue_running || 0}/${result.queue_pending || 0} · ${result.latency_ms || 0}ms`
        : `失败：${result.error || "无法连接"}`;
      badgeNode.innerHTML = result.ok ? badge("在线", "ok") : badge("离线", "err");
    } catch (err) {
      badgeNode.innerHTML = badge("失败", "err");
      $("#comfy-test-result").textContent = err.message;
    }
  });

  $("#btn-save-comfy").addEventListener("click", async () => {
    try {
      await api("/base/comfyui", {
        method: "POST",
        body: {
          url: $("#base-comfy-url").value.trim(),
          wait: Number($("#base-comfy-wait").value || 900),
          dir: $("#base-comfy-dir").value.trim() || "ComfyUI_windows_portable",
          host: comfy.host || "127.0.0.1",
          port: Number(comfy.port || 8188),
        },
      });
      toast("ComfyUI 配置已保存", "ok");
      markClean("comfy");
      state.overview = null;
      await renderBases($("#view"));
    } catch (err) {
      toast(err.message, "err");
    }
  });

  const comfyDirInput = $("#base-comfy-dir");
  const comfyDirHint = $("#comfy-dir-hint");
  const COMFY_DEFAULT_DIR = "ComfyUI_windows_portable";

  function setComfyDirHint(text, tone) {
    comfyDirHint.textContent = text || "";
    comfyDirHint.classList.toggle("err", tone === "err");
  }

  $("#btn-comfy-reset").addEventListener("click", () => {
    comfyDirInput.value = COMFY_DEFAULT_DIR;
    markDirty("comfy");
    setComfyDirHint("已恢复默认目录，点击「保存」后生效。");
  });

  $("#btn-comfy-pick").addEventListener("click", () => {
    openModal({
      title: "选择 ComfyUI 安装目录",
      body: `<div style="font-size:13px;line-height:1.9">本地运行的ComfyUI位置，软件启动选择目录下名称为“run_nvidia_gpu.bat”的启动文件，更改请及时迁移工作流模型和依赖！</div>`,
      footer: `<button class="btn ghost" data-close="1" type="button">取消</button>
               <button class="btn primary" id="btn-comfy-pick-go" type="button">继续选择</button>`,
    });
    $("#btn-comfy-pick-go").addEventListener("click", () => {
      openComfyDirBrowser(comfyDirInput.value.trim(), (path) => {
        comfyDirInput.value = path;
        markDirty("comfy");
        setComfyDirHint(`已选择可用目录：${path}（检测到 run_nvidia_gpu.bat），点击「保存」后生效。`);
      });
    });
  });

  const llmEndpointSel = $("#base-llm-endpoint");
  const llmModelSel = $("#base-llm-model");
  let endpointModels = [];
  const baseModelMemoryKey = "updream.llmModelMap.base";
  const baseModelMemory = readLlmModelMemory(baseModelMemoryKey);
  let selectedModel = baseModelMemory[llmEndpointSel.value]
    || ((llm.endpoint_id || llmEndpointSel.value) === llmEndpointSel.value ? String(llm.model || "") : "");

  function currentEndpoint() {
    return execEndpoints.find((item) => item.id === llmEndpointSel.value) || execEndpoints[0] || null;
  }

  function fillBaseLlmModels() {
    const endpoint = currentEndpoint();
    const names = endpointModels.slice();
    if (selectedModel && !names.includes(selectedModel)) names.unshift(selectedModel);
    llmModelSel.innerHTML = `<option value="">自动（第一个可用模型）</option>` +
      names.map((name) => `<option value="${esc(name)}">${esc(name)}</option>`).join("");
    llmModelSel.value = names.includes(selectedModel) ? selectedModel : "";
    selectedModel = llmModelSel.value;
    if (!endpoint) $("#base-llm-models-hint").textContent = "还没有可用服务，点击「新增」添加 OpenAI 兼容端点。";
  }

  async function loadBaseLlmModels(quiet) {
    const endpoint = currentEndpoint();
    if (!endpoint) return;
    const result = await api("/llm/models", {
      method: "POST",
      body: { endpoint_id: endpoint.id },
    });
    endpointModels = result.models || [];
    fillBaseLlmModels();
    $("#base-llm-models-hint").textContent = result.ok
      ? `${endpointModels.length} 个模型` : (result.error || "读取失败");
    if (!quiet) {
      toast(result.ok ? `读取到 ${endpointModels.length} 个模型` : (result.error || "读取失败"),
        result.ok ? "ok" : "error");
    }
  }

  llmModelSel.addEventListener("change", () => {
    selectedModel = llmModelSel.value;
    const endpoint = currentEndpoint();
    if (endpoint) rememberLlmModel(baseModelMemoryKey, endpoint.id, selectedModel);
  });
  llmEndpointSel.addEventListener("change", async () => {
    endpointModels = [];
    const memory = readLlmModelMemory(baseModelMemoryKey);
    selectedModel = memory[llmEndpointSel.value] || "";
    fillBaseLlmModels();
    try { await loadBaseLlmModels(true); } catch (err) { /* 手动刷新时再提示 */ }
  });
  $("#btn-llm-models").addEventListener("click", async () => {
    try { await loadBaseLlmModels(false); } catch (err) { toast(err.message, "error"); }
  });
  $("#base-llm-add").addEventListener("click", () => {
    openLlmEndpointDialog(null, async () => { await renderBases($("#view")); });
  });
  $("#base-llm-edit").addEventListener("click", () => {
    const endpoint = currentEndpoint();
    if (!endpoint) { toast("请先新增一个服务", "err"); return; }
    openLlmEndpointDialog(endpoint, async () => { await renderBases($("#view")); });
  });
  $("#base-llm-delete").addEventListener("click", async () => {
    const endpoint = currentEndpoint();
    if (!endpoint) { toast("没有可删除的服务", "err"); return; }
    if (endpoint.builtin) { toast("内置服务不可删除，可编辑或切换到其他服务", "err"); return; }
    if (!(await uiConfirm(
      `确定删除服务「${endpoint.name || endpoint.id}」？引用它的提示词模板会回退为跟随系统。`,
      { title: "删除 LLM 服务", okText: "删除", tone: "danger" }))) return;
    try {
      const res = await api("/llm/endpoints/" + encodeURIComponent(endpoint.id), { method: "DELETE" });
      toast(res.ok ? "服务已删除" : (res.error || "删除失败"), res.ok ? "ok" : "error");
      if (res.ok) await renderBases($("#view"));
    } catch (err) {
      toast(err.message, "error");
    }
  });
  fillBaseLlmModels();
  loadBaseLlmModels(true).catch(() => {});

  $("#btn-test-llm").addEventListener("click", async () => {
    const badgeNode = $("#test-llm-badge");
    const endpoint = currentEndpoint();
    if (!endpoint) { toast("请先新增一个服务", "err"); return; }
    badgeNode.innerHTML = badge("测试中", "info");
    try {
      const result = await api("/test/llm", {
        method: "POST",
        body: { endpoint_id: endpoint.id, model: llmModelSel.value },
      });
      $("#llm-test-result").textContent = result.ok
        ? `在线 · ${result.mode || ""} · ${(result.models || []).length} 个模型 · ${result.latency_ms || 0}ms`
        : `失败：${result.error || "无法连接"}`;
      badgeNode.innerHTML = result.ok ? badge("在线", "ok") : badge("离线", "err");
    } catch (err) {
      badgeNode.innerHTML = badge("失败", "err");
      $("#llm-test-result").textContent = err.message;
    }
  });

  $("#btn-save-llm").addEventListener("click", async () => {
    const endpoint = currentEndpoint();
    if (!endpoint) { toast("请先新增一个服务", "err"); return; }
    let model = llmModelSel.value;
    if (!model) {
      try { await loadBaseLlmModels(true); } catch (err) { /* 下面统一提示 */ }
      model = llmModelSel.value || endpointModels[0] || "";
      if (!model) {
        toast("请先刷新模型列表并选择模型", "err");
        return;
      }
    }
    try {
      const optionalNumber = (selector) => {
        const raw = $(selector).value.trim();
        return raw === "" ? null : Number(raw);
      };
      await api("/base/llm", {
        method: "POST",
        body: {
          endpoint_id: endpoint.id,
          model,
          temperature: optionalNumber("#base-llm-temp"),
          max_tokens: optionalNumber("#base-llm-maxtokens"),
          timeout: optionalNumber("#base-llm-timeout"),
        },
      });
      rememberLlmModel(baseModelMemoryKey, endpoint.id, model);
      markClean("llm");
      toast("运行环境 LLM 配置已保存", "ok");
      state.overview = null;
      await renderBases($("#view"));
    } catch (err) {
      toast(err.message, "err");
    }
  });

  if (comfyStarting) {
    state.basesTimer = setTimeout(() => {
      state.basesTimer = null;
      const route = (location.hash || "#/bases").replace(/^#\/?/, "") || "bases";
      if (route === "bases") renderBases($("#view"));
    }, 3000);
  }
}

/* ---------------- 诊断 ---------------- */

function diagChatHtml() {
  const items = state.diagChat || [];
  if (!items.length) {
    return `<div class="diag-empty">你好，我是底座诊断助手。可以问我「ComfyUI 为什么起不来」「某个端口没有监听怎么办」这类问题；发送时会自动带上当前健康快照${state.diagChatLogs ? "和最近日志（已脱敏）" : ""}。涉及重启 / 停止的操作会先让你确认。</div>`;
  }
  return items.map((item) => {
    const role = item.role === "user" || item.role === "error" || item.role === "system"
      ? item.role : "assistant";
    return `<div class="diag-msg ${role}"><div class="diag-bubble">${esc(item.content).replace(/\n/g, "<br>")}</div></div>`;
  }).join("");
}

function scrollDiagChat() {
  const log = $("#diag-chat-log");
  if (log) log.scrollTop = log.scrollHeight;
}

async function sendDiagChat() {
  if (state.diagChatBusy) return;
  const input = $("#diag-chat-input");
  const button = $("#diag-chat-send");
  const text = ((input && input.value) || "").trim();
  if (!text) return;
  state.diagChat.push({ role: "user", content: text });
  state.diagChat.push({ role: "assistant", content: "正在结合快照和日志分析…", pending: true });
  state.diagChatBusy = true;
  if (input) input.value = "";
  if (button) button.disabled = true;
  $("#diag-chat-log").innerHTML = diagChatHtml();
  scrollDiagChat();
  try {
    const payload = state.diagChat
      .filter((item) => !item.pending)
      .slice(-8)
      .map((item) => ({ role: item.role, content: item.content }));
    const res = await api("/diag/chat", {
      method: "POST",
      body: { messages: payload, include_logs: state.diagChatLogs },
    });
    state.diagChat.pop();
    state.diagChat.push({
      role: "assistant",
      content: res.reply || "（助手没有返回内容）",
    });
  } catch (err) {
    state.diagChat.pop();
    state.diagChat.push({ role: "error", content: "请求失败：" + err.message });
  } finally {
    state.diagChatBusy = false;
    if (button) button.disabled = false;
    $("#diag-chat-log").innerHTML = diagChatHtml();
    scrollDiagChat();
    if (input) input.focus();
  }
}

async function renderDiagnostics(view) {
  view.innerHTML = loadingHtml("正在探测底座与端口…");
  const data = await api("/diagnostics");
  state.diagnostics = data;
  const issues = (data.config || {}).issues || [];
  const ports = data.ports || [];
  const onlinePorts = ports.filter((port) => port.online).length;
  const comfy = data.comfyui || {};
  const llm = data.llm || {};
  const dirs = data.comfyui_dir || {};
  const cli = data.cli || {};
  const config = data.config || {};
  const errors = issues.filter((issue) => issue.level === "error").length;
  const warnings = issues.filter((issue) => issue.level === "warning").length;
  const configTone = errors ? "err" : warnings ? "warn" : "ok";
  const configValue = errors ? errors + " 个错误" : warnings ? warnings + " 个警告" : "全部通过";
  const portTone = ports.length && onlinePorts === ports.length ? "ok" : onlinePorts ? "warn" : "err";
  const llmValue = llm.ok ? "在线" : (llm.base_url ? "离线" : "未配置");
  const llmTone = llm.ok ? "ok" : "warn";

  const issueRows = issues.map((issue) => {
    const tone = issue.level === "error" ? "err" : issue.level === "warning" ? "warn" : "info";
    return `<div class="issue-item">
      <div>${badge(issue.level, tone)}</div>
      <div class="issue-main">
        <div class="issue-message">${esc(issue.message || "")}</div>
        <div class="issue-meta mono">${esc(issue.code || "")}${issue.target ? " · " + esc(issue.target) : ""}</div>
      </div>
    </div>`;
  }).join("");

  const portRows = ports.map((port) => {
    const status = port.status || {};
    const scope = status.scope === "cloud" ? "云端" : status.scope === "local" ? "本地" : (status.scope === "image" ? "图像" : "");
    const backend = status.backend === "runninghub" ? "RunningHub" : status.backend === "comfyui" ? "ComfyUI" : (status.backend || "-");
    return `<tr>
      <td class="mono">${esc(port.id)}</td>
      <td>${port.online ? badge("在线", "ok") : badge("离线", "err")}</td>
      <td>${esc(status.active_workflow || "-")}</td>
      <td>${esc(backend)}${scope ? `<span class="faint"> · ${esc(scope)}</span>` : ""}</td>
      <td class="mono small">${esc(port.pid || "-")}</td>
    </tr>`;
  }).join("");

  view.innerHTML = `
    <div class="section-title">健康总览 <span class="line"></span></div>
    <div class="diag-section-desc">先看这里判断问题范围：底座、端口、LLM 或配置。每项都会影响对应的调用链路。</div>
    <div class="diag-overview">
      <div class="diag-tile ${comfy.ok ? "ok" : "err"}">
        <div class="diag-tile-head"><span class="diag-tile-name">ComfyUI</span>${comfy.ok ? badge("在线", "ok") : badge("离线", "err")}</div>
        <div class="diag-tile-value">${esc(comfy.ok ? (comfy.version || "在线") : "离线")}</div>
        <div class="diag-tile-desc">本地生成底座。离线时，本地工作流和本地超分/插帧都不可用。</div>
        <div class="diag-tile-meta" title="${esc(comfy.url || "")}">${esc(comfy.url || "-")} · 队列 ${esc(comfy.queue_running == null ? "-" : comfy.queue_running + "/" + (comfy.queue_pending || 0))} · ${esc(comfy.latency_ms ? comfy.latency_ms + "ms" : "-")}</div>
      </div>
      <div class="diag-tile ${portTone}">
        <div class="diag-tile-head"><span class="diag-tile-name">生成端口</span>${portTone === "ok" ? badge("全部在线", "ok") : portTone === "warn" ? badge("部分离线", "warn") : badge("全部离线", "err")}</div>
        <div class="diag-tile-value">${onlinePorts}/${ports.length}</div>
        <div class="diag-tile-desc">业务统一入口。端口离线时，对应的模型或工作流无法被外部调用。</div>
        <div class="diag-tile-meta">在线 ${onlinePorts} 个 · 离线 ${Math.max(0, ports.length - onlinePorts)} 个</div>
      </div>
      <div class="diag-tile ${llmTone}">
        <div class="diag-tile-head"><span class="diag-tile-name">LLM</span>${llm.ok ? badge("在线", "ok") : badge(llmValue, "warn")}</div>
        <div class="diag-tile-value">${esc(llmValue)}</div>
        <div class="diag-tile-desc">用于提示词优化、工作流分析与 AI 诊断助手；离线时这些功能会降级或不可用。</div>
        <div class="diag-tile-meta" title="${esc(llm.model || "")}">${esc(llm.model || "-")} · ${esc(llm.latency_ms ? llm.latency_ms + "ms" : "-")}</div>
      </div>
      <div class="diag-tile ${configTone}">
        <div class="diag-tile-head"><span class="diag-tile-name">配置与目录</span>${configTone === "ok" ? badge("通过", "ok") : configTone === "warn" ? badge("有警告", "warn") : badge("有错误", "err")}</div>
        <div class="diag-tile-value">${esc(configValue)}</div>
        <div class="diag-tile-desc">检查配置结构、端口冲突与目录路径；只读检查，不会修改现有数据。</div>
        <div class="diag-tile-meta">配置 v${esc(config.version || "-")} · ComfyUI 目录${dirs.exists ? "可用" : "缺失"} · CLI ${cli.exists ? "可用" : "未找到"}</div>
      </div>
    </div>

    <div class="section-title">AI 诊断助手 <span class="line"></span></div>
    <div class="diag-section-desc">用自然语言描述现象，助手会结合当前健康快照与最近日志给出排查步骤；重启、停止等操作需你二次确认。</div>
    <div class="card diag-chat">
      <div class="card-head">
        <div class="card-title">和助手一起排查 <span class="card-sub">自动附带健康快照与最近日志（已脱敏），修复动作需你确认</span></div>
        <div style="display:flex;align-items:center;gap:14px">
          <label class="diag-toggle"><input type="checkbox" id="diag-chat-logs" ${state.diagChatLogs ? "checked" : ""}> 附带最近日志</label>
          <button class="btn sm" id="diag-chat-clear">清空对话</button>
        </div>
      </div>
      <div class="diag-chat-log" id="diag-chat-log">${diagChatHtml()}</div>
      <div class="diag-chat-quick">
        <span class="faint small">快捷操作（执行前会再次确认）：</span>
        <button class="btn sm" data-diag-action="restart">重启 ComfyUI</button>
        <button class="btn sm danger" data-diag-action="stop">停止 ComfyUI</button>
        <button class="btn sm" data-diag-action="refresh">重新诊断</button>
      </div>
      <div class="diag-chat-input">
        <textarea id="diag-chat-input" rows="2" placeholder="描述你遇到的问题，Enter 发送，Shift+Enter 换行"></textarea>
        <button class="btn primary" id="diag-chat-send">发送</button>
      </div>
    </div>

    <div class="section-title">配置校验 <span class="line"></span></div>
    <div class="diag-section-desc">检查配置版本、端口冲突、工作流引用与目录路径。error 需要处理后才能稳定运行，warning 建议处理。</div>
    <div class="card" style="padding:0">
      ${issueRows ? `<div class="issue-list">${issueRows}</div>` : `<div class="diag-pass"><span class="dot ok"></span>未发现配置问题，配置结构与目录引用正常。</div>`}
    </div>

    <div class="section-title">端口健康 <span class="line"></span></div>
    <div class="diag-section-desc">逐个探测业务端口是否在线，并显示当前绑定的工作流与后端。离线端口可到「端口管理」查看日志或重启。</div>
    <div class="card" style="padding:0"><div class="table-wrap"><table class="diag-port-table" style="min-width:640px">
      <thead><tr><th>端口</th><th>状态</th><th>当前工作流</th><th>后端</th><th>PID</th></tr></thead>
      <tbody>${portRows || `<tr><td colspan="5"><div class="empty">还没有配置端口</div></td></tr>`}</tbody>
    </table></div></div>

    <div class="section-title">原始诊断数据 <span class="line"></span></div>
    <div class="diag-section-desc">接口返回的完整数据，用于反馈问题或二次排查，不参与页面上的状态判断。</div>
    <details class="raw-details">
      <summary>展开 / 收起 JSON</summary>
      <pre class="json">${esc(shortJson(data))}</pre>
    </details>
  `;
  scrollDiagChat();
  $("#diag-chat-logs").addEventListener("change", (event) => {
    state.diagChatLogs = event.target.checked;
  });
  $("#diag-chat-clear").addEventListener("click", async () => {
    if (!state.diagChat.length) return;
    if (!(await uiConfirm("确定清空当前诊断对话？"))) return;
    state.diagChat = [];
    $("#diag-chat-log").innerHTML = diagChatHtml();
  });
  $("#diag-chat-send").addEventListener("click", sendDiagChat);
  $("#diag-chat-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendDiagChat();
    }
  });
  $$("[data-diag-action]", view).forEach((button) => button.addEventListener("click", async () => {
    const action = button.dataset.diagAction;
    if (action === "refresh") {
      await renderDiagnostics($("#view"));
      return;
    }
    if (!(await uiConfirm(action === "stop" ? "确定停止 ComfyUI？本地任务会中断。" : "确定重启 ComfyUI？"))) return;
    button.disabled = true;
    try {
      const res = await api("/process/comfyui/" + action, { method: "POST", body: {} });
      const message = res.message || (res.ok ? "操作完成" : "操作失败");
      state.diagChat.push({ role: "system", content: "[快捷操作] " + message });
      toast(message, res.ok ? "ok" : "error");
    } catch (err) {
      state.diagChat.push({ role: "system", content: "[快捷操作失败] " + err.message });
      toast(err.message, "error");
    } finally {
      button.disabled = false;
      $("#diag-chat-log").innerHTML = diagChatHtml();
      scrollDiagChat();
    }
  }));
}

/* ---------------- 控制台 ---------------- */

function formatBytes(size) {
  const value = Number(size) || 0;
  if (value >= 1024 * 1024) return (value / 1024 / 1024).toFixed(1) + " MB";
  if (value >= 1024) return (value / 1024).toFixed(1) + " KB";
  return value + " B";
}

async function renderConsoles(view) {
  if (state.consoleTimer) {
    clearInterval(state.consoleTimer);
    state.consoleTimer = null;
  }
  const index = await api("/console");
  const targets = index.targets || [];
  if (!targets.some((item) => item.key === state.consoleTarget)) {
    state.consoleTarget = (targets[0] || {}).key || "";
  }
  const items = targets.map((target) => {
    const meta = target.kind === "port"
      ? "端口 " + esc(target.port)
      : target.kind === "comfy" ? "本地服务" : "全部端口";
    return `<button class="console-item ${target.key === state.consoleTarget ? "active" : ""}" data-console-target="${esc(target.key)}">
      <span class="console-item-name">${esc(target.name)}</span>
      <span class="console-item-meta">${meta} · ${target.exists ? formatBytes(target.size) : "暂无日志"}</span>
    </button>`;
  }).join("");
  const lineOptions = [200, 500, 1000, 2000].map((value) =>
    `<option value="${value}" ${value === (Number(state.consoleLines) || 300) ? "selected" : ""}>${value} 行</option>`).join("");
  const portTargets = targets.filter((target) => target.kind === "port").length;
  const comfyTargets = targets.filter((target) => target.kind === "comfy").length;
  const totalSize = targets.reduce((sum, target) => sum + (Number(target.size) || 0), 0);
  const existingLogs = targets.filter((target) => target.exists).length;
  view.innerHTML = `
    ${sectionHead("日志概览", "控制台汇总 ComfyUI 与各业务端口的运行日志；日志在服务由本控制台启动或重启后写入，历史日志可在左侧逐个查看。")}
    ${overviewTiles([
      {
        name: "日志源",
        value: targets.length,
        badge: badge(existingLogs ? `${existingLogs} 个有日志` : "暂无日志", existingLogs ? "ok" : "off"),
        desc: "可查看的日志目标数量，包含 ComfyUI 与每个业务端口。",
        meta: `已生成日志 ${existingLogs} 个 · 暂无 ${Math.max(0, targets.length - existingLogs)} 个`,
      },
      {
        name: "端口日志",
        value: portTargets,
        desc: "每个业务端口独立记录请求与错误，便于按端口排查。",
        meta: "由控制台启动后生成",
      },
      {
        name: "ComfyUI 日志",
        value: comfyTargets,
        desc: "本地生成底座的运行输出，任务失败时可先看这里。",
        meta: comfyTargets ? "本地服务日志" : "未发现本地服务",
        tone: comfyTargets ? "ok" : "",
      },
      {
        name: "日志总大小",
        value: formatBytes(totalSize),
        desc: "当前所有日志文件的合计大小，仅统计本控制台管理的日志。",
        meta: "按文件大小排序查看",
      },
    ])}
    <div class="console-layout" style="margin-top:14px">
      <aside class="card console-side">
        <div class="card-head"><div class="card-title">控制台</div><button class="btn sm ghost" id="console-reload">刷新列表</button></div>
        <div class="console-list">${items || `<div class="empty">没有可查看的控制台</div>`}</div>
        <div class="hint" style="margin-top:10px">端口日志在该端口由 8010 启动或重启后生成；ComfyUI 由「运行状态」启动后记录。</div>
      </aside>
      <section class="card console-main">
        <div class="card-head">
          <div style="min-width:0"><div class="card-title" id="console-title">控制台</div><div class="card-sub mono" id="console-path">-</div></div>
          <div class="console-tools">
            <label class="diag-toggle"><input type="checkbox" id="console-auto" checked> 自动刷新</label>
            <select id="console-lines" style="width:auto">${lineOptions}</select>
            <button class="btn sm" id="console-refresh">刷新</button>
            <button class="btn sm ghost" id="console-copy">复制</button>
          </div>
        </div>
        <pre class="console-log" id="console-log">加载中…</pre>
        <div class="hint" id="console-hint"></div>
      </section>
    </div>
  `;

  let timer = null;
  const loadLog = async (scroll = true) => {
    if (!state.consoleTarget) return;
    const logNode = $("#console-log");
    if (!logNode) return;
    const stick = logNode.scrollHeight - logNode.scrollTop - logNode.clientHeight < 48;
    try {
      const res = await api(`/console/log?target=${encodeURIComponent(state.consoleTarget)}&lines=${Number(state.consoleLines) || 300}`);
      logNode.textContent = res.text || (res.exists ? "（日志为空）" : "（暂无日志文件）");
      const titleNode = $("#console-title");
      const pathNode = $("#console-path");
      if (titleNode) titleNode.textContent = res.name || "";
      if (pathNode) pathNode.textContent = res.path || "";
      const hintNode = $("#console-hint");
      if (hintNode) {
        hintNode.textContent = res.exists
          ? `文件 ${formatBytes(res.size)} · 更新于 ${res.updated_at || "-"}`
          : "尚未生成日志文件：请在「运行状态」启动或重启该服务后再查看。";
      }
      if (scroll && stick) logNode.scrollTop = logNode.scrollHeight;
    } catch (err) {
      logNode.textContent = "读取失败：" + err.message;
    }
  };
  const startTimer = () => {
    if (timer) clearInterval(timer);
    timer = null;
    state.consoleTimer = null;
    if ($("#console-auto") && $("#console-auto").checked) {
      timer = setInterval(() => loadLog(true), 2500);
      state.consoleTimer = timer;
    }
  };

  $$("[data-console-target]", view).forEach((button) => button.addEventListener("click", () => {
    state.consoleTarget = button.dataset.consoleTarget;
    $$("[data-console-target]", view).forEach((node) =>
      node.classList.toggle("active", node.dataset.consoleTarget === state.consoleTarget));
    loadLog(true);
  }));
  $("#console-reload").addEventListener("click", () => renderConsoles(view));
  $("#console-refresh").addEventListener("click", () => loadLog(true));
  $("#console-auto").addEventListener("change", startTimer);
  $("#console-lines").addEventListener("change", (event) => {
    state.consoleLines = Number(event.target.value) || 300;
    loadLog(true);
  });
  $("#console-copy").addEventListener("click", async () => {
    const text = ($("#console-log") || {}).textContent || "";
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      toast("控制台内容已复制", "ok");
    } catch (err) {
      toast("复制失败：" + err.message, "error");
    }
  });

  await loadLog(true);
  startTimer();
}

/* ---------------- 占位页 ---------------- */

const importState = {
  source: "comfyui",
  raw: null,
  fileName: "",
  mediaHint: "",
  report: null,
  mapping: {},
  issues: [],
  live: null,
  ready: false,
  publishedId: "",
  analyzing: false,
  validating: false,
  publishing: false,
  useLlm: true,
  name: "",
  id: "",
  overwrite: false,
  migrateOpen: false,
  rhWorkflowId: "",
  rhEndpointType: "workflow",
  rhInstanceType: "default",
  cliPlatform: "updream",
  cliKey: "",
  cliLabel: "",
  cliModel: "",
  cliNotes: "",
  cliHelp: "",
  cliCandidates: [],
  cliProbeInfo: null,
};

function rawNodeClass(raw, nodeId) {
  if (!raw || !nodeId) return "";
  const id = String(nodeId);
  if (raw[id] && raw[id].class_type) return raw[id].class_type;
  if (Array.isArray(raw.nodes)) {
    const found = raw.nodes.find((node) => String(node.id) === id);
    if (found) return found.type || found.class_type || "";
  }
  if (raw.nodes && typeof raw.nodes === "object") {
    const found = raw.nodes[id];
    if (found) return found.class_type || found.type || "";
  }
  return "";
}

function mappingSummaryRows(mapping, raw) {
  const defs = [
    ["提示词", "prompt_node", "prompt_field", false],
    ["负向提示词", "negative_prompt_node", "negative_prompt_field", false],
    ["比例 / 像素", "resolution_node", "resolution_field", false],
    ["宽高", "dimension_node", "width_field", false],
    ["时长", "duration_node", "duration_field", false],
    ["种子", "seed_node", "seed_field", false],
    ["参考图", "ref_image_nodes", "", true],
    ["参考音频", "ref_audio_nodes", "", true],
    ["参考视频", "ref_video_nodes", "", true],
    ["输出节点", "save_node", "", false],
  ];
  return defs.map(([label, nodeKey, fieldKey, multiple]) => {
    let ids = mapping[nodeKey];
    if (multiple) {
      ids = Array.isArray(ids) ? ids : String(ids || "").split(/[,，\s]+/).filter(Boolean);
    } else {
      ids = ids ? [ids] : [];
    }
    const nodes = ids.filter(Boolean).map((id) => {
      const cls = rawNodeClass(raw, id);
      return `<span class="mono">${esc(id)}</span>${cls ? ` <span class="small muted">${esc(cls)}</span>` : ""}`;
    });
    const fields = [];
    if (fieldKey && mapping[fieldKey]) fields.push(`<span class="mono">${esc(mapping[fieldKey])}</span>`);
    if (nodeKey === "dimension_node") {
      if (mapping.width_field) fields.push(`宽 <span class="mono">${esc(mapping.width_field)}</span>`);
      if (mapping.height_field) fields.push(`高 <span class="mono">${esc(mapping.height_field)}</span>`);
    }
    if (nodeKey === "duration_node" && mapping.duration_unit) {
      fields.push(`单位 <span class="mono">${esc(mapping.duration_unit)}</span>`);
    }
    if (nodeKey === "resolution_node" && mapping.megapixels_field) {
      fields.push(`像素 <span class="mono">${esc(mapping.megapixels_field)}</span>`);
    }
    const ready = nodes.length > 0;
    return `<tr class="${nodeKey === "save_node" ? "row-emphasis" : ""}">
      <td class="small" style="white-space:nowrap">${esc(label)}${nodeKey === "save_node" ? "（出片）" : ""}</td>
      <td class="small">${nodes.join("，") || `<span class="faint">未映射</span>`}</td>
      <td class="small muted">${fields.join(" · ") || "-"}</td>
      <td>${ready ? badge("已映射", "ok") : badge("未映射", "warn")}</td>
    </tr>`;
  }).join("");
}

function guessCliType(item) {
  const text = [item && item.key, item && item.label, item && item.notes]
    .filter(Boolean).join(" ").toLowerCase();
  return /image|img|图像|图片|flux|seedream|gpt-image|banana|ideogram/.test(text) ? "image" : "video";
}

async function renderImport(view, embeddedSource) {
  if (embeddedSource && importState.source !== embeddedSource) {
    importState.source = embeddedSource;
    importState.raw = null;
    importState.report = null;
    importState.mapping = {};
    importState.issues = [];
    importState.publishedId = "";
    importState.cliCandidates = [];
    importState.cliProbeInfo = null;
  }
  const embedded = !!embeddedSource;
  const source = embeddedSource || importState.source || "comfyui";
  let platforms = [];
  try {
    platforms = (await api("/cli/models")).platforms || [];
  } catch (err) {
    platforms = [];
  }
  const tabs = [
    ["comfyui", "ComfyUI 工作流导入"],
    ["runninghub", "RunningHub 工作流导入"],
    ["cli", "CLI 导入"],
  ].map(([key, label]) => `<button class="tab ${source === key ? "active" : ""}" data-import-source="${key}">${label}</button>`).join("");
  const dropzones = `
    <div class="grid cols-2 import-dropzones">
      <div class="card">
        <div class="card-title">图片工作流</div>
        <div class="card-sub">${source === "runninghub" ? "上传 RunningHub 导出的 API 工作流 JSON（图片）" : "上传 ComfyUI API 格式 JSON（文生图 / 图片编辑）"}</div>
        <div class="dropzone" id="dz-image" style="margin-top:14px"><strong>拖入或选择图片工作流 JSON</strong>解析节点 → 映射 → 校验 → 发布</div>
        <input type="file" id="file-image" accept=".json,application/json" hidden>
      </div>
      <div class="card">
        <div class="card-title">视频工作流</div>
        <div class="card-sub">${source === "runninghub" ? "上传 RunningHub 导出的 API 工作流 JSON（视频）" : "上传 ComfyUI API 格式 JSON（文生视频 / 图生视频 / 参考生视频）"}</div>
        <div class="dropzone" id="dz-video" style="margin-top:14px"><strong>拖入或选择视频工作流 JSON</strong>解析节点 → 映射 → 校验 → 发布</div>
        <input type="file" id="file-video" accept=".json,application/json" hidden>
      </div>
    </div>`;
  const rhFields = source === "runninghub" ? `
    <div class="card" style="margin-top:14px">
      <div class="card-title">RunningHub 云端配置</div>
      <div class="field-row three">
        <div class="field"><label>云端工作流 ID</label><input id="imp-rh-id" type="text" value="${esc(importState.rhWorkflowId)}" placeholder="例如 2125816369013936129"></div>
        <div class="field"><label>Endpoint 类型</label>
          <select id="imp-rh-endpoint">
            <option value="workflow" ${importState.rhEndpointType === "workflow" ? "selected" : ""}>workflow</option>
            <option value="ai-app" ${importState.rhEndpointType === "ai-app" ? "selected" : ""}>ai-app</option>
          </select>
        </div>
        <div class="field"><label>实例类型</label>
          <select id="imp-rh-instance">
            <option value="default" ${importState.rhInstanceType === "default" ? "selected" : ""}>default</option>
            <option value="plus" ${importState.rhInstanceType === "plus" ? "selected" : ""}>plus</option>
          </select>
        </div>
      </div>
      <div class="hint">云端导入只做映射与静态检查；API Key 在「运行状态 → RunningHub」配置。</div>
    </div>` : "";
  const migratePanel = source === "comfyui" ? `
    <div class="card" style="margin-top:14px">
      <label class="check-line"><input type="checkbox" id="imp-migrate-toggle" ${importState.migrateOpen ? "checked" : ""}> 需要从旧 ComfyUI 迁移模型（关联或复制）</label>
      <div class="card-sub">勾选后展开迁移设置；只写新 ComfyUI 的 models 目录，旧目录只读。</div>
      <div id="imp-migrate-panel" style="margin-top:10px"></div>
    </div>` : "";
  const currentPlatform = platforms.find((p) => p.id === importState.cliPlatform) || {};
  const cliPanel = source === "cli" ? `
    <div class="card">
      <div class="card-title">CLI 是怎么接进来的</div>
      <div class="roadmap" style="margin-top:8px">
        <div class="roadmap-item"><div class="roadmap-phase">01</div><div><strong>安装平台 CLI</strong><div class="small muted">UPdream 装到 <span class="mono">%USERPROFILE%\\bin\\updream.exe</span>；即梦 <span class="mono">dreamina-canvas</span>、RunningHub <span class="mono">rh</span> 安装后点「探测模型」再登记，无需手填命令。</div></div></div>
        <div class="roadmap-item"><div class="roadmap-phase">02</div><div><strong>拿到帮助与 Key</strong><div class="small muted">在终端运行 <span class="mono">&lt;cli&gt; --help</span>，把输出整段粘贴到下面；Key 从平台控制台获取。两者只保存在本机。</div></div></div>
        <div class="roadmap-item"><div class="roadmap-phase">03</div><div><strong>自动探测与映射</strong><div class="small muted">UPdream 调用 <span class="mono">model list</span>，即梦调用 <span class="mono">model ls</span>，RunningHub 调用 <span class="mono">rh model list</span>；结构化结果直接登记到 CLI 库用于端口映射。</div></div></div>
      </div>
      <div class="field-row two">
        <div class="field"><label>平台</label>
          <select id="imp-cli-platform">
            ${(platforms.length ? platforms : [{ id: "updream", name: "UPdream", available: true }]).map((p) =>
              `<option value="${esc(p.id)}" ${importState.cliPlatform === p.id ? "selected" : ""}>${esc(p.name)}${p.installed ? "" : "（未安装）"}${p.api_key_set ? " · Key 已配" : ""}</option>`).join("")}
          </select>
        </div>
        <div class="field"><label>API Key</label><input id="imp-cli-key" type="password" value="" placeholder="${currentPlatform.api_key_set ? "已配置 " + esc(currentPlatform.api_key_masked || "") + "，留空不变" : "平台 API Key"}"></div>
      </div>
      ${String(currentPlatform.cli || "").trim() ? "" : `
      <div class="field"><label>CLI 命令 / 路径</label><input id="imp-cli-command" type="text" value="" placeholder="例如 dreamina-canvas、rh 或 D:\\tools\\cli.exe"></div>`}
      <div class="field"><label>CLI 帮助文本（<span class="mono">--help</span> 输出）</label>
        <textarea id="imp-cli-help" style="min-height:150px;font-family:Cascadia Code,Consolas,monospace;font-size:12px" placeholder="把终端里 &lt;cli&gt; --help 的输出整段粘贴到这里">${esc(importState.cliHelp || currentPlatform.help_text || "")}</textarea>
      </div>
      <div style="display:flex;justify-content:flex-end;gap:10px">
        <button class="btn" id="imp-cli-save">保存平台配置</button>
        <button class="btn primary" id="imp-cli-probe">探测模型</button>
      </div>
      <div class="hint" style="margin-top:8px">即梦 / RunningHub 安装后无需填写命令，直接点「探测模型」；UPdream 命令按平台自动读取。帮助文本仅用于非结构化平台识别模型。</div>
    </div>
    ${(importState.cliCandidates || []).length ? `
    <div class="card" style="margin-top:14px">
      <div class="card-head">
        <div><div class="card-title">探测到 ${importState.cliCandidates.length} 个模型</div>
        <div class="card-sub">${esc((importState.cliProbeInfo && importState.cliProbeInfo.parser) === "updream" ? "来自 UPdream model list 的结构化探测" : (importState.cliProbeInfo && importState.cliProbeInfo.parser) === "jimeng" ? "来自即梦 CLI model ls 的结构化探测（图片 / 视频），已自动登记" : (importState.cliProbeInfo && importState.cliProbeInfo.parser) === "runninghub" ? "来自 RunningHub CLI model list 的全部模型（图片 / 视频），已自动登记" : "从 CLI 帮助文本解析，建议核对模型名")}</div></div>
        <button class="btn primary sm" id="imp-cli-register">登记选中</button>
      </div>
      <div class="table-wrap" style="margin-top:10px"><table>
        <thead><tr><th>选择</th><th>模型 Key</th><th>显示名</th><th>类型</th><th title="取自「传出」映射：标准槽位实际连到的工作流字段">能力</th></tr></thead>
        <tbody>${importState.cliCandidates.map((item, index) => `<tr>
          <td><input type="checkbox" data-cli-cand="${index}" checked></td>
          <td><input data-cli-cand-key="${index}" value="${esc(item.key)}" style="min-width:140px"></td>
          <td><input data-cli-cand-label="${index}" value="${esc(item.label || item.key)}" style="min-width:140px"></td>
          <td><select data-cli-cand-type="${index}">
            <option value="video" ${(item.type || guessCliType(item)) === "video" ? "selected" : ""}>视频</option>
            <option value="image" ${(item.type || guessCliType(item)) === "image" ? "selected" : ""}>图片</option>
          </select></td>
          <td class="small muted">${esc((item.generate_types || []).join(" / ") || "-")}</td>
        </tr>`).join("")}</tbody>
      </table></div>
    </div>` : ""}` : "";
  view.innerHTML = `
    <div class="${embedded ? "import-embedded" : ""}">
    <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
      ${embedded ? `<div class="card-title" style="margin:0">${
        source === "comfyui" ? "导入 ComfyUI 工作流" :
        source === "runninghub" ? "导入 RunningHub 工作流" : "接入 CLI 模型"}</div>`
        : `<div class="tabs">${tabs}</div>`}
    </div>
    <div style="margin-top:14px">${source === "cli" ? cliPanel : dropzones + rhFields + migratePanel}</div>
    ${source === "cli" ? "" : `<div id="import-report" style="margin-top:16px"></div>`}
    ${embedded ? "" : `<div class="card" style="margin-top:16px"><div class="roadmap">
      <div class="roadmap-item"><div class="roadmap-phase">01</div><div><strong>解析与分类</strong><div class="small muted">识别 API/UI 格式、节点类与保存节点；非生成工作流直接拒绝。</div></div></div>
      <div class="roadmap-item"><div class="roadmap-phase">02</div><div><strong>自动映射</strong><div class="small muted">规则优先，LLM 在候选槽位上修正，低置信度进入人工映射。</div></div></div>
      <div class="roadmap-item"><div class="roadmap-phase">03</div><div><strong>双层校验</strong><div class="small muted">ComfyUI 走静态检查 + 实跑；RunningHub 只做映射与云端配置检查。</div></div></div>
      <div class="roadmap-item"><div class="roadmap-phase">04</div><div><strong>错误分类与代修</strong><div class="small muted">E_NOT_WORKFLOW / E_NO_COMFY / E_NODE_MISSING / E_MODEL_MISSING / E_NO_CLOUD / E_RUN_FAILED。</div></div></div>
    </div></div>`}
    </div>
  `;
  $$("[data-import-source]", view).forEach((node) => node.addEventListener("click", () => {
    importState.source = node.dataset.importSource;
    importState.raw = null;
    importState.report = null;
    importState.mapping = {};
    importState.issues = [];
    importState.publishedId = "";
    renderImport(view);
  }));
  if (source === "cli") {
    const formPayload = () => {
      const commandInput = $("#imp-cli-command");
      return {
        id: $("#imp-cli-platform").value,
        cli: (commandInput ? commandInput.value : String(currentPlatform.cli || "")).trim(),
        api_key: $("#imp-cli-key").value || "",
        help_text: $("#imp-cli-help").value || "",
      };
    };
    $("#imp-cli-platform").addEventListener("change", () => {
      importState.cliPlatform = $("#imp-cli-platform").value;
      importState.cliHelp = "";
      importState.cliCandidates = [];
      importState.cliProbeInfo = null;
      renderImport(view);
    });
    $("#imp-cli-save").addEventListener("click", async () => {
      const payload = formPayload();
      if (!payload.cli && payload.id !== "jimeng" && payload.id !== "runninghub") {
        toast("请填写 CLI 命令或路径", "error");
        return;
      }
      try {
        await api("/cli/platforms", { method: "POST", body: payload });
        toast("平台配置已保存", "ok");
        importState.cliHelp = payload.help_text;
        await renderImport(view);
      } catch (err) {
        toast(err.message, "error");
      }
    });
    $("#imp-cli-probe").addEventListener("click", async () => {
      const payload = formPayload();
      if (!payload.cli && payload.id !== "jimeng" && payload.id !== "runninghub") {
        toast("请填写 CLI 命令或路径", "error");
        return;
      }
      const button = $("#imp-cli-probe");
      button.disabled = true;
      button.textContent = "探测中…";
      try {
        await api("/cli/platforms", { method: "POST", body: payload });
        const result = await api("/cli/platforms/probe", {
          method: "POST",
          body: { ...payload, register: false },
        });
        const probe = result.probe || {};
        importState.cliHelp = payload.help_text || probe.help || "";
        importState.cliCandidates = probe.candidates || [];
        importState.cliProbeInfo = probe;
        if (!probe.ok && probe.error) toast(probe.error, "error");
        else toast(`探测到 ${importState.cliCandidates.length} 个候选模型`, "ok");
        await renderImport(view);
      } catch (err) {
        toast(err.message, "error");
        button.disabled = false;
        button.textContent = "探测模型";
      }
    });
    const register = $("#imp-cli-register");
    if (register) register.addEventListener("click", async () => {
      const chosen = [];
      $$("[data-cli-cand]", view).forEach((box) => {
        if (!box.checked) return;
        const index = box.dataset.cliCand;
        const key = ($(`[data-cli-cand-key="${index}"]`).value || "").trim();
        if (!key) return;
        const base = importState.cliCandidates[index] || {};
        const typeSel = $(`[data-cli-cand-type="${index}"]`);
        chosen.push({
          ...base,
          key,
          label: ($(`[data-cli-cand-label="${index}"]`).value || key).trim(),
          platform: $("#imp-cli-platform").value,
          type: (typeSel && typeSel.value) || base.type || guessCliType(base),
          enabled: true,
          create: true,
        });
      });
      if (!chosen.length) {
        toast("请至少勾选一个模型", "error");
        return;
      }
      let count = 0;
      for (const item of chosen) {
        try {
          await api("/cli/models", { method: "POST", body: item });
          count += 1;
        } catch (err) {
          toast("登记失败 " + item.key + "：" + err.message, "error");
        }
      }
      toast(`已登记 ${count} 个 CLI 模型，可到「CLI 库」查看`, "ok");
      importState.cliCandidates = [];
      await renderImport(view);
    });
    return;
  }
  if (source === "runninghub") {
    ["imp-rh-id", "imp-rh-endpoint", "imp-rh-instance"].forEach((id) => {
      const el = $("#" + id);
      if (!el) return;
      el.addEventListener("change", () => {
        importState.rhWorkflowId = ($("#imp-rh-id").value || "").trim();
        importState.rhEndpointType = $("#imp-rh-endpoint").value;
        importState.rhInstanceType = $("#imp-rh-instance").value;
      });
      el.addEventListener("input", () => {
        importState.rhWorkflowId = ($("#imp-rh-id").value || "").trim();
      });
    });
  }
  if (source === "comfyui") {
    $("#imp-migrate-toggle").addEventListener("change", () => {
      importState.migrateOpen = $("#imp-migrate-toggle").checked;
      const panel = $("#imp-migrate-panel");
      if (importState.migrateOpen) {
        renderMigrate(panel);
      } else {
        panel.innerHTML = "";
      }
    });
    if (importState.migrateOpen) renderMigrate($("#imp-migrate-panel"));
  }
  bindImportDropzones(view);
  renderImportReport();
}

function bindImportDropzones(view) {
  const pairs = [["dz-image", "file-image", "image"], ["dz-video", "file-video", "video"]];
  for (const [dzId, fileId, hint] of pairs) {
    const zone = $("#" + dzId, view);
    const file = $("#" + fileId, view);
    if (!zone || !file) continue;
    zone.addEventListener("click", () => file.click());
    zone.addEventListener("dragover", (event) => {
      event.preventDefault();
      zone.classList.add("over");
    });
    zone.addEventListener("dragleave", () => zone.classList.remove("over"));
    zone.addEventListener("drop", (event) => {
      event.preventDefault();
      zone.classList.remove("over");
      const dropped = event.dataTransfer.files && event.dataTransfer.files[0];
      if (dropped) loadImportFile(dropped, hint);
    });
    file.addEventListener("change", () => {
      if (file.files[0]) loadImportFile(file.files[0], hint);
      file.value = "";
    });
  }
}

async function loadImportFile(file, hint) {
  if (!/\.json$/i.test(file.name)) {
    toast("请选择 .json 工作流文件", "error");
    return;
  }
  if (file.size > 8 * 1024 * 1024) {
    toast("文件超过 8MB，请确认是 ComfyUI API 工作流", "error");
    return;
  }
  let raw = null;
  try {
    raw = JSON.parse(await file.text());
  } catch (err) {
    toast("JSON 解析失败：" + err.message, "error");
    return;
  }
  importState.raw = raw;
  importState.fileName = file.name;
  importState.mediaHint = hint;
  importState.report = null;
  importState.mapping = {};
  importState.issues = [];
  importState.live = null;
  importState.ready = false;
  importState.publishedId = "";
  importState.name = file.name.replace(/\.json$/i, "");
  importState.id = "";
  importState.overwrite = false;
  await analyzeImport();
}

async function analyzeImport() {
  if (!importState.raw || importState.analyzing) return;
  importState.analyzing = true;
  importState.report = null;
  renderImportReport();
  try {
    const data = await api("/import/analyze", {
      method: "POST",
      body: {
        workflow: importState.raw,
        media_type: importState.mediaHint,
        use_llm: importState.useLlm,
      },
    });
    const report = data.report || {};
    importState.report = report;
    importState.mapping = report.mapping || {};
    importState.issues = report.issues || [];
    importState.live = null;
    importState.ready = false;
    if (report.media_type) importState.mediaHint = report.media_type;
    if (!data.llm_available) importState.useLlm = false;
    if (!report.ok) toast((report.error && report.error.message) || "分析失败", "error");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    importState.analyzing = false;
    renderImportReport();
  }
}

async function validateImport(live) {
  if (!importState.raw || importState.validating) return;
  if (live && !(await uiConfirm("实跑会在本地 ComfyUI 以低分辨率/短时长真正执行一次，可能占用几十秒到几分钟。继续？", { tone: "primary" }))) {
    return;
  }
  importState.validating = true;
  renderImportReport();
  try {
    const data = await api("/import/validate", {
      method: "POST",
      body: {
        workflow: importState.raw,
        media_type: importState.mediaHint,
        mapping: importState.mapping,
        live,
        source: importState.source,
        runninghub_workflow_id: importState.rhWorkflowId,
      },
    });
    importState.issues = data.issues || [];
    importState.live = data.live || null;
    importState.ready = !!data.ready;
    if (data.mapping) importState.mapping = data.mapping;
    toast(live ? "实跑流程已结束" : (data.ready ? "静态校验通过" : "仍有问题需要处理"),
      data.ready ? "ok" : "error");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    importState.validating = false;
    renderImportReport();
  }
}

async function publishImport() {
  if (!importState.raw || importState.publishing) return;
  if (!importState.mapping.prompt_node) {
    toast("mapping 缺少 prompt_node，请补齐提示词映射", "error");
    return;
  }
  importState.publishing = true;
  renderImportReport();
  const codes = (importState.issues || []).map((item) => item.code);
  const staticOk = !codes.some((code) => ["E_NOT_WORKFLOW", "E_NO_COMFY",
    "E_NODE_MISSING", "E_MODEL_MISSING", "E_MAPPING_FAILED", "E_NO_CLOUD"].includes(code));
  const liveOk = !!(importState.live && importState.live.ok);
  try {
    const data = await api("/import/publish", {
      method: "POST",
      body: {
        workflow: importState.raw,
        media_type: importState.mediaHint,
        mapping: importState.mapping,
        name: importState.name || "",
        id: importState.id || "",
        overwrite: !!importState.overwrite,
        static_status: staticOk ? "ok" : "failed",
        live_status: liveOk ? "ok" : "untested",
        source: importState.source,
        runninghub_workflow_id: importState.rhWorkflowId,
        endpoint_type: importState.rhEndpointType,
        instance_type: importState.rhInstanceType,
      },
    });
    importState.publishedId = (data.workflow && data.workflow.id) || "";
    toast("已发布：" + ((data.workflow && data.workflow.name) || importState.publishedId));
    state.workflows = null;
  } catch (err) {
    toast(err.message, "error");
  } finally {
    importState.publishing = false;
    renderImportReport();
  }
}

function importMapField(key, label, placeholder, value) {
  const raw = value === undefined ? importState.mapping[key] : value;
  const text = Array.isArray(raw) ? raw.join(",") : (raw == null ? "" : String(raw));
  return `<div class="field"><label>${esc(label)}</label>
    <input data-map="${esc(key)}" value="${esc(text)}" placeholder="${esc(placeholder || "")}">
  </div>`;
}

function renderImportReport() {
  const box = $("#import-report");
  if (!box) return;
  if (!importState.raw) {
    box.innerHTML = `<div class="card small muted">尚未选择工作流文件。图片和视频各有一个上传入口，上传后会自动做解析、分类和映射建议。<br>
      仅支持 ComfyUI「导出（API）」得到的 JSON：UI 格式只记录画布布局与控件值顺序、没有参数名，无法提交执行，会被拒绝并提示重新导出。</div>`;
    return;
  }
  const isCloud = importState.source === "runninghub";
  const report = importState.report || {};
  const mapping = importState.mapping || {};
  const issues = importState.issues || [];
  const busy = importState.analyzing || importState.validating;
  const type = importState.mediaHint || report.media_type || "";
  const confidence = report.confidence || {};
  const issuesHtml = issues.length ? issues.map((item) => {
    const details = Array.isArray(item.detail) ? item.detail.slice(0, 6) : [];
    let detailText = "";
    if (details.length) {
      detailText = details.map((d) => {
        if (typeof d === "string") return esc(d);
        if (d.class_type) return esc(`${d.node || ""} ${d.class_type}${d.input ? " · " + d.input : ""}${d.value ? " = " + d.value : ""}`);
        if (d.slot) return esc(`${d.slot}：${d.message || ""}`);
        return esc(JSON.stringify(d));
      }).join("<br>");
    }
    return `<div class="warning-item"><span class="dot err"></span><div>
      <div><strong>${esc(item.code || "错误")}</strong> <span class="small muted">${esc(item.title || "")}</span></div>
      <div class="small muted">${esc(item.message || "")}</div>
      ${item.why ? `<div class="small muted" style="margin-top:3px">${esc(item.why)}</div>` : ""}
      <div class="small muted">解决：${esc(item.hint || "")}</div>
      ${detailText ? `<div class="target" style="margin-top:4px">${detailText}</div>` : ""}
    </div></div>`;
  }).join("") : `<div class="small muted">暂无问题。${isCloud ? "RunningHub 导入建议先补全云端工作流 ID，再做静态校验。" : "建议至少跑一次静态校验，再用「实跑测试」确认能真正出片。"}</div>`;
  const liveHtml = importState.live
    ? `<div class="card-sub" style="margin-top:8px">实跑：${importState.live.ok ? badge("通过", "local") : badge("失败", "off")}
        ${importState.live.prompt_id ? `<span class="mono small">prompt ${esc(importState.live.prompt_id)}</span>` : ""}</div>`
    : "";
  const confidenceHtml = Object.keys(confidence).length
    ? `<div class="chip-list" style="margin:8px 0 4px">${Object.entries(confidence).map(([k, v]) =>
      `<span class="badge">${esc(k)} ${Math.round(Number(v) * 100)}%</span>`).join("")}</div>`
    : "";
  const publishedHtml = importState.publishedId
    ? `<div class="card-sub" style="margin-top:8px">已发布 ID：<span class="mono">${esc(importState.publishedId)}</span>
        · <a href="${isCloud ? "#/rh-workflows" : "#/workflows"}">去${isCloud ? " RunningHub " : " ComfyUI "}工作流库</a> · <a href="#/ports">绑定到端口</a></div>`
    : "";

  box.innerHTML = `
    <div class="card">
      <div class="card-title">${esc(importState.fileName || "工作流")}
        ${typeBadge(type)} ${report.node_count ? badge(report.node_count + " 节点") : ""}
        ${mapping.save_node ? badge("输出 " + mapping.save_node, "ok") : badge("未识别输出节点", "warn")}
        ${report.llm && report.llm.used ? badge("LLM 已修正", "info") : ""}
      </div>
      <div class="card-sub">${busy ? (importState.analyzing ? "正在解析与映射…" : "正在校验…") : (report.status === "mapped" ? "规则映射已完成，可校验或发布" : "请检查下面的问题后再发布")}</div>
      ${liveHtml}
      ${publishedHtml}
      <div class="form-actions" style="justify-content:flex-start;margin-top:12px">
        <label class="small muted"><input type="checkbox" id="import-use-llm" ${importState.useLlm ? "checked" : ""}> 使用 LLM 修正映射</label>
        <button class="btn" id="btn-import-reanalyze" ${busy ? "disabled" : ""}>重新分析</button>
        <button class="btn" id="btn-import-static" ${busy ? "disabled" : ""}>${isCloud ? "云端配置校验" : "静态校验"}</button>
        ${isCloud ? "" : `<button class="btn" id="btn-import-live" ${busy ? "disabled" : ""}>实跑测试</button>`}
      </div>
    </div>
    <div class="card" style="margin-top:12px">
      <div class="card-head">
        <div>
          <div class="card-title">映射摘要</div>
          <div class="card-sub">由解析结果自动填充，展示 UPdream 参数最终落到哪个节点与字段；修改下方映射会实时更新。</div>
        </div>
        ${mapping.save_node ? badge("输出节点 " + mapping.save_node, "ok") : badge("缺输出节点", "warn")}
      </div>
      <div class="table-wrap" style="margin-top:10px"><table>
        <thead><tr><th>UPdream 槽位</th><th>对应节点</th><th>字段 / 单位</th><th>状态</th></tr></thead>
        <tbody id="import-map-summary-body">${mappingSummaryRows(mapping, importState.raw)}</tbody>
      </table></div>
      <div class="hint">输出节点用于确认最终出片（SaveImage / VHS_VideoCombine 等）；参考图/音频节点按顺序对应请求里的媒体数组。</div>
    </div>
    <div class="card" style="margin-top:12px">
      <div class="card-title">映射对齐</div>
      <div class="card-sub">节点 id 与字段名来自工作流本身；LLM 只做建议，发布前请确认提示词、尺寸、时长和保存节点。</div>
      ${confidenceHtml}
      <div class="field-row three">
        ${importMapField("prompt_node", "提示词节点 prompt_node", "如 230")}
        ${importMapField("prompt_field", "提示词字段 prompt_field", "如 prompt / text / value")}
        ${importMapField("negative_prompt_node", "负向提示词节点", "可选")}
      </div>
      <div class="field-row three">
        ${importMapField("resolution_node", "比例/尺寸节点", "ResolutionSelector / EmptyLatent")}
        ${importMapField("resolution_field", "比例字段", "如 aspect_ratio")}
        ${importMapField("megapixels_field", "像素数字段", "如 megapixels")}
      </div>
      <div class="field-row three">
        ${importMapField("dimension_node", "宽高节点", "可选，与比例二选一")}
        ${importMapField("width_field", "宽字段", "如 width")}
        ${importMapField("height_field", "高字段", "如 height")}
      </div>
      <div class="field-row three">
        ${importMapField("duration_node", "时长节点", "视频必填")}
        ${importMapField("duration_field", "时长字段", "length / frames / duration")}
        ${importMapField("duration_unit", "时长单位", "frames 或 seconds")}
      </div>
      <div class="field-row three">
        ${importMapField("seed_node", "种子节点", "可选")}
        ${importMapField("seed_field", "种子字段", "seed / noise_seed")}
        ${importMapField("fps", "帧率 fps", "可选")}
      </div>
      <div class="field-row three">
        ${importMapField("ref_image_nodes", "参考图节点", "逗号分隔，如 231,232")}
        ${importMapField("ref_audio_nodes", "参考音频节点", "逗号分隔")}
        ${importMapField("ref_video_nodes", "参考视频节点", "逗号分隔")}
      </div>
      <div class="field-row">
        ${importMapField("save_node", "保存/输出节点", "用于确认出片节点")}
        <div class="field"><label>识别到的角色</label>
          <div class="small muted">${report.extras && report.extras.roles && Object.keys(report.extras.roles).length
            ? Object.entries(report.extras.roles).map(([node, role]) => `${node} → ${role}`).join("，")
            : "未识别到首帧/尾帧角色"}</div>
        </div>
      </div>
    </div>
    <div class="card" style="margin-top:12px">
      <div class="card-title">校验结果</div>
      <div class="warning-list" style="margin-top:10px">${issuesHtml}</div>
    </div>
    <div class="card" style="margin-top:12px">
      <div class="card-title">发布入库</div>
      <div class="card-sub">发布后出现在「工作流库」，可在端口页绑定为本地默认工作流。</div>
      <div class="field-row three">
        <div class="field"><label>名称</label><input id="import-name" value="${esc(importState.name)}" placeholder="如 H3 标准 25步"></div>
        <div class="field"><label>工作流 ID（可留空自动生成）</label><input id="import-id" value="${esc(importState.id)}" placeholder="imported_xxxxxxxx"></div>
        <div class="field"><label>覆盖</label>
          <label class="small muted" style="padding-top:6px"><input type="checkbox" id="import-overwrite" ${importState.overwrite ? "checked" : ""}> 同 ID 已存在时覆盖</label>
        </div>
      </div>
      <div class="form-actions">
        <button class="btn primary" id="btn-import-publish" ${busy || importState.publishing ? "disabled" : ""}>${importState.publishing ? "发布中…" : "发布入库"}</button>
      </div>
    </div>
  `;

  $("#import-use-llm", box)?.addEventListener("change", (event) => {
    importState.useLlm = event.target.checked;
  });
  $("#btn-import-reanalyze", box)?.addEventListener("click", analyzeImport);
  $("#btn-import-static", box)?.addEventListener("click", () => validateImport(false));
  $("#btn-import-live", box)?.addEventListener("click", () => validateImport(true));
  $("#btn-import-publish", box)?.addEventListener("click", publishImport);
  $("#import-name", box)?.addEventListener("input", (event) => {
    importState.name = event.target.value;
  });
  $("#import-id", box)?.addEventListener("input", (event) => {
    importState.id = event.target.value;
  });
  $("#import-overwrite", box)?.addEventListener("change", (event) => {
    importState.overwrite = event.target.checked;
  });
  $$("[data-map]", box).forEach((input) => {
    input.addEventListener("input", (event) => {
      const key = event.target.dataset.map;
      const value = event.target.value;
      if (["ref_image_nodes", "ref_audio_nodes", "ref_video_nodes"].includes(key)) {
        importState.mapping[key] = value.split(/[,，\s]+/).filter(Boolean);
      } else {
        importState.mapping[key] = value;
      }
      const summary = $("#import-map-summary-body", box);
      if (summary) summary.innerHTML = mappingSummaryRows(importState.mapping, importState.raw);
    });
  });
}

/* ---------------- CLI 库 ---------------- */

async function renderCli(view) {
  cliLibHost = view;
  view.innerHTML = `<div class="empty">正在读取 CLI 模型注册表…</div>`;
  let data = null;
  try {
    data = await api("/cli/models");
  } catch (err) {
    view.innerHTML = `<div class="card"><div class="card-title">CLI 库不可用</div>
      <div class="small muted" style="margin-top:8px">${esc(err.message)}</div></div>`;
    return;
  }
  state.cliRegistry = data.registry;
  const models = (data.registry && data.registry.models) || [];
  const platforms = data.platforms || [];
  const auth = data.auth || {};
  const boundSet = new Set(data.bound_keys || []);
  const isUsable = (item) => item.usable === true || boundSet.has(item.key);
  const availableModels = models.filter(isUsable);
  const tab = state.cliTab === "probe" ? "probe" : "available";
  const platformNames = {};
  for (const p of platforms) platformNames[p.id] = p.name;
  const platformName = (item) => platformNames[item.platform || "updream"] || "UPdream";

  const modelRow = (item, mode) => {
    const smoke = item.smoke || {};
    let status = "";
    if (mode === "available") {
      const marks = [];
      if (item.usable) marks.push(item.smoke && item.smoke.ok
        ? badge("映射已验证", "ok") : badge("可用", "ok"));
      if (boundSet.has(item.key)) marks.push(badge("端口引用", "cli"));
      status = marks.join(" ");
    } else if (item.usable) {
      status = badge("可用", "ok");
    } else if (smoke.at && smoke.ok === false) {
      status = badge("未通过", "warn");
    }
    const smokeSummary = mode === "probe" && smoke.summary
      ? `<span class="faint">${esc(smoke.summary)}</span>` : "";
    const smokeButton = mode === "probe"
      ? `<button class="btn sm" data-cli-smoke="${esc(item.key)}">${item.usable ? "重新测试" : "测试链接"}</button>`
      : "";
    return `
    <tr>
      <td>
        <div style="font-weight:600">${esc(platformName(item))} CLI · ${esc(item.label || item.key)} ${item.draft ? badge("草稿", "warn") : ""}</div>
        <div class="mono faint">${esc(item.key)} · CLI ${esc(item.cli_model || item.key)}</div>
        <div class="small muted">${esc(item.notes || "")}</div>
        <div class="small">${status} ${smokeSummary}</div>
      </td>
      <td>${typeBadge(item.type)}</td>
      <td>${badge(platformName(item) + " CLI", "cli")}</td>
      <td class="small">${esc((item.generate_types || []).join(" / ") || "-")}<div class="faint">${(item.resolutions || []).join(" / ") || "分辨率未登记"}</div></td>
      <td class="right">
        <div class="row-actions" style="justify-content:flex-end">
          ${smokeButton}
          ${mode === "available" ? `<button class="btn sm" data-cli-detail="${esc(item.key)}">详情</button>` : ""}
          <button class="btn sm" data-cli-export="${esc(item.key)}">导出</button>
          <button class="btn sm danger" data-cli-delete="${esc(item.key)}"${mode === "probe" ? ' data-cli-confirm="1"' : ""}>删除</button>
        </div>
      </td>
    </tr>`;
  };

  const showSmokeResult = (item, result) => {
    const issues = (result.issues || []).filter(Boolean);
    const suggestions = (result.suggestions || []).filter(Boolean);
    const confidence = typeof result.confidence === "number"
      ? Math.round(result.confidence * 100) + "%" : "-";
    openModal({
      title: "映射校验未通过 · " + (item.label || item.key || ""),
      body: `<div class="small">${esc(result.summary || "映射校验未通过")}</div>
        <div class="small muted" style="margin-top:6px">模型 <span class="mono">${esc(item.key || "")}</span> · 置信度 ${esc(confidence)}</div>
        ${issues.length ? `<div style="margin-top:14px"><div class="small" style="font-weight:600">问题</div><ul class="small">${issues.map((text) => `<li>${esc(text)}</li>`).join("")}</ul></div>` : ""}
        ${suggestions.length ? `<div style="margin-top:10px"><div class="small" style="font-weight:600">建议</div><ul class="small">${suggestions.map((text) => `<li>${esc(text)}</li>`).join("")}</ul></div>` : ""}`,
      footer: `<button class="btn" data-close="1">关闭</button>`,
    });
  };

  const CLI_SLOT_PARAMS = ["duration", "resolution", "aspect_ratio", "ref_images",
    "generate_type", "audio", "ref_audios", "ref_videos", "seed", "fps", "megapixels"];
  const openCliModelDetail = (item) => {
    const slotMap = item.slot_map || {};
    const paramSelect = (slot, fallback) => {
      const current = slotMap[slot] || fallback;
      const options = CLI_SLOT_PARAMS.includes(current)
        ? CLI_SLOT_PARAMS : [current, ...CLI_SLOT_PARAMS];
      return `<select data-cli-slot="${esc(slot)}">${options.map((param) =>
        `<option value="${esc(param)}" ${param === current ? "selected" : ""}>${esc(param)}</option>`).join("")}</select>`;
    };
    const rows = [
      ["text / prompt", "提示词", `<span class="mono">--prompt（固定）</span>`, badge("已接入", "ok")],
      ["images[]", "参考图，按顺序", paramSelect("images", "ref_images"), badge("已接入", "ok")],
      ["ratio / aspect_ratio", "画面比例", paramSelect("ratio", "aspect_ratio"), badge("已接入", "ok")],
      ["resolution / megapixels", "分辨率或像素", paramSelect("resolution", "resolution"), badge("已接入", "ok")],
      ["duration", "视频时长", paramSelect("duration", "duration"), badge("已接入", "ok")],
      ["generate_type", "文生视频 / 参考图模式", paramSelect("generate_type", "generate_type"), badge("已接入", "ok")],
      ["audios[]", "参考音频", paramSelect("audios", "ref_audios"),
        slotMap.audios ? badge("已接入", "ok") : badge("未配置", "warn")],
      ["videos[]", "参考视频", paramSelect("videos", "ref_videos"),
        slotMap.videos ? badge("已接入", "ok") : badge("未配置", "warn")],
      ["seed", "种子", paramSelect("seed", "seed"),
        slotMap.seed ? badge("已接入", "ok") : badge("未配置", "warn")],
    ];
    const body = `
      <dl class="kv">
        <dt>模型</dt><dd>${esc(item.label || item.key)} ${item.draft ? badge("草稿", "warn") : ""}</dd>
        <dt>Key</dt><dd class="mono">${esc(item.key)}</dd>
        <dt>平台 / CLI 模型</dt><dd>${esc(platformName(item))} · <span class="mono">${esc(item.cli_model || item.key)}</span></dd>
        <dt>能力</dt><dd>${esc((item.generate_types || []).join(" / ") || "-")} · ${esc(item.type || "")}</dd>
        <dt>分辨率</dt><dd>${esc((item.resolutions || []).join(" / ") || "-")}</dd>
        <dt>时长</dt><dd>${esc((item.durations || []).join(" / ") || "-")}</dd>
        <dt>固定参数</dt><dd class="mono">${esc(JSON.stringify(item.params || {}))}</dd>
        <dt>说明</dt><dd>${esc(item.notes || "-")}</dd>
      </dl>
      <div class="section-title">UPdream 数据槽位 → CLI 参数 <span class="line"></span></div>
      <div class="small muted">提示词固定走 <span class="mono">--prompt</span>；其余槽位可选择写入 <span class="mono">--param</span> 的参数名。参考视频/音频与种子仅在填写参数名后转发，模型不支持时会自动去掉重试。</div>
      <div class="table-wrap" style="margin-top:10px"><table class="small">
        <thead><tr><th>UPdream 数据</th><th>说明</th><th>CLI 参数</th><th>状态</th></tr></thead>
        <tbody>${rows.map((row) => `<tr>
          <td class="mono">${esc(row[0])}</td><td>${esc(row[1])}</td><td>${row[2]}</td><td>${row[3]}</td>
        </tr>`).join("")}</tbody>
      </table></div>
      <div style="display:flex;justify-content:flex-end;margin-top:10px">
        <button class="btn primary" id="cli-slot-save">保存映射</button>
      </div>`;
    const modal = openModal({
      title: "CLI 模型详情",
      body,
      wide: true,
      footer: `<button class="btn ghost" data-close="1">关闭</button>`,
    });
    $("#cli-slot-save", modal).addEventListener("click", async () => {
      const button = $("#cli-slot-save", modal);
      const slot_map = {};
      $$("[data-cli-slot]", modal).forEach((select) => {
        slot_map[select.dataset.cliSlot] = select.value;
      });
      button.disabled = true;
      button.textContent = "保存中…";
      try {
        await api("/cli/models", { method: "POST", body: { key: item.key, slot_map } });
        toast("CLI 槽位映射已保存", "ok");
        closeModal();
        await renderCli(cliLibHost || $("#view"));
      } catch (err) {
        toast(err.message, "error");
        button.disabled = false;
        button.textContent = "保存映射";
      }
    });
  };

  const platformCard = (platform) => {
    const items = models.filter((m) => (m.platform || "updream") === platform.id);
    const autoCli = platform.id === "jimeng" || platform.id === "runninghub";
    const cliName = platform.id === "runninghub" ? "rh" : "dreamina-canvas";
    const collapsed = state.cliCollapsed[platform.id] !== false;
    const status = platform.installed
      ? badge("已安装", "ok") : badge("未安装", "warn");
    const emptyText = autoCli && !platform.installed
      ? `未检测到本地 ${platform.name} CLI（${cliName}）：安装后点「探测模型」才会登记模型`
      : "该平台还没有模型；确认 CLI 已安装并有可用模型后刷新本页";
    const table = items.length ? `
      <div class="table-wrap"><table>
        <thead><tr><th>名称</th><th>类型</th><th>来源</th><th title="取自「传出」映射：标准槽位实际连到的工作流字段">能力</th><th></th></tr></thead>
        <tbody>${items.map((item) => modelRow(item, "probe")).join("")}</tbody>
      </table></div>` : `<div class="empty">${emptyText}</div>`;
    const probeButton = platform.id === "updream"
      ? (auth.ok ? `<button class="btn sm" data-cli-probe-updream>探测模型</button>` : "")
      : (platform.installed ? `<button class="btn sm" data-cli-probe-platform="${esc(platform.id)}">探测模型</button>` : "");
    const cliPath = platform.id === "updream" ? (auth.cli || "") : (platform.cli || "");
    const pathText = cliPath || (autoCli || platform.id === "updream" ? "未检测到本地 CLI" : "CLI 未配置");
    const authWarning = platform.id === "updream" && !auth.ok
      ? `<div class="warning-item" style="margin:14px 18px 0"><span class="dot err"></span><div><div><strong>UPdream CLI 未登录</strong></div><div class="small muted">${esc(auth.error || "请在终端执行 updream auth login")}</div></div></div>`
      : "";
    return `<div class="card cli-card" data-cli-card="${esc(platform.id)}">
      <div class="cli-card-head">
        <div class="cli-card-main">
          <div class="card-title">${esc(platform.name)} CLI ${status} ${platform.api_key_set ? badge("Key 已配置", "ok") : ""}</div>
          <div class="card-sub">${esc(platform.note || "")} · <span data-cli-count data-cli-total="${items.length}">${items.length}</span> 个模型</div>
        </div>
        <div class="cli-card-tools">
          <span class="mono faint cli-path" title="${esc(pathText)}">${esc(pathText)}</span>
          ${probeButton}
          <input class="cli-search-input" type="search" data-cli-search="${esc(platform.id)}"
            value="${esc(state.cliSearch[platform.id] || "")}" placeholder="搜索模型…" ${items.length ? "" : "disabled"}>
          <button class="btn sm" data-cli-toggle="${esc(platform.id)}" aria-expanded="${collapsed ? "false" : "true"}">${collapsed ? "展开" : "收起"}</button>
        </div>
      </div>
      <div class="cli-card-body" data-cli-body="${esc(platform.id)}" ${collapsed ? "hidden" : ""}>
        ${authWarning}
        ${table}
      </div>
    </div>`;
  };

  const availableCard = `<div class="card">
      <div class="card-title">可用模型 ${badge(availableModels.length + " 个", "ok")}</div>
      <div class="card-sub">已通过映射校验、手动启用或已被端口引用的 CLI 模型；可安全接入生成任务。</div>
      ${availableModels.length ? `
        <div class="table-wrap"><table>
          <thead><tr><th>名称</th><th>类型</th><th>来源</th><th title="取自「传出」映射：标准槽位实际连到的工作流字段">能力</th><th></th></tr></thead>
          <tbody>${availableModels.map((item) => modelRow(item, "available")).join("")}</tbody>
        </table></div>` : `<div class="empty">暂无可用模型：到「模型探测」对模型点击「测试链接」，映射校验通过后会自动出现在这里。</div>`}
    </div>`;
  const probeHint = `<div class="card-sub" style="margin:0 2px 12px">「测试链接」只做映射冒烟校验：读取 CLI 实时元数据，由 LLM 核对端点、必需参数与生成模式，不实际生成、不扣费；通过后模型会进入「可用模型」。</div>`;

  const installedPlatforms = platforms.filter((platform) => platform.installed).length;
  view.innerHTML = `
    ${sectionHead("CLI 模型概览", "CLI 库按平台管理本地命令行模型；只有通过映射校验或被端口引用的模型才会进入「可用模型」，可直接绑定到端口。")}
    ${overviewTiles([
      {
        name: "CLI 平台",
        value: `${installedPlatforms}/${platforms.length}`,
        badge: badge(auth.ok ? "UPdream 已登录" : "UPdream 未登录", auth.ok ? "ok" : "warn"),
        desc: "平台来自本地 CLI 探测；未安装的平台无法读取模型列表。",
        meta: `已安装 ${installedPlatforms} 个 · 共 ${platforms.length} 个`,
        tone: installedPlatforms === platforms.length && platforms.length ? "ok" : "warn",
      },
      {
        name: "注册模型",
        value: models.length,
        desc: "已登记到 CLI 注册表的模型，包含探测候选与草稿。",
        meta: "在「模型探测」中逐个测试",
      },
      {
        name: "可用模型",
        value: availableModels.length,
        tone: availableModels.length ? "ok" : "warn",
        badge: badge(availableModels.length ? "可接入" : "暂无", availableModels.length ? "ok" : "warn"),
        desc: "通过映射校验、手动启用或被端口引用，可安全接入生成任务。",
        meta: "可绑定到端口",
      },
      {
        name: "端口引用",
        value: boundSet.size,
        desc: "当前被端口绑定使用的 CLI 模型数量；删除前请先解除端口引用。",
        meta: boundSet.size ? "正在被端口使用" : "暂无端口引用",
      },
    ])}
    <div class="tabs" style="margin-top:14px">
      <button class="tab ${tab === "available" ? "active" : ""}" data-cli-tab="available">可用模型 · ${availableModels.length}</button>
      <button class="tab ${tab === "probe" ? "active" : ""}" data-cli-tab="probe">模型探测 · ${models.length}</button>
    </div>
    <div class="base-layout">
      <div class="base-main" id="lib-main"></div>
    </div>`;
  $("#lib-main").innerHTML = tab === "available"
    ? availableCard
    : `${probeHint}${platforms.map(platformCard).join("")}`;
  $$("[data-cli-tab]", view).forEach((button) => button.addEventListener("click", async () => {
    if (button.dataset.cliTab === tab) return;
    state.cliTab = button.dataset.cliTab;
    await renderCli(view);
  }));
  $$("[data-cli-probe-updream]", view).forEach((button) => button.addEventListener("click", async () => {
    button.disabled = true;
    button.textContent = "探测中…";
    try {
      const result = await api("/cli/probe", { method: "POST", body: { merge: true } });
      const probe = result.probe || {};
      toast(probe.ok ? "探测完成，新增 " + (result.added || []).length + " 个候选模型"
        : ("探测失败：" + (probe.error || "")), probe.ok ? "ok" : "error");
      state.cliCollapsed.updream = false;
      await renderCli(view);
    } catch (err) {
      toast(err.message, "error");
      button.disabled = false;
      button.textContent = "探测模型";
    }
  }));
  $$("[data-cli-card]", view).forEach((card) => {
    const search = card.querySelector("[data-cli-search]");
    const body = card.querySelector("[data-cli-body]");
    const toggle = card.querySelector("[data-cli-toggle]");
    const count = card.querySelector("[data-cli-count]");
    if (!body || !toggle) return;
    const applyFilter = () => {
      const query = (search ? search.value : "").trim().toLowerCase();
      let shown = 0;
      body.querySelectorAll("tbody tr").forEach((row) => {
        const match = !query || row.textContent.toLowerCase().includes(query);
        row.hidden = !match;
        if (match) shown++;
      });
      if (count) {
        const total = count.dataset.cliTotal || "0";
        count.textContent = query ? shown + " / " + total : total;
      }
      if (query && body.hidden && shown) {
        body.hidden = false;
        toggle.textContent = "收起";
        toggle.setAttribute("aria-expanded", "true");
        state.cliCollapsed[card.dataset.cliCard] = false;
      }
    };
    if (search) {
      search.addEventListener("input", () => {
        state.cliSearch[card.dataset.cliCard] = search.value;
        applyFilter();
      });
      applyFilter();
    }
    toggle.addEventListener("click", () => {
      const willHide = !body.hidden;
      body.hidden = willHide;
      state.cliCollapsed[card.dataset.cliCard] = willHide;
      toggle.textContent = willHide ? "展开" : "收起";
      toggle.setAttribute("aria-expanded", String(!willHide));
    });
  });
  $$("[data-cli-detail]", view).forEach((button) => {
    button.addEventListener("click", () => {
      const item = models.find((model) => model.key === button.dataset.cliDetail);
      if (item) openCliModelDetail(item);
    });
  });
  $$("[data-cli-export]", view).forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        const key = button.dataset.cliExport;
        const data = await api("/export/cli/" + encodeURIComponent(key));
        downloadJson(data, "cli-" + key + ".json");
        toast("CLI 命令配置已导出", "ok");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });
  $$("[data-cli-smoke]", view).forEach((button) => button.addEventListener("click", async () => {
    const key = button.dataset.cliSmoke;
    const item = models.find((model) => model.key === key) || {};
    button.disabled = true;
    button.textContent = "测试中…";
    try {
      const result = await api("/cli/models/smoke", { method: "POST", body: { key } });
      if (result.passed) {
        toast("映射校验通过，已加入可用模型", "ok");
        await renderCli(view);
        return;
      }
      showSmokeResult(item, result.result || {});
      await renderCli(view);
    } catch (err) {
      toast(err.message, "error");
      button.disabled = false;
      button.textContent = item.usable ? "重新测试" : "测试链接";
    }
  }));
  $$("[data-cli-delete]", view).forEach((button) => {
    button.addEventListener("click", async () => {
      const key = button.dataset.cliDelete;
      const item = models.find((model) => model.key === key);
      if (button.dataset.cliConfirm && !(await uiConfirm("确定删除 CLI 模型「" + ((item && item.label) || key) + "」？\n会从 CLI 注册表中移除该模型。"))) return;
      try {
        await api("/cli/models/" + encodeURIComponent(key), { method: "DELETE" });
        toast("CLI 模型已删除", "ok");
        await renderCli(cliLibHost || $("#view"));
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });
  const probePlatformCli = async (platformId, silent) => {
    if (state.cliProbeBusy) return null;
    const platform = platforms.find((p) => p.id === platformId) || {};
    const name = platform.name || platformId;
    state.cliProbeBusy = true;
    try {
      const result = await api("/cli/platforms/probe", {
        method: "POST", body: { id: platformId, merge: true },
      });
      const probe = result.probe || {};
      const added = (result.added || []).length;
      if (!probe.ok) {
        toast(probe.error || name + " 模型探测失败", "error");
        return probe;
      }
      toast(silent ? `已自动探测 ${name} CLI 模型，新增 ${added} 个`
        : `${name} 探测完成，新增 ${added} 个模型`, "ok");
      state.cliCollapsed[platformId] = Boolean(silent);
      await renderCli(view);
      return probe;
    } catch (err) {
      toast(err.message, "error");
      return null;
    } finally {
      state.cliProbeBusy = false;
    }
  };
  $$("[data-cli-probe-platform]", view).forEach((button) => button.addEventListener("click", async () => {
    button.disabled = true;
    button.textContent = "探测中…";
    await probePlatformCli(button.dataset.cliProbePlatform, false);
  }));
  // 只允许手动点击「探测」；不再在页面渲染时自动探测/回填模型。
}

const migrateState = { old: "", new: "", plan: null, selected: [], mode: "junction", backup: true };

async function renderMigrate(view) {
  let snapshot = state.snapshot;
  if (!snapshot || !snapshot.base) {
    try {
      snapshot = await api("/bases");
      state.snapshot = snapshot;
    } catch (err) {
      snapshot = null;
    }
  }
  const defaultNew = (((snapshot || {}).base || {}).comfyui || {}).dir || "";
  if (!migrateState.new) migrateState.new = defaultNew;
  let manifests = [];
  try {
    manifests = (await api("/migrate/manifests")).manifests || [];
  } catch (err) {
    manifests = [];
  }
  const manifestHtml = manifests.length ? manifests.slice().reverse().map((batch) => `
    <div class="warning-item"><span class="dot ok"></span><div>
      <div><strong>${esc(batch.id)}</strong> <span class="small muted">${esc(batch.created_at || "")} · ${esc(batch.mode || "")}</span></div>
      <div class="small muted">${(batch.items || []).map((item) => esc(item.category + " → " + item.action)).join("，")}</div>
      <button class="btn sm" data-mig-rollback="${esc(batch.id)}" style="margin-top:6px">回滚这一批</button>
    </div></div>`).join("") : `<div class="small muted">还没有迁移记录。</div>`;

  view.innerHTML = `
    <div class="grid cols-2">
      <div class="card">
        <div class="card-title">扫描与迁移</div>
        <div class="card-sub">只写新 ComfyUI 的 models 目录；旧目录保持只读。默认目录联接，跨盘可用且免管理员。</div>
        <div class="field" style="margin-top:12px"><label>旧 ComfyUI 目录</label>
          <input id="mig-old" type="text" value="${esc(migrateState.old)}" placeholder="例如 D:\\ComfyUI"></div>
        <div class="field"><label>新 ComfyUI 目录</label>
          <input id="mig-new" type="text" value="${esc(migrateState.new)}" placeholder="例如 F:\\ComfyUI"></div>
        <div class="field-row">
          <div class="field"><label>方式</label>
            <select id="mig-mode">
              <option value="junction" ${migrateState.mode === "junction" ? "selected" : ""}>目录联接（推荐）</option>
              <option value="copy" ${migrateState.mode === "copy" ? "selected" : ""}>复制文件</option>
            </select>
          </div>
          <div class="field"><label>冲突处理</label>
            <label class="check-line"><input id="mig-backup" type="checkbox" ${migrateState.backup ? "checked" : ""}> 目标已存在时先改名备份</label>
          </div>
        </div>
        <div class="form-actions" style="justify-content:flex-start">
          <button class="btn primary" id="mig-scan">扫描旧目录</button>
        </div>
      </div>
      <div class="card">
        <div class="card-title">迁移记录</div>
        <div class="warning-list" style="margin-top:10px" id="mig-manifests">${manifestHtml}</div>
      </div>
    </div>
    <div class="section-title">迁移计划 <span class="line"></span></div>
    <div id="mig-plan"><div class="card small muted">先填写旧 ComfyUI 目录并扫描。</div></div>
  `;
  $("#mig-old", view).addEventListener("input", (event) => { migrateState.old = event.target.value; });
  $("#mig-new", view).addEventListener("input", (event) => { migrateState.new = event.target.value; });
  $("#mig-mode", view).addEventListener("change", (event) => { migrateState.mode = event.target.value; });
  $("#mig-backup", view).addEventListener("change", (event) => { migrateState.backup = event.target.checked; });
  $("#mig-scan", view).addEventListener("click", () => scanMigrate(view));
  bindMigrateList(view);
  if (migrateState.plan) renderMigratePlan(view);
}

async function scanMigrate(view) {
  if (!migrateState.old) {
    toast("请先填写旧 ComfyUI 目录", "error");
    return;
  }
  const button = $("#mig-scan", view);
  button.disabled = true;
  button.textContent = "扫描中…";
  try {
    const data = await api("/migrate/scan", {
      method: "POST",
      body: { old_dir: migrateState.old, new_dir: migrateState.new },
    });
    migrateState.plan = data.plan || null;
    migrateState.selected = ((data.plan || {}).entries || []).map((item) => item.category);
    renderMigratePlan(view);
    toast(((data.old || {}).ok && (data.new || {}).ok) ? "扫描完成" : "扫描有问题，请检查目录",
      ((data.old || {}).ok && (data.new || {}).ok) ? "ok" : "error");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = "扫描旧目录";
  }
}

function renderMigratePlan(view) {
  const box = $("#mig-plan", view);
  const plan = migrateState.plan;
  if (!box) return;
  if (!plan || !plan.ok) {
    box.innerHTML = `<div class="card warning-item"><span class="dot err"></span><div>${esc((plan && plan.error) || "没有可迁移的目录")}</div></div>`;
    return;
  }
  const entries = plan.entries || [];
  if (!entries.length) {
    box.innerHTML = `<div class="card small muted">旧目录没有可迁移的模型子目录。</div>`;
    return;
  }
  box.innerHTML = `
    <div class="card" style="padding:0"><div class="table-wrap"><table>
      <thead><tr><th>迁移</th><th>模型目录</th><th>文件</th><th>体积</th><th>目标状态</th><th>示例</th></tr></thead>
      <tbody>${entries.map((item) => `
        <tr>
          <td><input type="checkbox" data-mig-cat="${esc(item.category)}" ${migrateState.selected.includes(item.category) ? "checked" : ""}></td>
          <td class="mono">${esc(item.category)}</td>
          <td>${esc(item.files)}</td><td>${esc(fmtBytes(item.bytes))}</td>
          <td>${item.target_exists ? badge("已存在，将备份", "warn") : badge("空 / 不存在", "ok")}</td>
          <td class="small muted">${esc((item.samples || []).slice(0, 2).join("，"))}</td>
        </tr>`).join("")}</tbody></table></div></div>
    <div class="form-actions" style="justify-content:flex-start">
      <button class="btn primary" id="mig-apply">执行迁移（${migrateState.selected.length} 个目录）</button>
      <span class="small muted">执行后记得重启新 ComfyUI，再回 ComfyUI 工作流库右侧重新校验。</span>
    </div>`;
  $$("[data-mig-cat]", box).forEach((input) => {
    input.addEventListener("change", () => {
      const category = input.dataset.migCat;
      if (input.checked) {
        if (!migrateState.selected.includes(category)) migrateState.selected.push(category);
      } else {
        migrateState.selected = migrateState.selected.filter((item) => item !== category);
      }
      const apply = $("#mig-apply", box);
      if (apply) apply.textContent = `执行迁移（${migrateState.selected.length} 个目录）`;
    });
  });
  $("#mig-apply", box)?.addEventListener("click", async () => {
    if (!migrateState.selected.length) {
      toast("请至少勾选一个目录", "error");
      return;
    }
    if (!(await uiConfirm(`将把 ${migrateState.selected.length} 个模型目录以「${migrateState.mode === "copy" ? "复制" : "目录联接"}」方式写入新 ComfyUI，继续？`))) {
      return;
    }
    const button = $("#mig-apply", box);
    button.disabled = true;
    button.textContent = "迁移中…";
    try {
      const data = await api("/migrate/apply", {
        method: "POST",
        body: {
          old_dir: migrateState.old,
          new_dir: migrateState.new,
          categories: migrateState.selected,
          mode: migrateState.mode,
          backup: migrateState.backup,
        },
      });
      const result = data.result || {};
      if ((result.errors || []).length) {
        toast("部分目录失败：" + result.errors.join("；"), "error");
      } else {
        toast("迁移完成，批次 " + (result.batch_id || ""), "ok");
      }
      await renderMigrate(view);
    } catch (err) {
      toast(err.message, "error");
      button.disabled = false;
      button.textContent = "执行迁移";
    }
  });
}

function bindMigrateList(view) {
  $$("[data-mig-rollback]", view).forEach((button) => {
    button.addEventListener("click", async () => {
      if (!(await uiConfirm("回滚批次 " + button.dataset.migRollback + "？会恢复备份并删除本批创建的联接/文件。"))) return;
      try {
        const data = await api("/migrate/rollback", {
          method: "POST", body: { id: button.dataset.migRollback },
        });
        toast((data.errors || []).length ? "回滚部分失败：" + data.errors.join("；") : "已回滚",
          (data.errors || []).length ? "error" : "ok");
        await renderMigrate(view);
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });
}

/* ---------------- 设置（超分参数） ---------------- */

async function renderSettings(view, embedded) {
  let data = null;
  try {
    data = await api("/settings");
  } catch (err) {
    view.innerHTML = `<div class="card"><div class="card-title">设置不可用</div>
      <div class="small muted" style="margin-top:8px">${esc(err.message)}</div></div>`;
    return;
  }
  const models = data.models || [];
  const currentId = state.settingsModel || data.current || (models[0] && models[0].id) || "rtx";
  const model = models.find((m) => m.id === currentId) || models[0];
  if (!model) {
    view.innerHTML = `<div class="card"><div class="empty">没有可配置的超分模型</div></div>`;
    return;
  }
  state.settingsModel = model.id;
  const params = (data.params && data.params[model.id]) || model.defaults || {};
  const interpKeys = new Set([
    "generation_type", "multiplier", "timestep", "interp_mode",
    "automatic_shot_change_detection", "shot_change", "interp_encoding",
  ]);
  const rtxModel = models.find((m) => m.id === "rtx") || models[0];
  const interpModels = models.filter((m) => (m.fields || []).some((field) => interpKeys.has(field.key)));
  const interpModel = interpModels.find((m) => m.id === state.interpModel) || interpModels[0] || rtxModel;
  const interpParams = (data.params && data.params[interpModel.id]) || interpModel.defaults || {};
  const cloud = data.cloud || {};
  const renderField = (field, values) => {
    const value = values[field.key] === undefined ? field.default : values[field.key];
    const wrap = (inner) => `<div class="field" data-set-field-wrap="${esc(field.key)}">${inner}</div>`;
    if (field.type === "bool") {
      return wrap(`<label>${esc(field.label)}</label>
        <label class="check-line"><input type="checkbox" data-set-field="${esc(field.key)}" ${value ? "checked" : ""}> 开启</label>`);
    }
    if (field.type === "select") {
      return wrap(`<label>${esc(field.label)}</label>
        <select data-set-field="${esc(field.key)}">${(field.options || []).map((opt) =>
          `<option value="${esc(opt)}" ${String(opt) === String(value) ? "selected" : ""}>${esc(opt)}</option>`).join("")}</select>`);
    }
    if (field.type === "number") {
      return wrap(`<label>${esc(field.label)}</label>
        <input type="number" data-set-field="${esc(field.key)}" value="${esc(value)}"
          min="${esc(field.min)}" max="${esc(field.max)}" step="${esc(field.step || 1)}">`);
    }
    return wrap(`<label>${esc(field.label)}</label>
      <input type="text" data-set-field="${esc(field.key)}" value="${esc(value)}">`);
  };
  const upscaleFields = (model.fields || []).filter((field) =>
    !["sr", "interp"].includes(field.key)
    && !(model.id === "rtx" && interpKeys.has(field.key)));
  const interpFields = (interpModel.fields || []).filter((field) =>
    interpKeys.has(field.key));
  const upscaleFieldsHtml = upscaleFields.map((field) => renderField(field, params)).join("");
  const interpFieldsHtml = interpFields.map((field) => renderField(field, interpParams)).join("");
  const cloudIds = cloud.workflow_ids || {};
  const cloudFields = Object.entries({
    rtx_sr: "RTX 超分",
    rtx_interp: "RTX 补帧",
    rtx_sr_interp: "RTX 超分+补帧",
    seedvr2: "SeedVR2",
    relayvsr: "RelayVSR",
  }).map(([key, label]) => `<div class="field"><label>${label}</label>
      <input data-cloud-id="${key}" type="text" value="${esc(cloudIds[key] || "")}" placeholder="RunningHub 工作流 ID"></div>`).join("");
  const modelOptions = models.map((item) =>
    `<option value="${esc(item.id)}" ${item.id === model.id ? "selected" : ""}>${esc(item.id === "rtx" ? "RTX" : (item.label || item.id))}</option>`).join("");
  const interpModelOptions = (interpModels.length ? interpModels : [rtxModel]).map((item) =>
    `<option value="${esc(item.id)}" ${item.id === interpModel.id ? "selected" : ""}>${esc(item.id === "rtx" ? "RTX" : (item.label || item.id))}</option>`).join("");

  view.innerHTML = `
    ${sectionHead("超分 / 插帧概览", "每个端口通过自身「超分 / 插帧」开关启用，并在端口列表里选择执行位置：RTX(云端) 走 RunningHub，RTX(本地) 走本机 ComfyUI。")}
    <div class="grid cols-3 settings-grid">
      <div class="card" id="set-upscale-card">
        <div class="card-head">
          <div>
            <div class="card-title">超分参数</div>
            <div class="card-sub">由端口「超分」开关启用；缩放方式决定显示倍数或目标尺寸。</div>
          </div>
        </div>
        <div class="grid settings-fields">
          <div class="field">
            <label>超分模型</label>
            <select id="set-model">${modelOptions}</select>
          </div>
          ${upscaleFieldsHtml}
        </div>
        <div class="settings-actions">
          <button class="btn primary" id="set-save">保存超分参数</button>
        </div>
      </div>
      <div class="card" id="set-interp-card">
        <div class="card-head">
          <div>
            <div class="card-title">插帧参数</div>
            <div class="card-sub">由端口「插帧」开关启用；帧率倍率与补帧质量。</div>
          </div>
        </div>
        <div class="grid settings-fields">
          <div class="field">
            <label>插帧模型</label>
            <select id="set-interp-model">${interpModelOptions}</select>
          </div>
          ${interpFieldsHtml}
        </div>
        <div class="settings-actions">
          <button class="btn primary" id="set-save-interp">保存插帧参数</button>
        </div>
      </div>
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">云端工作流 ID</div>
            <div class="card-sub">RunningHub 对应的超分 / 补帧工作流；留空使用默认值。</div>
          </div>
        </div>
        <div class="grid settings-fields">${cloudFields}</div>
        <div class="settings-actions">
          <button class="btn" id="set-save-cloud">保存云端 ID</button>
        </div>
      </div>
    </div>
  `;
  const upCard = $("#set-upscale-card", view);
  const interpCard = $("#set-interp-card", view);
  const resizeSelect = $('[data-set-field="resize_type"]', upCard);
  const syncResizeFields = () => {
    if (!resizeSelect) return;
    const bySize = resizeSelect.value === "scale to size";
    [["scale", !bySize], ["width", bySize], ["height", bySize]].forEach(([key, visible]) => {
      const wrap = $(`[data-set-field-wrap="${key}"]`, upCard);
      if (wrap) wrap.style.display = visible ? "" : "none";
    });
  };
  if (resizeSelect) {
    resizeSelect.addEventListener("change", syncResizeFields);
    syncResizeFields();
  }
  const modelSelect = $("#set-model");
  if (modelSelect) {
    modelSelect.addEventListener("change", () => {
      state.settingsModel = modelSelect.value;
      renderSettings(view, embedded);
    });
  }
  const interpModelSelect = $("#set-interp-model");
  if (interpModelSelect) {
    interpModelSelect.addEventListener("change", () => {
      state.interpModel = interpModelSelect.value;
      renderSettings(view, embedded);
    });
  }
  const collectParams = (card, base) => {
    const payload = { ...base };
    $$("[data-set-field]", card).forEach((el) => {
      const key = el.dataset.setField;
      if (el.type === "checkbox") payload[key] = el.checked;
      else if (el.type === "number") payload[key] = Number(el.value);
      else payload[key] = el.value;
    });
    return payload;
  };
  $("#set-save").addEventListener("click", async () => {
    try {
      await api("/settings/upscale", {
        method: "POST",
        body: { model: model.id, params: collectParams(upCard, params) },
      });
      toast("超分参数已保存", "ok");
      await renderSettings(view, embedded);
    } catch (err) {
      toast(err.message, "error");
    }
  });
  $("#set-save-interp").addEventListener("click", async () => {
    try {
      await api("/settings/upscale", {
        method: "POST",
        body: { model: interpModel.id, params: collectParams(interpCard, interpParams), select_current: false },
      });
      toast("插帧参数已保存", "ok");
      await renderSettings(view, embedded);
    } catch (err) {
      toast(err.message, "error");
    }
  });
  $("#set-save-cloud").addEventListener("click", async () => {
    const ids = {};
    $$("[data-cloud-id]", view).forEach((el) => { ids[el.dataset.cloudId] = el.value; });
    try {
      await api("/settings/upscale", {
        method: "POST",
        body: { model: model.id, params, cloud_workflow_ids: ids },
      });
      toast("云端工作流 ID 已保存", "ok");
      await renderSettings(view, embedded);
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

/* ---------------- 备份迁移 ---------------- */

const backupState = {
  exportBundle: null,
  importBundle: null,
  sets: null,
  chains: [],
  importChain: null,
  exportSections: { workflows: true, cli: true, ports: true, templates: true,
    standards: true, updream_models: true },
};

function backupCounts(bundle) {
  const cli = (bundle && bundle.cli) || {};
  const registry = bundle && bundle.registry;
  const registryCount = Array.isArray(registry) ? registry.length
    : (registry && typeof registry === "object" ? Object.keys(registry).length : 0);
  const templates = (bundle && bundle.templates) || {};
  return {
    workflows: Array.isArray(bundle && bundle.workflows) ? bundle.workflows : [],
    registryCount,
    platforms: Array.isArray(cli.platforms) ? cli.platforms : [],
    models: Array.isArray(cli.models) ? cli.models : [],
    ports: Array.isArray(bundle && bundle.ports) ? bundle.ports : [],
    promptTemplates: Array.isArray(templates.prompt) ? templates.prompt : [],
  };
}

function backupStatsHtml(bundle) {
  const counts = bundle ? backupCounts(bundle) : null;
  const size = (key) => (counts ? counts[key].length : "-");
  return overviewTiles([
    {
      name: "工作流",
      value: size("workflows"),
      desc: "包含工作流配置、参数映射与工作流文件内容。",
      meta: counts ? `注册表 ${counts.registryCount} 项` : "等待预览",
    },
    {
      name: "端口",
      value: size("ports"),
      desc: "端口与默认工作流的绑定关系会随备份迁移。",
      meta: counts ? "导入时按 ID 覆盖或跳过" : "等待预览",
    },
    {
      name: "提示词模板",
      value: size("promptTemplates"),
      desc: "提示词优化模板及模板内容，可跨工作区复用。",
      meta: counts ? "包含模板正文" : "等待预览",
    },
    {
      name: "CLI 模型",
      value: size("models"),
      desc: "CLI 模型登记、可用标记与槽位映射。",
      meta: counts ? `平台 ${counts.platforms.length} 个` : "等待预览",
    },
  ]);
}

function backupPreviewHtml(bundle, ctx) {
  const options = ctx || {};
  if (!bundle || typeof bundle !== "object") {
    return `<div class="hint">没有可预览的内容</div>`;
  }
  if (bundle.kind && bundle.kind !== "generation-base-bundle") {
    return `<div class="hint" style="color:var(--red)">不是生成资源备份文件（kind=${esc(bundle.kind)}）</div>`;
  }
  const { workflows, registryCount, platforms, models, ports, promptTemplates } = backupCounts(bundle);
  const sections = options.sections ? new Set(options.sections) : null;
  const show = (key) => !sections || sections.has(key);
  const existingWf = options.workflows || new Set();
  const overwrite = options.overwrite !== false;
  const wfRowHtml = (item) => {
    const wf = item.workflow || {};
    const id = String(wf.id || "");
    const exists = existingWf.has(id);
    const fileCount = (item.files || []).length
      || (item.file && item.file.content ? 1 : 0);
    const fileNames = (item.files || []).map((file) => file.name).filter(Boolean).join("、");
    const action = options.import
      ? (exists ? (overwrite ? badge("覆盖", "warn") : badge("跳过", "info")) : badge("新增", "ok"))
      : (fileCount ? badge(`${fileCount} 个文件`, "ok") : badge("仅配置", "info"));
    const mappingCount = Object.keys(wf.mapping || {}).length;
    const variantMappings = Object.entries(wf.variants || {})
      .filter(([, variant]) => variant && variant.mapping)
      .map(([name, variant]) => `${name} ${Object.keys(variant.mapping).length} 项`);
    const backend = String(wf.backend || "");
    let mappingText = "-";
    let mappingTitle = "";
    if (mappingCount) {
      mappingText = `${mappingCount} 项`;
    } else if (variantMappings.length) {
      mappingText = `${variantMappings.length} 个变体`;
      mappingTitle = variantMappings.join(" / ");
    } else if (backend === "runninghub") {
      mappingText = "云端 API";
      mappingTitle = `参数由 RunningHub 云端接口接收，工作流 ID：${wf.workflow_id || "-"}`;
    } else if (backend === "updream_cli") {
      mappingText = "CLI 参数";
      mappingTitle = "参数由本地 CLI 命令接收";
    }
    const typeText = { video: "视频", image: "图片", other: "其他" }[String(wf.type || "")] || (wf.type || "-");
    return `<tr>
      <td>${esc(wf.name || id || "(未命名)")}</td>
      <td class="mono small">${esc(id)}</td>
      <td class="small">${esc(typeText)}</td>
      <td class="small" title="${esc(mappingTitle || variantMappings.join(" / "))}">${mappingText}</td>
      <td class="small" title="${esc(fileNames)}">${action}</td>
    </tr>`;
  };
  const wfTable = (list, emptyText) => `<div class="table-wrap"><table>
      <thead><tr><th>工作流</th><th>ID</th><th>类型</th><th>映射</th><th>${options.import ? "处理" : "文件"}</th></tr></thead>
      <tbody>${list.map(wfRowHtml).join("") || `<tr><td colspan="5" class="hint">${emptyText}</td></tr>`}</tbody>
    </table></div>`;
  const existingPorts = options.ports || new Set();
  const existingTemplates = options.templates || new Set();
  const portDefault = (port) => {
    const wf = port.default_workflow || {};
    return wf.cloud || wf.local || wf.cli
      || ((port.cli_model && port.cli_model.model) || "") || "-";
  };
  const portTable = `<div class="table-wrap"><table>
      <thead><tr><th>名称</th><th>端口</th><th>类型</th><th>默认工作流</th><th>${options.import ? "处理" : "状态"}</th></tr></thead>
      <tbody>${ports.map((port) => {
        const id = String(port.id || "");
        const action = options.import
          ? (existingPorts.has(id)
            ? (overwrite ? badge("覆盖", "warn") : badge("跳过", "info"))
            : badge("新增", "ok"))
          : (port.enabled === false ? badge("停用", "off") : badge("启用", "ok"));
        return `<tr>
          <td>${esc(port.label || id || "(未命名)")}</td>
          <td class="mono small">${esc(id)}</td>
          <td class="small">${esc(port.type === "image" ? "图片" : "视频")}</td>
          <td class="mono small" title="${esc(portDefault(port))}">${esc(portDefault(port))}</td>
          <td class="small">${action}</td>
        </tr>`;
      }).join("") || `<tr><td colspan="5" class="hint">没有端口配置</td></tr>`}</tbody>
    </table></div>`;
  const tplTable = `<div class="table-wrap"><table>
      <thead><tr><th>模板</th><th>ID</th><th>媒体</th><th>内容</th><th>${options.import ? "处理" : "状态"}</th></tr></thead>
      <tbody>${promptTemplates.map((tpl) => {
        const id = String(tpl.id || "");
        const action = options.import
          ? (existingTemplates.has("prompt:" + id)
            ? (overwrite ? badge("覆盖", "warn") : badge("跳过", "info"))
            : badge("新增", "ok"))
          : (tpl.content ? badge("含内容", "ok") : badge("仅配置", "info"));
        return `<tr>
          <td>${esc(tpl.name || id || "(未命名)")}</td>
          <td class="mono small">${esc(id)}</td>
          <td class="small">${esc(tpl.media === "image" ? "图片" : "视频")}</td>
          <td class="small">${tpl.content ? esc(tpl.content.length + " 字符") : "-"}</td>
          <td class="small">${action}</td>
        </tr>`;
      }).join("") || `<tr><td colspan="5" class="hint">没有提示词模板</td></tr>`}</tbody>
    </table></div>`;
  const comfyWorkflows = workflows.filter((item) => (item.workflow || {}).backend === "comfyui");
  const rhWorkflows = workflows.filter((item) => (item.workflow || {}).backend === "runninghub");
  const cliWorkflows = workflows.filter((item) =>
    !["comfyui", "runninghub"].includes((item.workflow || {}).backend));
  const platformNames = {};
  platforms.forEach((item) => { platformNames[item.id] = item.name || item.id; });
  const portCliKeys = new Set(ports
    .map((port) => ((port.cli_model || {}).model || ""))
    .filter(Boolean));
  const cliUsableModels = models.filter((item) =>
    item && item.key && (item.usable === true || portCliKeys.has(item.key)));
  const existingCliModels = options.cliModels || new Set();
  const cliModelRowHtml = (item) => {
    const exists = existingCliModels.has(String(item.key));
    const action = options.import
      ? (exists ? (overwrite ? badge("覆盖", "warn") : badge("跳过", "info")) : badge("新增", "ok"))
      : badge(item.usable === true ? "可用" : "端口引用", "ok");
    const platform = platformNames[item.platform || "updream"] || "UPdream";
    const typeText = { video: "视频", image: "图片", other: "其他" }[String(item.type || "")] || (item.type || "-");
    const meta = [
      item.cli_model ? `CLI ${item.cli_model}` : "",
      (item.resolutions || []).join(" / "),
      (item.durations || []).length ? `${item.durations.length} 档时长` : "",
    ].filter(Boolean).join(" · ");
    return `<tr>
      <td>${esc(platform)} CLI · ${esc(item.label || item.key)}${item.draft ? badge("草稿", "warn") : ""}</td>
      <td class="mono small">${esc(item.key)}</td>
      <td class="small">${esc(typeText)}</td>
      <td class="small" title="${esc(meta)}">CLI 模型</td>
      <td class="small">${action}</td>
    </tr>`;
  };
  const cliTable = `<div class="table-wrap"><table>
      <thead><tr><th>工作流 / 模型</th><th>ID</th><th>类型</th><th>映射</th><th>${options.import ? "处理" : "状态"}</th></tr></thead>
      <tbody>${[...cliWorkflows.map(wfRowHtml), ...cliUsableModels.map(cliModelRowHtml)].join("")
        || `<tr><td colspan="5" class="hint">没有 CLI 工作流或可用模型</td></tr>`}</tbody>
    </table></div>`;
  return `
    <div class="hint">导出时间：${esc(bundle.exported_at || "-")} · 版本 ${esc(bundle.version || 1)}</div>
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin:8px 0">
      ${show("workflows") ? `
        ${badge(`ComfyUI ${comfyWorkflows.length}`, "info")}
        ${badge(`RunningHub ${rhWorkflows.length}`, "info")}
        ${badge(`CLI ${cliWorkflows.length} 工作流 · ${cliUsableModels.length} 可用模型`, "info")}
        ${badge(`注册表 ${registryCount}`, "info")}` : ""}
      ${show("cli") ? badge(`CLI 平台 ${platforms.length}`, "info") : ""}
      ${show("ports") ? badge(`端口 ${ports.length}`, "info") : ""}
      ${show("templates") ? badge(`提示词模板 ${promptTemplates.length}`, "info") : ""}
    </div>

    ${show("workflows") ? `
      <div class="mini-label">ComfyUI 工作流</div>
      ${wfTable(comfyWorkflows, "没有 ComfyUI 工作流")}

      <div class="mini-label" style="margin-top:14px">RunningHub 工作流</div>
      ${wfTable(rhWorkflows, "没有 RunningHub 工作流")}

      <div class="mini-label" style="margin-top:14px">CLI 工作流与可用模型</div>
      ${cliTable}
    ` : ""}

    ${show("cli") ? `
      <div class="mini-label" style="margin-top:14px">CLI 平台与模型</div>
      <div class="small muted" style="margin:4px 0 6px">平台：${platforms.map((item) => esc(item.name || item.id)).join(" / ") || "无"} · 模型 ${models.length} 个</div>
    ` : ""}

    ${show("ports") ? `
      <div class="mini-label" style="margin-top:14px">端口</div>
      ${portTable}
    ` : ""}

    ${show("templates") ? `
      <div class="mini-label" style="margin-top:14px">提示词模板</div>
      ${tplTable}
    ` : ""}
  `;
}

async function currentBackupSets() {
  const wfData = await api("/workflows");
  const sets = {
    workflows: new Set((wfData.workflows || []).map((item) => String(item.id))),
    ports: new Set(),
    templates: new Set(),
    cliModels: new Set(),
  };
  try {
    const cliData = await api("/cli/models");
    sets.cliModels = new Set((((cliData || {}).registry || {}).models || [])
      .filter((item) => item && item.key)
      .map((item) => String(item.key)));
  } catch (err) {
    sets.cliModels = new Set();
  }
  try {
    const portData = await api("/ports");
    sets.ports = new Set((portData.ports || []).map((item) => String(item.id)));
    const templates = (portData.options && portData.options.templates) || {};
    ["prompt", "upscale", "interp", "long_video"].forEach((kind) => {
      const list = Array.isArray(templates[kind])
        ? templates[kind] : (templates[kind] ? [templates[kind]] : []);
      list.forEach((item) => {
        if (item && item.id) sets.templates.add(kind + ":" + item.id);
      });
    });
  } catch (err) {
    sets.ports = new Set();
    sets.templates = new Set();
  }
  return sets;
}

async function renderBackup(view) {
  view.innerHTML = `
    ${sectionHead("备份概览", "备份用于在工作区之间迁移生成资源。先勾选分类并预览，再下载；导入时会校验文件并预览新增 / 覆盖项，确认后才写入。")}
    <div id="bk-stats">${backupStatsHtml(null)}</div>
    <div class="grid cols-2" style="margin-top:14px">
      <div class="card">
        <div class="card-head">
          <div><div class="card-title">导出生成资源</div><div class="card-sub">勾选要导出的分类；先预览，再下载</div></div>
          <button class="btn sm ghost" id="bk-refresh" type="button">刷新预览</button>
        </div>
        <div class="check-row" style="display:flex;flex-wrap:wrap;gap:14px;padding:0 18px 12px">
          ${[["workflows", "工作流（含注册表）"], ["cli", "CLI 平台与模型"], ["ports", "端口绑定"], ["templates", "提示词模板"], ["standards", "标准中间层"], ["updream_models", "UPdream 模型模板"]]
            .map(([key, label]) => `<label class="check-line"><input type="checkbox" data-bk-section="${key}" ${backupState.exportSections[key] ? "checked" : ""}> ${label}</label>`).join("")}
        </div>
        <div id="bk-export-preview"><div class="loading">读取中…</div></div>
        <div class="form-actions"><button class="btn primary" id="bk-download" type="button">下载导出文件</button></div>
      </div>
      <div class="card">
        <div class="card-head">
          <div><div class="card-title">导入生成资源</div><div class="card-sub">选择备份 JSON，预览内容后再执行</div></div>
          <span id="bk-import-badge"></span>
        </div>
        <div class="dropzone" id="bk-drop">
          <div><strong>点击选择或拖入备份文件</strong></div>
          <div class="small muted" id="bk-file-name">支持导出时生成的 generation-base-bundle JSON</div>
        </div>
        <input type="file" id="bk-file" accept=".json,application/json" hidden>
        <div id="bk-import-preview" class="hint" style="margin-top:10px">尚未选择文件</div>
        <label class="check-line" style="margin-top:10px"><input id="bk-overwrite" type="checkbox" checked> 同 ID 覆盖现有配置（不勾选则跳过已存在的项）</label>
        <div class="form-actions"><button class="btn primary" id="bk-import" type="button" disabled>确认导入</button></div>
      </div>
    </div>
    <div class="card" style="margin-top:14px">
      <div class="card-head">
        <div><div class="card-title">参数链路（按工作流分享）</div>
        <div class="card-sub">每条链路包含端口、工作流、映射、参数处理与回传；文件名按工作流对齐，可单独导出/导入</div></div>
        <button class="btn sm ghost" id="bk-chain-refresh" type="button">刷新</button>
      </div>
      <div id="bk-chain-list" style="max-height:280px;overflow:auto;border-top:1px solid var(--line)">
        <div class="loading">读取中…</div>
      </div>
      <div style="padding:16px 18px;border-top:1px solid var(--line)">
        <div class="card-title" style="font-size:14px">导入单条参数链路</div>
        <div class="dropzone" id="bk-chain-drop" style="margin-top:10px">
          <div><strong>点击选择或拖入 .updream-chain.json</strong></div>
          <div class="small muted" id="bk-chain-file-name">导入后会直接写入工作流文件、映射、流水线并绑定端口</div>
        </div>
        <input type="file" id="bk-chain-file" accept=".json,application/json" hidden>
        <div id="bk-chain-preview" class="hint" style="margin-top:10px">尚未选择链路文件</div>
        <div style="display:flex;gap:16px;flex-wrap:wrap;margin-top:8px">
          <label class="check-line"><input id="bk-chain-overwrite" type="checkbox" checked> 覆盖同 ID 工作流 / 流水线</label>
          <label class="check-line"><input id="bk-chain-auto" type="checkbox" checked> 端口冲突时自动分配新端口</label>
        </div>
        <div class="form-actions"><button class="btn primary" id="bk-chain-import" type="button" disabled>确认导入链路</button></div>
      </div>
    </div>
  `;

  const exportSections = () => Object.keys(backupState.exportSections)
    .filter((key) => backupState.exportSections[key]);

  async function refreshExport() {
    const sections = exportSections();
    const download = $("#bk-download");
    if (!sections.length) {
      backupState.exportBundle = null;
      if (download) download.disabled = true;
      $("#bk-stats").innerHTML = backupStatsHtml(null);
      $("#bk-export-preview").innerHTML = `<div class="hint">请至少勾选一个导出分类</div>`;
      return null;
    }
    if (download) download.disabled = false;
    try {
      const bundle = await api("/export/bundle?include=" + encodeURIComponent(sections.join(",")));
      backupState.exportBundle = bundle;
      $("#bk-stats").innerHTML = backupStatsHtml(bundle);
      $("#bk-export-preview").innerHTML = backupPreviewHtml(bundle, { sections });
      if (backupState.importBundle) {
        try { backupState.sets = await currentBackupSets(); } catch (err) { /* 忽略 */ }
        $("#bk-import-preview").innerHTML = backupPreviewHtml(backupState.importBundle, {
          import: true,
          overwrite: $("#bk-overwrite").checked,
          ...(backupState.sets || {}),
        });
      }
      return bundle;
    } catch (err) {
      backupState.exportBundle = null;
      $("#bk-export-preview").innerHTML = `<div class="hint" style="color:var(--red)">${esc(err.message)}</div>`;
      return null;
    }
  }

  async function loadImportFile(file) {
    if (!file) return;
    $("#bk-file-name").textContent = file.name;
    $("#bk-import").disabled = true;
    backupState.importBundle = null;
    $("#bk-import-badge").innerHTML = badge("解析中", "info");
    try {
      const bundle = JSON.parse(await file.text());
      if (!bundle || typeof bundle !== "object" || Array.isArray(bundle)) {
        throw new Error("文件不是有效的 JSON 对象");
      }
      if (bundle.kind && bundle.kind !== "generation-base-bundle") {
        throw new Error("不是生成资源备份（kind=" + bundle.kind + "）");
      }
      backupState.importBundle = bundle;
      backupState.sets = await currentBackupSets();
      $("#bk-import-preview").innerHTML = backupPreviewHtml(bundle, {
        import: true,
        overwrite: $("#bk-overwrite").checked,
        ...backupState.sets,
      });
      $("#bk-import-badge").innerHTML = badge("预览就绪", "ok");
      $("#bk-import").disabled = false;
    } catch (err) {
      $("#bk-import-preview").innerHTML = `<span style="color:var(--red)">${esc(err.message)}</span>`;
      $("#bk-import-badge").innerHTML = badge("文件无效", "err");
    }
  }

  $("#bk-refresh").addEventListener("click", () => refreshExport());
  $$("[data-bk-section]").forEach((node) => node.addEventListener("change", () => {
    backupState.exportSections[node.dataset.bkSection] = node.checked;
    refreshExport();
  }));
  $("#bk-download").addEventListener("click", async () => {
    try {
      const bundle = await refreshExport();
      if (!bundle) return;
      const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, "");
      downloadJson(bundle, "updream-generation-base-" + stamp + ".json");
      toast("已下载导出文件", "ok");
    } catch (err) {
      toast(err.message, "error");
    }
  });
  const drop = $("#bk-drop");
  drop.addEventListener("click", () => $("#bk-file").click());
  drop.addEventListener("dragover", (event) => {
    event.preventDefault();
    drop.classList.add("over");
  });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", async (event) => {
    event.preventDefault();
    drop.classList.remove("over");
    const file = event.dataTransfer.files && event.dataTransfer.files[0];
    if (file) await loadImportFile(file);
  });
  $("#bk-file").addEventListener("change", async (event) => {
    const file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (file) await loadImportFile(file);
  });
  $("#bk-overwrite").addEventListener("change", () => {
    if (backupState.importBundle) {
      $("#bk-import-preview").innerHTML = backupPreviewHtml(backupState.importBundle, {
        import: true,
        overwrite: $("#bk-overwrite").checked,
        ...(backupState.sets || {}),
      });
    }
  });
  $("#bk-import").addEventListener("click", async () => {
    const bundle = backupState.importBundle;
    if (!bundle) return;
    const overwrite = $("#bk-overwrite").checked;
    const { workflows, models, ports, promptTemplates } = backupCounts(bundle);
    if (!(await uiConfirm(`确认导入？工作流 ${workflows.length} 个、端口 ${ports.length} 个、`
      + `提示词模板 ${promptTemplates.length} 个、CLI 模型 ${models.length} 个。`
      + (overwrite ? "同 ID 将覆盖。" : "同 ID 将跳过。"), { tone: "primary" }))) return;
    $("#bk-import").disabled = true;
    try {
      const result = await api("/import/bundle", {
        method: "POST",
        body: { bundle, overwrite },
      });
      const counts = result.imported || {};
      const skipped = (counts.skipped || 0) + (counts.skipped_registry || 0)
        + (counts.skipped_ports || 0) + (counts.skipped_templates || 0)
        + (counts.skipped_standards || 0) + (counts.skipped_updream_models || 0);
      toast(`导入完成：工作流 ${counts.workflows || 0} · 端口 ${counts.ports || 0} · 模板 ${counts.templates || 0} · 注册表 ${counts.registry || 0} · CLI 模型 ${counts.cli_models || 0} · 标准/模型 ${(counts.standards || 0) + (counts.updream_models || 0)} · 跳过 ${skipped}`, "ok");
      backupState.importBundle = null;
      $("#bk-import-badge").innerHTML = badge("已导入", "ok");
      $("#bk-import-preview").innerHTML = `<div class="hint">已执行导入。可重新选择文件再次预览。</div>`;
      $("#bk-file-name").textContent = "可继续选择新的备份文件";
      await refreshExport();
    } catch (err) {
      $("#bk-import").disabled = false;
      toast(err.message, "error");
    }
  });

  async function refreshChains() {
    try {
      const data = await api("/chains");
      backupState.chains = data.chains || [];
      const host = $("#bk-chain-list");
      if (!host) return;
      host.innerHTML = backupState.chains.length
        ? backupState.chains.map((chain) => `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 18px;border-bottom:1px solid var(--line)">
            <div style="min-width:0">
              <div style="font-weight:600">${esc(chain.workflow_name || chain.workflow_id)}</div>
              <div class="small muted">端口 ${esc(chain.port_id)} · ${esc(chain.pipeline_id || "默认链路")} · ${esc(chain.file_name)}</div>
            </div>
            <button class="btn sm ghost" type="button" data-chain-export="${esc(chain.port_id)}">导出链路</button>
          </div>`).join("")
        : `<div class="hint" style="padding:14px 18px">暂无可用链路</div>`;
      $$("[data-chain-export]", host).forEach((btn) => btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          const chain = await api("/chains/" + encodeURIComponent(btn.dataset.chainExport));
          downloadJson(chain, chain.file_name || ((chain.workflow_id || "workflow") + ".updream-chain.json"));
          toast("已导出参数链路", "ok");
        } catch (err) {
          toast(err.message, "error");
        }
        btn.disabled = false;
      }));
    } catch (err) {
      const host = $("#bk-chain-list");
      if (host) host.innerHTML = `<div class="hint" style="color:var(--red);padding:14px 18px">${esc(err.message)}</div>`;
    }
  }

  async function previewChain() {
    const chain = backupState.importChain;
    if (!chain) return;
    const info = await api("/chains/preview", {
      method: "POST",
      body: {
        chain,
        overwrite: $("#bk-chain-overwrite").checked,
        port_mode: $("#bk-chain-auto").checked ? "auto" : "overwrite",
      },
    });
    backupState.chainPreview = info;
    const portState = !info.port_exists ? "新增"
      : (info.port_conflict ? `冲突 → ${info.assigned_port || "跳过"}` : "复用");
    $("#bk-chain-preview").innerHTML = `<div style="line-height:1.9">`
      + `工作流：${esc(info.workflow_name)}（${info.workflow_exists ? "已存在" : "新增"}）<br>`
      + `端口：${esc(info.port_id)}（${portState}）<br>`
      + `流水线：${esc(info.pipeline_id)}（${info.pipeline_exists ? "已存在" : "新增"}）`
      + `</div>`;
    $("#bk-chain-import").disabled = false;
  }

  async function loadChainFile(file) {
    if (!file) return;
    $("#bk-chain-file-name").textContent = file.name;
    $("#bk-chain-import").disabled = true;
    backupState.importChain = null;
    try {
      const chain = JSON.parse(await file.text());
      if (!chain || chain.kind !== "updream-parameter-chain" || !chain.chain) {
        throw new Error("不是参数链路文件（需要 .updream-chain.json）");
      }
      backupState.importChain = chain;
      await previewChain();
    } catch (err) {
      $("#bk-chain-preview").innerHTML = `<span style="color:var(--red)">${esc(err.message)}</span>`;
    }
  }

  $("#bk-chain-refresh").addEventListener("click", () => refreshChains());
  $("#bk-chain-overwrite").addEventListener("change", () => previewChain().catch((err) => toast(err.message, "error")));
  $("#bk-chain-auto").addEventListener("change", () => previewChain().catch((err) => toast(err.message, "error")));
  const chainDrop = $("#bk-chain-drop");
  chainDrop.addEventListener("click", () => $("#bk-chain-file").click());
  chainDrop.addEventListener("dragover", (event) => {
    event.preventDefault();
    chainDrop.classList.add("over");
  });
  chainDrop.addEventListener("dragleave", () => chainDrop.classList.remove("over"));
  chainDrop.addEventListener("drop", async (event) => {
    event.preventDefault();
    chainDrop.classList.remove("over");
    const file = event.dataTransfer.files && event.dataTransfer.files[0];
    if (file) await loadChainFile(file);
  });
  $("#bk-chain-file").addEventListener("change", async (event) => {
    const file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (file) await loadChainFile(file);
  });
  $("#bk-chain-import").addEventListener("click", async () => {
    if (!backupState.importChain) return;
    $("#bk-chain-import").disabled = true;
    try {
      const result = await api("/chains/import", {
        method: "POST",
        body: {
          chain: backupState.importChain,
          overwrite: $("#bk-chain-overwrite").checked,
          port_mode: $("#bk-chain-auto").checked ? "auto" : "overwrite",
        },
      });
      toast(`链路导入完成：端口 ${result.port_id} · 流水线 ${result.pipeline_id}`
        + ((result.warnings || []).length ? `（${result.warnings.join("；")}）` : ""), "ok");
      backupState.importChain = null;
      $("#bk-chain-preview").innerHTML = `<div class="hint">已导入。可继续选择新的链路文件。</div>`;
      $("#bk-chain-file-name").textContent = "可继续选择新的链路文件";
      await refreshChains();
      await refreshExport();
    } catch (err) {
      $("#bk-chain-import").disabled = false;
      toast(err.message, "error");
    }
  });

  await refreshExport();
  await refreshChains();
}

function h3FieldValue(field, settings) {
  const value = settings[field.key];
  return value === undefined || value === null || value === "" ? (field.default ?? "") : value;
}

function h3FieldHtml(field, settings) {
  const value = h3FieldValue(field, settings);
  const type = field.type || "text";
  const key = esc(field.key);
  const common = `data-wf-field="${key}" data-wf-type="${esc(type)}"`;
  let input = "";
  if (type === "select") {
    const options = (field.options || []).map((opt) =>
      `<option value="${esc(opt)}"${String(opt) === String(value) ? " selected" : ""}>${esc(opt)}</option>`).join("");
    input = `<select ${common}>${options}</select>`;
  } else if (type === "number") {
    const numExtra = field.key === "frames" ? ' min="5" step="17"' : (field.step ? ` step="${esc(field.step)}"` : ' step="any"');
    input = `<input type="number"${numExtra} ${common} value="${esc(value)}">`;
  } else if (type === "boolean") {
    input = `<label class="switch-line"><input type="checkbox" ${common}${value ? " checked" : ""}> 开启</label>`;
  } else if (type === "textarea") {
    input = `<textarea rows="3" ${common}>${esc(value)}</textarea>`;
  } else {
    input = `<input type="text" ${common} value="${esc(value)}" spellcheck="false">`;
  }
  return `<div class="field"><label>${esc(field.label || field.key)}</label>${input}${
    field.help ? `<div class="hint">${esc(field.help)}</div>` : ""}</div>`;
}

function h3SceneHtml(scene, index) {
  return `<div class="lf-scene" data-scene>
    <div class="lf-scene-head">
      <input class="lf-scene-name" value="${esc(scene.name || `Scene ${index + 1}`)}" placeholder="场景名称">
      <button class="btn sm ghost" data-remove-scene>移除</button>
    </div>
    <textarea class="lf-scene-prompt" rows="3" placeholder="本场景提示词；可写 VIDEO / SOUND / MUSIC 行">${esc(scene.prompt || "")}</textarea>
  </div>`;
}

async function renderH3Studio(view, options) {
  const [detail, portData] = await Promise.all([
    api(`/workflows/${options.workflowId}`),
    api("/ports"),
  ]);
  const workflow = detail.workflow || {};
  const schema = workflow.ui_schema || { groups: [] };
  const port = (portData.ports || []).find((item) => String(item.id) === String(options.portId)) || {};
  const settings = port.workflow_settings || {};
  const scenes = Array.isArray(settings.scenes) && settings.scenes.length
    ? settings.scenes : [{ name: "Scene 1", prompt: "" }];
  const isLongForge = options.kind === "longforge";

  view.innerHTML = `
    <div class="studio-banner">
      <div><b>${esc(options.portId)}</b> · ${esc(port.label || "端口未配置")}</div>
      <span class="badge ${port.enabled === false ? "warn" : "ok"}">${port.enabled === false ? "已停用" : "本地端口"}</span>
      <a class="btn sm ghost" href="#/chain/${esc(options.portId)}">打开参数链路</a>
    </div>
    <div class="studio-grid">
      <div class="studio-main" id="wf-form">
        ${(schema.groups || []).map((group) => `
          <div class="card studio-card">
            <div class="card-head"><div><div class="card-title">${esc(group.label || group.key)}</div>
              <div class="card-sub">${(group.fields || []).length} 项</div></div></div>
            <div class="field-grid">${(group.fields || []).map((field) => h3FieldHtml(field, settings)).join("")}</div>
          </div>`).join("")}
        ${isLongForge ? `<div class="card studio-card">
          <div class="card-head"><div><div class="card-title">场景队列</div>
            <div class="card-sub">LongForge 按场景顺序生成；场景提示词写入 scene_data</div></div>
            <button class="btn sm ghost" id="lf-add-scene">+ 加场景</button></div>
          <div id="lf-scenes">${scenes.map(h3SceneHtml).join("")}</div>
        </div>` : ""}
      </div>
      <aside class="studio-side">
        <div class="card studio-card">
          <div class="card-head"><div class="card-title">当前工作流</div></div>
          <div class="studio-kv"><span>ID</span><code>${esc(workflow.id || options.workflowId)}</code></div>
          <div class="studio-kv"><span>类型</span>${typeBadge(workflow.type || "video")}</div>
          <div class="studio-kv"><span>模板</span><code>${esc((workflow.workflow_file || "").split("/").pop() || "—")}</code></div>
          <div class="hint">专属设置会写入端口 <b>${esc(options.portId)}</b> 的 <code>workflow_settings</code>，不影响其它端口。</div>
        </div>
        <div class="card studio-card">
          <div class="card-head"><div class="card-title">${isLongForge ? "运行提示" : "参数提示"}</div></div>
          <div class="hint">${isLongForge
            ? "场景队列支持逐段生成；参考图/音频从 UPdream 请求进入时，会写入 LongForge Media Loader。Before / Bridge 等高级动作仍由 LongForge 画布执行。"
            : "4 步最快，6 步平衡，8 步人脸最稳；RTX 超分和插帧由参数链路的 05 站点控制。"}</div>
        </div>
      </aside>
    </div>
    <div class="studio-actions">
      <button class="btn primary" id="wf-save">保存专属设置</button>
      <span class="hint" id="wf-save-hint">${settings.updated_at ? "上次保存：" + esc(settings.updated_at) : "尚未保存专属设置"}</span>
    </div>`;

  if (isLongForge) {
    $("#lf-add-scene", view).addEventListener("click", () => {
      const list = $("#lf-scenes", view);
      list.insertAdjacentHTML("beforeend", h3SceneHtml({ name: `Scene ${list.children.length + 1}`, prompt: "" }, list.children.length));
    });
    $("#lf-scenes", view).addEventListener("click", (event) => {
      const btn = event.target.closest("[data-remove-scene]");
      if (!btn) return;
      const rows = $$(".lf-scene", $("#lf-scenes", view));
      if (rows.length <= 1) return;
      btn.closest(".lf-scene").remove();
    });
  }

  $("#wf-save", view).addEventListener("click", async () => {
    const button = $("#wf-save", view);
    button.disabled = true;
    try {
      const next = { ...settings };
      $$("#wf-form [data-wf-field]", view).forEach((input) => {
        const key = input.dataset.wfField;
        let value = input.value;
        if (input.dataset.wfType === "number") {
          value = input.value === "" ? "" : Number(input.value);
        } else if (input.dataset.wfType === "boolean") {
          value = input.checked;
        }
        next[key] = value;
      });
      if (isLongForge) {
        next.scenes = $$("#lf-scenes .lf-scene", view).map((row, index) => ({
          name: ($(".lf-scene-name", row)?.value || `Scene ${index + 1}`).trim(),
          prompt: $(".lf-scene-prompt", row)?.value || "",
        }));
      }
      next.updated_at = new Date().toISOString();
      await api(`/ports/${options.portId}/workflow-settings`, { method: "POST", body: { settings: next } });
      toast("专属设置已保存");
      $("#wf-save-hint", view).textContent = "已保存，端口下次提交时生效";
    } catch (err) {
      toast(err.message || String(err), "error");
    } finally {
      button.disabled = false;
    }
  });
}

async function renderUltraFast(view) {
  return renderH3Studio(view, {
    kind: "ultrafast",
    workflowId: "comfyui_local_h3_ultrafast_v11",
    portId: "8038",
    title: "H3 UltraFast v11 专属设置",
    desc: "C站 UltraFast True 4 Steps：4/6/8 步、H3 参考生视频、HD 音频；保存到这里只作用于 8038。",
  });
}

async function renderLongForge(view) {
  return renderH3Studio(view, {
    kind: "longforge",
    workflowId: "comfyui_local_h3_longforge",
    portId: "8036",
    title: "LongForge 长片工作台",
    desc: "按场景写长片：每段一个场景提示词，LongForge 负责接缝、配对音频与导出；保存后由 8036 执行。",
  });
}

function renderHelp(view) {
  const errors = [
    ["E_NOT_WORKFLOW", "JSON 不是图片/视频生成工作流", "重新导出 API 格式，或手动指定类型"],
    ["E_NO_COMFY", "ComfyUI 不可达", "运行状态页启动 ComfyUI"],
    ["E_NODE_MISSING", "缺少自定义节点", "安装节点包后重启 ComfyUI"],
    ["E_MODEL_MISSING", "缺少模型文件", "在 ComfyUI 导入页勾选模型迁移，关联或复制"],
    ["E_MAPPING_FAILED", "映射槽位不完整", "到参数链路补齐提示词/尺寸/时长/参考图映射"],
    ["E_NO_CLOUD", "RunningHub 未就绪", "配置 Key 并填写云端工作流 ID"],
    ["E_RUN_FAILED", "实跑失败", "按 OOM / dtype / 节点错误处理"],
    ["E_PORT_DISABLED", "端口已停用", "到端口管理启用"],
    ["E_PORT_TYPE", "端口类型与请求不符", "图片请求发图片端口，视频请求发视频端口"],
    ["E_PORT_BACKEND", "端口没有勾选后端", "至少勾选本地、云端或 CLI"],
    ["E_PORT_WF", "端口绑定的工作流不可用", "重新选择默认工作流"],
  ];
  view.innerHTML = `
    <div class="diag-section-desc" style="margin-top:-4px">这里说明控制台的作用、九个页面的分工与完整配置流程；遇到错误时可对照末尾的错误码表排查。</div>
    <div class="section-title">这是什么 <span class="line"></span></div>
    <div class="card">
      <div class="small muted">本机 HTTP 中转：UPdream 把生成请求发到业务端口，端口再翻译给本机 ComfyUI（免费、串行）、RunningHub 云端（计费、可并发）或本机 updream CLI。同一套代理代码跑多个端口，每个端口绑定一条工作流和一种协议（视频异步 / 图片同步）。</div>
      <div class="small muted" style="margin-top:6px">一键启动：<span class="mono">start_all.bat</span>（ComfyUI + 全部已启用端口）；只开控制台：<span class="mono">start_updream_console.bat</span>。</div>
      <div class="small muted" style="margin-top:6px">控制台只读写配置和做测试，不代替业务端口；在「端口管理」改完设置后，重启对应端口才生效。生成流量永远不经过 8010。</div>
      <div class="small muted" style="margin-top:6px">发行包默认已内置当前端口参数、工作流与参数处理配置（见根目录 <span class="mono">workflows.default.json</span> / <span class="mono">pipelines.default.json</span>），首次运行无需从零建端口；长视频入口已下线，历史记录仍可在「任务队列」查看。</div>
    </div>
    <div class="section-title">左侧导航 <span class="line"></span></div>
    <div class="card" style="padding:0">
      <div class="table-wrap" style="border:0;border-radius:12px"><table><thead><tr><th>入口</th><th>用途</th></tr></thead><tbody>
        <tr><td class="mono small">01 运行状态</td><td class="small muted">ComfyUI、LLM、RunningHub Key、Updream 路径与端口监听总览；启动/停止底座，自动探测 CLI 与客户端路径。</td></tr>
        <tr><td class="mono small">02 端口管理</td><td class="small muted">增删改端口、勾选本地/云端/CLI 后端、绑定工作流、设置提示词/超分/插帧、查看参数处理项、拖动排序；每行可直接跳「链路」。</td></tr>
        <tr><td class="mono small">03 参数链路</td><td class="small muted">核心页面：一个端口一条参数链路，调参数、接处理节点、维护提示词模板、管理三个工作流库、设置后处理、查看回传链路。</td></tr>
        <tr><td class="mono small">04 算力共享</td><td class="small muted">公益性 P2P 算力共享：查看节点状态、加入/退出共享网络与贡献设置。</td></tr>
        <tr><td class="mono small">05 任务队列</td><td class="small muted">汇总 ComfyUI、算力共享与长视频历史任务：左侧任务列表 + 右侧统一输出预览，可按来源/状态筛选，6 秒自动刷新。</td></tr>
        <tr><td class="mono small">06 控制台</td><td class="small muted">ComfyUI、各业务端口与汇总日志，支持切换日志源、行数、自动刷新与复制。</td></tr>
        <tr><td class="mono small">07 诊断</td><td class="small muted">健康总览、配置校验、端口健康表、原始诊断数据与 AI 诊断助手。</td></tr>
        <tr><td class="mono small">08 备份迁移</td><td class="small muted">导出/导入生成资源（工作流、端口、模板、CLI、标准中间层、UPdream 模型模板）；按工作流单独导出/导入参数链路文件。</td></tr>
        <tr><td class="mono small">09 帮助</td><td class="small muted">本页。</td></tr>
      </tbody></table></div>
    </div>
    <div class="section-title">参数链路（03） <span class="line"></span></div>
    <div class="card">
      <div class="small muted">1. 顶部「运行位置」五链路带置顶吸附：01 客户端 → 02 参数处理 → 03 生成 → 04 后处理 → 05 回传。02/03/04 可点，本身就是导航，没有额外标签栏。</div>
      <div class="small muted" style="margin-top:6px">2. 02 参数处理页：页内选项分为「参数处理 / 提示词优化」。参数处理视图有一条合并工具条（端口选择、媒体/后端、模型、参数处理开关、筛选、保存），下面是参数卡片，每张卡三段：① UPdream 参数 → ② 处理节点 → ③ ComfyUI 字段 / CLI 参数，拖动端点即可接线；提示词优化视图维护视频/图片模板与模板 LLM。</div>
      <div class="small muted" style="margin-top:6px">3. 03 生成：主标签为「端口工作流 / 工作流库」。端口工作流内用顶栏端口下拉与胶囊切换端口，卡片里的「后端切换」标签（本地 / 云端 / CLI）与端口管理一致，选定后端后选择对应工作流并应用；工作流库按 ComfyUI / RunningHub / CLI 三个二级标签管理。</div>
      <div class="small muted" style="margin-top:6px">4. 04 后处理：页内选项分为「端口后处理 / 全局参数」。端口后处理按端口选择启用哪些后处理项（当前内置超分 / 插帧）；全局参数集中维护方案参数与云端工作流 ID。生成与后处理是平级站点，切到 03/04 时顶部不显示参数处理工具条，点 02 返回。</div>
      <div class="small muted" style="margin-top:6px">5. 提示词行末尾有只读「LLM 优化」节点；点它会切到 02 参数处理页的「提示词优化」选项。参数处理开关按端口生效，失败自动回退原值。</div>
    </div>
    <div class="section-title">端口管理（02） <span class="line"></span></div>
    <div class="card">
      <div class="small muted">每行一个端口：拖动行首手柄排序；端口列显示在线状态；操作列「链路 / API / 删除」。「链路」跳到该端口的参数链路，「API」切换协议，「删除」移除端口。</div>
      <div class="small muted" style="margin-top:6px">每行可直接改 UPdream 模型、提示词优化、后端、工作流、超分/插帧与名称；「参数处理」列会标出该端口已启用的处理动作数量，便于快速看出哪些端口有加工链路。</div>
      <div class="small muted" style="margin-top:6px">表头分隔线可拖动调整列宽，最右侧「操作」列边界也可拖动，把右侧空白拉进表格；双击任一分隔线恢复默认（宽度存在浏览器本地 updream.portColsPx.v2 / updream.portCols.v2）。右上角可新增端口、导入到 UPdream、同步到 UPdream。</div>
      <div class="small muted" style="margin-top:6px">图片端口支持「生成数量」（OpenAI n / count / num_images，1–10，默认串行；云端按张计费）；视频端口按协议固定 1 条。</div>
    </div>
    <div class="section-title">任务队列（05） <span class="line"></span></div>
    <div class="card">
      <div class="small muted">汇总 ComfyUI 任务、算力共享任务与历史长视频记录：左列是按来源（全部 / ComfyUI / 共享 / 长视频等）和状态筛选的任务列表，右侧是统一的输出预览——点左侧任一条，右侧切到该任务的视频 / 图片 / 输出文件。</div>
      <div class="small muted" style="margin-top:6px">预览面板与列表之间的竖条可拖动调整宽度（默认 400px，双击恢复），宽度保存在浏览器本地；列表每 6 秒自动刷新，预览不会打断正在播放的视频。任务卡里不再内嵌播放器，只提示「N 个输出 · 在右侧预览」；多输出任务可在预览区点缩略按钮切换。</div>
    </div>
    <div class="section-title">控制台与诊断 <span class="line"></span></div>
    <div class="card">
      <div class="small muted">控制台汇总 12 个日志源（ComfyUI + 各业务端口 + 汇总日志）：可切换日志源、200/500/1000/2000 行、手动刷新、2.5 秒自动刷新、一键复制。端口日志在端口由 8010 启动后生成。</div>
      <div class="small muted" style="margin-top:6px">诊断页先看健康总览（ComfyUI / 生成端口 / LLM / 配置校验），再看端口健康表和配置问题；底部可展开原始诊断 JSON。AI 诊断助手会带健康快照（可选最近日志），涉及重启/停止会二次确认。</div>
      <div class="small muted" style="margin-top:6px">LLM「测试连接」会做一次真实对话请求（不只看 /models）；失败时先检查 Key 与端点地址。</div>
    </div>
    <div class="section-title">备份迁移与参数链路分享（08） <span class="line"></span></div>
    <div class="card">
      <div class="small muted">整包迁移：勾选分类（工作流、CLI、端口、提示词模板、标准中间层、UPdream 模型模板）→ 先预览 → 下载 JSON；导入时先校验并预览新增/覆盖项，确认后才写入。关闭「覆盖」时已存在的条目会跳过，重复导入是安全的。</div>
      <div class="small muted" style="margin-top:6px">单条链路：下方「参数链路（按工作流分享）」按工作流列出当前链路，点「导出链路」下载 <span class="mono">&lt;workflow_id&gt;.updream-chain.json</span>。文件包含端口配置、工作流定义与参数映射（比例/时长/分辨率/参考图等）、实际工作流文件、参数处理流水线、超分/插帧与回传契约，一个文件对应一条工作流，可直接分享或换机导入。</div>
      <div class="small muted" style="margin-top:6px">导入链路：拖入文件后先预览工作流/端口/流水线状态，确认后一次写入工作流文件与注册表、创建链专属流水线 <span class="mono">chain_&lt;workflow_id&gt;_v1</span> 并绑定端口。端口冲突默认自动分配新端口（跳过 8099），也可改为覆盖；共享流水线不受影响。导入后到 UPdream 侧同步或选择该端口即可使用。</div>
    </div>
    <div class="section-title">当前端口 <span class="line"></span></div>
    <div class="diag-section-desc">来自「端口管理」的实时配置。增删改、拖动排序都在那里；视频 / 图片端口会自动分类。</div>
    <div class="card" style="padding:0">
      <div class="table-wrap" id="help-ports" style="border:0;border-radius:12px"><div class="loading">读取端口…</div></div>
    </div>
    <div class="section-title">首次配置流程 <span class="line"></span></div>
    <div class="diag-section-desc">按 01 → 05 的顺序完成配置；底座不通时，后续的工作流导入与端口任务都无法正常校验。</div>
    <div class="card">
      <div class="roadmap">
        <div class="roadmap-item"><div class="roadmap-phase">01</div><div><strong>配底座</strong><div class="small muted">运行状态：ComfyUI 地址/目录、运行环境 LLM（提示词模板「跟随系统」默认用它）、RunningHub Key、Updream 客户端/CLI 路径自动探测。</div></div></div>
        <div class="roadmap-item"><div class="roadmap-phase">02</div><div><strong>备工作流</strong><div class="small muted">03 参数链路 → 03 生成：导入 ComfyUI API JSON、扫描工作流、登记 CLI 模型；发布到 ComfyUI 或 RunningHub 工作流库。发行包已内置默认工作流库，通常只需补本机路径与 Key。</div></div></div>
        <div class="roadmap-item"><div class="roadmap-phase">03</div><div><strong>绑端口</strong><div class="small muted">02 端口管理：新建或编辑端口，选择协议，勾选本地/云端/CLI，绑定工作流并选择提示词、超分、插帧；拖动排序整理入口。默认端口可在此基础上直接改。</div></div></div>
        <div class="roadmap-item"><div class="roadmap-phase">04</div><div><strong>调链路</strong><div class="small muted">03 参数链路 → 02 参数处理：逐项确认 UPdream 参数、处理节点与后端字段；缺映射时按提示接线，保存后重启该端口生效。</div></div></div>
        <div class="roadmap-item"><div class="roadmap-phase">05</div><div><strong>接任务</strong><div class="small muted">UPdream 把生成任务发到端口；端口按配置优化提示词，再提交给 ComfyUI / RunningHub / CLI。结果按协议回传，超分/插帧在生成后执行。排查看 06 控制台、07 诊断与 05 任务队列。</div></div></div>
      </div>
    </div>
    <div class="section-title">提示词优化与 Key <span class="line"></span></div>
    <div class="card">
      <div class="small muted">提示词优化按端口配置（开关 + 模板），引擎可选 RunningHub 云端 LLM、LM Studio 或 ComfyUI 本地 LLM；优化失败自动回退原文，不影响出图/出片。需要有效 Key：用户级文件 <span class="mono">~/.runninghub/keys.json</span> 的 <span class="mono">enterprise</span>（LLM）与 <span class="mono">consumer</span>（业务），不要把 Key 写进项目文件。</div>
    </div>
    <div class="section-title">调试与错误码 <span class="line"></span></div>
    <div class="diag-section-desc">以下是常见错误码与处理方向，正常使用只需按上面的流程操作。</div>
    <div class="card" style="padding:0">
      <div class="table-wrap" style="border:0;border-radius:12px"><table><thead><tr><th>错误码</th><th>场景</th><th>解决方向</th></tr></thead><tbody>
        ${errors.map((row) => `<tr><td class="mono small">${esc(row[0])}</td><td class="small">${esc(row[1])}</td><td class="small muted">${esc(row[2])}</td></tr>`).join("")}
      </tbody></table></div>
    </div>
  `;
  api("/ports").then((data) => {
    const rows = (data && (data.ports || data.items)) || [];
    const host = $("#help-ports");
    if (!host) return;
    if (!rows.length) {
      host.innerHTML = '<div class="small muted">暂无端口，去「端口管理」新建。</div>';
      return;
    }
    const backendText = (p) => {
      const b = p.bound || {};
      const names = [];
      if (b.local && b.local.name) names.push("本地：" + b.local.name);
      if (b.cloud && b.cloud.name) names.push("云端：" + b.cloud.name);
      if (b.cli && b.cli.model) names.push("CLI：" + b.cli.model);
      if (!names.length) {
        const flags = [];
        const be = p.backends || {};
        if (be.local) flags.push("本地");
        if (be.cloud) flags.push("云端");
        if (be.cli) flags.push("CLI");
        return flags.join(" / ") || "未勾选后端";
      }
      return names.join("<br>");
    };
    host.innerHTML = `<table><thead><tr><th>端口</th><th>名称</th><th>类型</th><th>后端 / 绑定工作流</th></tr></thead><tbody>
      ${rows.map((p) => `<tr><td class="mono">${esc(String(p.id))}</td><td class="small">${esc(p.label || "")}</td><td class="small">${esc(p.type === "video" ? "视频" : p.type === "image" ? "图片" : (p.type || ""))}</td><td class="small muted">${backendText(p)}</td></tr>`).join("")}
    </tbody></table>`;
  }).catch(() => {
    const host = $("#help-ports");
    if (host) host.innerHTML = '<div class="small muted">读取端口失败，请刷新重试。</div>';
  });
}

/* ---------------- 启动 ---------------- */

async function refreshHealth() {
  try {
    const data = await api("/health");
    state.health = data;
    setHealth(true, "控制台在线");
  } catch (err) {
    setHealth(false, "控制台异常");
  }
}

/* ---------------- GitHub 更新 ---------------- */

let updateInfo = null;

function formatUpdateTime(value) {
  if (!value) return "-";
  const date = new Date(value);
  return isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

function renderUpdatePill(info) {
  const btn = $("#btn-update");
  if (!btn) return;
  const hasUpdate = !!(info && info.update_available);
  btn.hidden = !hasUpdate;
  if (!hasUpdate) return;
  const text = $("#update-text");
  if (text) text.textContent = info.local ? "更新 " + info.latest : "发现新版本";
  btn.title = [info.message, info.date].filter(Boolean).join("\n") || "发现 GitHub 新版本";
}

async function checkUpdate(manual = false) {
  try {
    const data = await api("/update/check" + (manual ? "?force=1" : ""));
    updateInfo = data;
    renderUpdatePill(data);
    if (manual) {
      if (data.update_available) toast("发现新版本 " + data.latest, "ok");
      else toast("已是最新版本", "ok");
    }
    return data;
  } catch (err) {
    if (manual) toast(err.message || "检查更新失败", "err");
    return null;
  }
}

function openUpdateDialog() {
  if (!updateInfo || !updateInfo.update_available) {
    checkUpdate(true);
    return;
  }
  const info = updateInfo;
  const modal = openModal({
    title: "发现新版本",
    body: `
      <div class="update-row"><span class="muted">当前版本</span><b class="mono">${esc(info.local || "未记录")}</b></div>
      <div class="update-row"><span class="muted">最新提交</span><b class="mono">${esc(info.latest)}</b></div>
      <div class="update-row"><span class="muted">提交时间</span><span>${esc(formatUpdateTime(info.date))}</span></div>
      ${info.message ? `<div class="update-msg">${esc(info.message)}</div>` : ""}
      <div class="update-note">更新只覆盖程序代码（updream_admin / updream_core / 脚本 / 文档），不会修改 workflows.json、data、runtime、ComfyUI 和模型；覆盖前会自动备份到 data/updates。</div>`,
    footer: `<button class="btn ghost" data-close="1" type="button">取消</button>
      <button class="btn primary" id="btn-update-now" type="button">立即更新</button>`,
  });
  const nowBtn = $("#btn-update-now", modal);
  nowBtn.addEventListener("click", async () => {
    nowBtn.disabled = true;
    nowBtn.textContent = "正在更新…";
    modal.querySelector(".modal-body").innerHTML =
      `<div class="update-progress"><span class="update-spinner"></span><span>正在下载并覆盖代码，请勿关闭控制台…</span></div>`;
    try {
      const res = await api("/update/apply", { method: "POST", body: {} });
      updateInfo = null;
      renderUpdatePill(null);
      modal.querySelector(".modal-body").innerHTML = `
        <div class="update-done-title">已更新到 ${esc(res.commit || "最新版本")}</div>
        <div class="small">本次更新 ${res.updated || 0} 个文件，备份在 <span class="mono">${esc(res.backup || "data/updates")}</span></div>
        <div class="update-note">${res.restart_required
          ? "Python 代码有变化，请关闭控制台窗口并重新启动 UpComfyUI 控制台后生效。"
          : "静态资源已更新，页面将自动刷新生效。"}</div>`;
      modal.querySelector(".modal-foot").innerHTML = res.restart_required
        ? `<button class="btn primary" data-close="1" type="button">知道了</button>`
        : `<button class="btn primary" id="btn-update-reload" type="button">刷新页面</button>`;
      if (res.restart_required) return;
      $("#btn-update-reload", modal).addEventListener("click", () => location.reload());
      setTimeout(() => location.reload(), 2500);
    } catch (err) {
      modal.querySelector(".modal-body").innerHTML =
        `<div class="error-box">${esc(err.message || "更新失败，请稍后重试")}</div>`;
      modal.querySelector(".modal-foot").innerHTML = `<button class="btn ghost" data-close="1" type="button">关闭</button>
        <button class="btn primary" id="btn-update-retry" type="button">重试</button>`;
      $("#btn-update-retry", modal).addEventListener("click", () => {
        closeModal();
        setTimeout(openUpdateDialog, 50);
      });
    }
  });
}

async function boot() {
  try {
    const health = await api("/health");
    setHealth(true, "控制台在线");
    const badge = $("#brand-version");
    if (badge && health.app_version) badge.textContent = "v" + health.app_version;
  } catch (err) {
    setHealth(false, "控制台未响应");
  }
  const updateBtn = $("#btn-update");
  if (updateBtn) updateBtn.addEventListener("click", openUpdateDialog);
  await navigate();
  checkUpdate(false);
  setInterval(() => checkUpdate(false), 30 * 60 * 1000);
}


$("#btn-refresh").addEventListener("click", () => {
  refreshHealth();
  navigate();
});

initTheme();
$("#theme-toggle").addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});

window.addEventListener("resize", () => {
  if (typeof window.__udPaintWires === "function") window.__udPaintWires();
  if (typeof window.__mapPaintWires === "function") window.__mapPaintWires();
});

boot();

/* ---------------- 流水线编排（卡片 + 泳道 + 调参面板） ---------------- */

const PIPE_LANES = [
  { kind: "adapter", label: "入参 / 出参适配", hint: "解析请求、选择模型、构建后端参数" },
  { kind: "processor", label: "参数处理", hint: "提示词优化、素材入站等生成前处理" },
  { kind: "executor", label: "任务执行", hint: "提交与轮询，可切换 RunningHub / ComfyUI / CLI" },
  { kind: "post", label: "生成后处理", hint: "合并、超分、插帧等（暂无已注册步骤）" },
];

const PIPE_SAMPLE_BODY = {
  content: [{ type: "text", text: "一只橘猫在草地上奔跑，电影感镜头" }],
  ratio: "9:16",
  duration: 5,
};

const PIPE_POLICY_LABELS = {
  abort: "中止请求",
  fallback: "回退继续",
  skip: "跳过该步",
};

// 参数处理面板：槽位 -> 上下文路径（与 updream_core/pipeline_steps.py 保持一致）
const PIPE_SLOT_PATHS = {
  prompt: "prompt.final",
  ratio: "request.ratio",
  duration: "request.duration",
  resolution: "request.resolution",
  megapixels: "request.megapixels",
  seed: "prompt.seed",
  reference_images: "media.images",
  reference_videos: "media.videos",
  reference_audios: "media.audios",
};

const PIPE_PARAM_GROUPS = {
  prompt: "提示词",
  media: "媒体",
  dimension: "尺寸 / 比例 / 像素",
  generation: "生成",
  output: "输出",
  capability: "能力",
  other: "其它",
};

// 每个参数可添加的处理动作；transform 表示只登记换算方式、由后端构建时执行
const PIPE_PARAM_OPS = {
  prompt: [
    { id: "trim", label: "去除首尾空白", effect: "value",
      desc: "清掉提示词前后的空白与换行，不改变正文。" },
    { id: "prefix", label: "加前缀", effect: "value",
      desc: "在提示词前拼接固定文本（已存在则不重复）。",
      params: [{ key: "text", label: "前缀", type: "text", placeholder: "如：电影感画面，" }] },
    { id: "suffix", label: "加后缀", effect: "value",
      desc: "在提示词末尾拼接固定文本（已存在则不重复）。",
      params: [{ key: "text", label: "后缀", type: "text", placeholder: "如：，超清细节" }] },
  ],
  ratio: [
    { id: "ratio_comfy", label: "比例→ComfyUI 标签", effect: "transform",
      desc: "构建本地工作流时写入「16:9 (Widescreen)」这类标签；标准层原值不变，只换算一次。" },
    { id: "default", label: "默认比例", effect: "value",
      desc: "输入为空时使用默认比例。",
      params: [{ key: "value", label: "默认值", type: "text", placeholder: "16:9" }] },
  ],
  duration: [
    { id: "sec_frames", label: "秒→帧", effect: "transform",
      desc: "构建时按工作流 fps（默认 24）换算为帧；标准层仍是秒，不会二次换算。" },
    { id: "clamp", label: "时长钳制", effect: "value",
      desc: "把时长限制在最小/最大秒数之间。",
      params: [
        { key: "min", label: "最小（秒）", type: "number", placeholder: "1" },
        { key: "max", label: "最大（秒）", type: "number", placeholder: "15" },
      ] },
    { id: "default", label: "默认时长", effect: "value",
      desc: "输入为空时使用默认秒数。",
      params: [{ key: "value", label: "默认值（秒）", type: "number", placeholder: "5" }] },
  ],
  resolution: [
    { id: "default", label: "默认分辨率", effect: "value",
      desc: "输入为空时使用默认画质档位。",
      params: [{ key: "value", label: "默认值", type: "text", placeholder: "720p" }] },
  ],
  megapixels: [
    { id: "res_mp", label: "分辨率→像素", effect: "transform",
      desc: "构建时按 480p/720p/1080p 或 1k/2k/4k 档位换算百万像素。" },
    { id: "size_mp", label: "尺寸→像素", effect: "transform",
      desc: "构建时把 1024x1024 这类尺寸换算成百万像素。" },
    { id: "clamp", label: "像素钳制", effect: "value",
      desc: "把百万像素限制在最小/最大值之间。",
      params: [
        { key: "min", label: "最小值", type: "number", placeholder: "0.1" },
        { key: "max", label: "最大值", type: "number", placeholder: "4" },
      ] },
    { id: "default", label: "默认像素", effect: "value",
      desc: "输入为空时使用默认百万像素。",
      params: [{ key: "value", label: "默认值", type: "number", placeholder: "1.0" }] },
  ],
  seed: [
    { id: "default", label: "默认种子", effect: "value",
      desc: "输入为空时使用固定种子，便于复现。",
      params: [{ key: "value", label: "种子", type: "number", placeholder: "12345" }] },
  ],
  reference_images: [
    { id: "limit", label: "数量上限", effect: "value",
      desc: "只保留前 N 张参考图。",
      params: [{ key: "max", label: "上限", type: "number", placeholder: "4" }] },
    { id: "dedupe", label: "去重", effect: "value", desc: "按 URL 保序去重。" },
  ],
  reference_videos: [
    { id: "limit", label: "数量上限", effect: "value",
      desc: "只保留前 N 个参考视频。",
      params: [{ key: "max", label: "上限", type: "number", placeholder: "3" }] },
    { id: "dedupe", label: "去重", effect: "value", desc: "按 URL 保序去重。" },
  ],
  reference_audios: [
    { id: "limit", label: "数量上限", effect: "value",
      desc: "只保留前 N 个参考音频。",
      params: [{ key: "max", label: "上限", type: "number", placeholder: "3" }] },
    { id: "dedupe", label: "去重", effect: "value", desc: "按 URL 保序去重。" },
  ],
};


/* ---------------- 执行流程（七阶段执行链路） ---------------- */

const FLOW_STAGES = [
  {
    key: "ingest", no: "01", label: "入参",
    hint: "解析请求体为统一入参：提示词、素材、画幅、时长",
    types: ["ingest.request"],
    contract: {
      type: "ingest.request",
      inputs: ["request.body"],
      outputs: ["input.prompt_raw", "request.ratio", "request.duration"],
    },
  },
  {
    key: "mapping", no: "02", label: "映射",
    hint: "参数与 UpComfyUI 内置参数的对应关系：模型、工作流、字段映射",
    types: ["route.model", "emit.cloud_nodes", "emit.comfy_workflow"],
    contract: {
      type: "mapping.*（后端待接入）",
      inputs: ["request.models", "request.port_config", "prompt.final", "media.images"],
      outputs: ["routing.model", "backend_payload"],
    },
  },
  {
    key: "process", no: "03", label: "处理",
    hint: "前处理：提示词优化、图片压缩/缩放/识别、视频与音频拆分、素材入站",
    types: ["media.ingest", "process.prompt_enhance"],
    contract: {
      type: "process.*",
      inputs: ["input.prompt_raw", "media.images"],
      outputs: ["prompt.final", "media.image_names"],
    },
  },
  {
    key: "submit", no: "04", label: "提交",
    hint: "组装后端参数，提交 UpComfyUI / RunningHub 任务",
    types: ["execute.submit"],
    contract: {
      type: "execute.submit",
      inputs: ["backend_payload", "routing"],
      outputs: ["meta.handle", "meta.status"],
    },
  },
  {
    key: "execute", no: "05", label: "执行",
    hint: "ComfyUI / RunningHub 工作流运行并轮询结果",
    types: ["execute.poll"],
    contract: {
      type: "execute.poll",
      inputs: ["meta.handle"],
      outputs: ["artifact.video_url", "meta.status"],
    },
  },
  {
    key: "post", no: "06", label: "后处理",
    hint: "后处理：超分插帧、合并、转存（内置 ComfyUI 工作流）",
    types: [],
    contract: {
      type: "post.*（后端待接入）",
      inputs: ["artifact.raw"],
      outputs: ["artifact.final"],
    },
  },
  {
    key: "return", no: "07", label: "回传",
    hint: "按端口协议组装并返回最终结果",
    types: [],
    contract: {
      type: "return.*（后端待接入）",
      inputs: ["artifact.final", "meta.status"],
      outputs: ["HTTP response"],
    },
  },
];

const FLOW_MODE_LABELS = { off: "关闭", shadow: "影子对照", active: "正式执行" };

// 内置能力：全部以 ComfyUI 工作流承载，作为 03 处理（前处理）/ 06 后处理 的步骤。
const FLOW_BUILTINS = {
  process: [
    { name: "图片压缩", summary: "按格式与质量压缩输入图片", workflow: "builtin.image_compress" },
    { name: "分辨率调整", summary: "按目标边长或画幅等比缩放", workflow: "builtin.image_resize" },
    { name: "图片二次处理", summary: "基于内置工作流的重绘 / 修复", workflow: "builtin.image_edit" },
    { name: "提示词优化", summary: "LLM 改写并清洗提示词", workflow: "process.prompt_enhance", ready: true },
    { name: "视频拆分", summary: "按镜头或时长拆分为片段", workflow: "builtin.video_split" },
    { name: "音频拆分", summary: "分离人声 / 背景或按段切分", workflow: "builtin.audio_split" },
    { name: "图片识别", summary: "识别主体、标签与参考素材", workflow: "builtin.image_recognize" },
  ],
  post: [
    { name: "超分插帧", summary: "放大分辨率并补帧后回传", workflow: "builtin.upscale_interp" },
  ],
};


/* ---------------- 参数链路（传入 + 处理 + 传出 合并页） ---------------- */

// 单页四段：① 模型参数 ② 标准槽位 ③ 处理节点 ④ 后端目标。一行一个槽位，就地编辑。
async function renderChain(view, portParam) {
  let ports = [];
  let portOptions = {};
  let models = [];
  let settings = null;
  let pipelinesDoc = { pipelines: [], bindings: {} };
  let runtime = { mode: "active", backends: ["cloud", "local"], ports: [] };
  let portId = portParam || "";
  let catalog = null;
  let modelKey = "";
  let modelMapping = {};
  let bindings = {};
  let cleared = new Set();
  let rules = [];
  let post = { upscale: "off", interp: "off" };
  let dirty = { model: false, out: false, rules: false, post: false };
  let openSlot = "";
  let filter = "ops";
  let busy = false;
  let mainEl = null;

  const clone = (value) => JSON.parse(JSON.stringify(value == null ? {} : value));
  const dirtyAny = () => dirty.model || dirty.out || dirty.rules || dirty.post;
  const portOf = () => ports.find((p) => String(p.id) === String(portId)) || null;
  const modelOf = (key) => models.find((m) => m.key === key) || null;
  const media = () => (catalog && catalog.port && catalog.port.type === "image" ? "image" : "video");
  const isCli = () => Boolean(catalog && catalog.mode === "cli");
  const slots = () => {
    const standards = (catalog && catalog.standards) || {};
    const byMedia = (standards.media || {})[media()] || {};
    return byMedia.slots || [];
  };
  const params = () => (modelOf(modelKey) || {}).params || [];
  const nodes = () => ((catalog && catalog.capabilities) || {}).nodes || [];
  const cliParams = () => ((catalog && catalog.capabilities) || {}).cli_params || [];
  const boundPipeline = () => {
    const id = ((pipelinesDoc.bindings || {})[String(portId)]) || "";
    return (pipelinesDoc.pipelines || []).find((item) => item.id === id) || null;
  };
  const runtimeEnabled = () => {
    const list = (runtime.ports || []).map(String);
    return !list.length || list.indexOf(String(portId)) >= 0;
  };

  const slotLabel = (key) => {
    const hit = slots().find((slot) => slot.key === key);
    return (hit && (hit.label || hit.key)) || key || "";
  };
  const ruleOf = (key) => rules.find((rule) => rule && rule.slot === key) || null;
  const opsOf = (key) => {
    const rule = ruleOf(key);
    return (rule && rule.ops) || [];
  };
  // 启用中的处理动作（规则禁用或单个动作禁用都不算）
  const activeOpsOf = (key) => {
    const rule = ruleOf(key);
    if (!rule || rule.enabled === false) return [];
    return (rule.ops || []).filter((op) => op && op.enabled !== false);
  };
  const pipelineOpsInfo = (pid) => pipelineParamOpsInfo(pipelinesDoc, pid);
  const ensureRule = (key) => {
    let rule = ruleOf(key);
    if (!rule) {
      rule = { slot: key, enabled: true, ops: [] };
      rules.push(rule);
    }
    return rule;
  };
  const opDef = (key, opId) => (PIPE_PARAM_OPS[key] || []).find((item) => item.id === opId) || null;

  const loadDocs = async () => {
    const [portRes, modelRes, pipeRes, settingsRes] = await Promise.all([
      api("/ports"), api("/updream/models"), api("/pipelines"), api("/settings"),
    ]);
    ports = portRes.ports || [];
    portOptions = portRes.options || {};
    models = modelRes.models || [];
    pipelinesDoc = pipeRes || { pipelines: [], bindings: {} };
    runtime = pipelinesDoc.runtime || runtime;
    settings = settingsRes || {};
  };

  const loadCatalog = async () => {
    catalog = await api("/mapping/catalog?port=" + encodeURIComponent(portId));
    modelKey = (catalog.updream_model || {}).key || "";
    modelMapping = clone((modelOf(modelKey) || {}).mapping || {});
    if (isCli()) {
      const effective = {
        ...(catalog.cli_model_mapping || {}),
        ...(catalog.cli_port_mapping || {}),
      };
      bindings = mappingDeriveCliBindings(effective);
    } else {
      bindings = mappingDeriveBindings(catalog.mapping || {});
    }
    cleared = new Set();
    const pipeline = boundPipeline();
    const step = pipeline && (pipeline.steps || []).find((item) => item.type === "process.param_rules");
    rules = clone((step && step.params && step.params.rules) || []);
    const portCfg = portOf() || {};
    post = {
      upscale: (portCfg.upscale || {}).template || "off",
      interp: (portCfg.interp || {}).template || "off",
    };
    dirty = { model: false, out: false, rules: false, post: false };
    openSlot = "";
  };

  const refresh = async () => {
    try {
      await loadDocs();
      if (!portOf()) portId = String((ports[0] || {}).id || "");
      await loadCatalog();
      draw();
    } catch (err) {
      view.innerHTML = errorHtml(err.message);
    }
  };

  const issues = () => {
    const out = [];
    const nodeMap = {};
    nodes().forEach((node) => { nodeMap[String(node.id)] = node; });
    slots().forEach((slot) => {
      if (slot.required && !modelMapping[slot.key]) {
        out.push({ slot: slot.key, level: "err",
          text: "必填槽位「" + (slot.label || slot.key) + "」未接模型参数" });
      }
      const binding = bindings[slot.key];
      if (isCli() || !binding || binding.kind === "list" || binding.node == null
        || String(binding.node) === "") return;
      const node = nodeMap[String(binding.node)];
      if (!node) {
        out.push({ slot: slot.key, level: "warn",
          text: "「" + (slot.label || slot.key) + "」目标节点 #" + binding.node + " 已不存在" });
        return;
      }
      if (binding.field && !(node.fields || []).some((field) => field.name === binding.field)) {
        out.push({ slot: slot.key, level: "warn",
          text: "「" + (slot.label || slot.key) + "」目标字段 " + binding.field + " 已不存在" });
      }
    });
    return out;
  };

  const filtered = () => {
    const list = slots();
    if (filter === "unlinked") return list.filter((slot) => !modelMapping[slot.key]);
    if (filter === "ops") return list.filter((slot) => activeOpsOf(slot.key).length);
    if (filter === "reserved") return list.filter((slot) => (slot.tier || "core") === "reserved");
    if (filter === "issues") {
      const keys = new Set(issues().map((item) => item.slot));
      return list.filter((slot) => keys.has(slot.key));
    }
    if (filter === "all") return list;
    // 默认：只显示本端口用得上的参数项（接了参数 / 有目标 / 有处理 / 必填）
    return list.filter((slot) => modelMapping[slot.key] || bindings[slot.key]
      || opsOf(slot.key).length || slot.required);
  };

  const targetOptions = (slot) => {
    const out = [];
    nodes().forEach((node) => {
      const fields = (node.fields || []).filter((field) => field.kind !== "link");
      const head = "#" + node.id + " " + (node.class_type || node.title || "");
      if (slot.type === "node" || slot.type === "size") {
        out.push({ value: node.id + "|", label: head });
        return;
      }
      fields.forEach((field) => {
        out.push({ value: node.id + "|" + field.name, label: head + " · " + field.name });
      });
    });
    return out;
  };

  const targetValue = (slot) => {
    const binding = bindings[slot.key];
    if (!binding) return "";
    if (binding.kind === "list") return "__list__";
    if (isCli()) return binding.param || "";
    if (binding.node == null) return "";
    return String(binding.node) + "|" + (binding.field || "");
  };

  const targetHtml = (slot) => {
    if (MAPPING_READONLY_SLOTS.has(slot.key)) {
      return '<div class="chain-readonly">由代理自动处理</div>';
    }
    if (isCli()) {
      const fixed = cliParams().find((item) => item.slot === slot.key && item.fixed);
      if (fixed) {
        return `<div class="chain-readonly">固定 --${esc(fixed.param)}（由代理写入）</div>`;
      }
      const current = targetValue(slot);
      const options = cliParams().map((item) =>
        `<option value="${esc(item.param)}" ${item.param === current ? "selected" : ""}>--${esc(item.param)} · ${esc(item.label || "")}</option>`).join("");
      return `<select class="wb-select" data-target="${slot.key}">
          <option value="">— 不绑定 —</option>${options}
        </select>
        <span class="chain-hint">CLI 参数名，值原样透传</span>`;
    }
    if (slot.type === "media_list") {
      const list = (bindings[slot.key] || {}).nodes || [];
      return `<button class="btn sm ghost chain-list-btn" type="button" data-chain-open="${slot.key}">
          ${list.length ? "节点列表 · " + list.length + " 个" : "选择节点…"}
        </button>
        <span class="chain-hint clamp" title="${esc(list.map((id) => "#" + id).join("、"))}">${list.length ? "按顺序写入 " + list.map((id) => "#" + id).join("、") : "多节点按顺序写入，点开管理"}</span>`;
    }
    const current = targetValue(slot);
    const options = targetOptions(slot).map((item) =>
      `<option value="${esc(item.value)}" ${item.value === current ? "selected" : ""}>${esc(item.label)}</option>`).join("");
    const hint = slot.type === "size" ? "宽高成对写入（默认 width / height）" : "";
    return `<select class="wb-select" data-target="${slot.key}">
        <option value="">— 不映射 —</option>${options}
      </select>
      ${hint ? `<span class="chain-hint">${hint}</span>` : ""}`;
  };

  const chainHtml = (slot) => {
    const ops = opsOf(slot.key);
    const open = openSlot === slot.key;
    const nodesHtml = ops.slice(0, 3).map((op, index) => {
      const def = opDef(slot.key, op.op) || { label: op.op, effect: "value", desc: "" };
      const kind = def.effect === "transform" ? "transform" : "value";
      const title = (def.label || op.op) + " · " + (def.effect === "transform" ? "构建时转换" : "构建前改值")
        + (def.desc ? "：" + def.desc : "");
      return `${index ? '<span class="pipe-node-link" aria-hidden="true"></span>' : ""}
        <button class="pipe-node ${kind} ${op.enabled === false ? "off" : ""}" type="button"
          data-chain-open="${esc(slot.key)}" title="${esc(title)}">
          <span class="pipe-node-dot"></span><span class="pipe-node-label">${esc(def.label || op.op)}</span>
        </button>`;
    }).join("");
    const more = ops.length > 3
      ? `<span class="pipe-node-link" aria-hidden="true"></span>
         <button class="pipe-node more" type="button" data-chain-open="${esc(slot.key)}">+${ops.length - 3}</button>`
      : "";
    let llmNode = "";
    if (slot.key === "prompt") {
      const enh = (portOf() || {}).enhancer || null;
      const off = Boolean(enh && enh.enabled === false);
      const tip = !enh ? "提示词优化：跟随全局配置，点击去模板页"
        : `提示词优化${off ? "已关闭" : "已开启"}${enh.template ? " · 模板 " + enh.template : ""}，点击去模板页`;
      llmNode = `<span class="pipe-node-link" aria-hidden="true"></span>
        <a class="pipe-node llm ${off ? "off" : ""}" href="#" data-chain-goto="prompts"
          title="${esc(tip)}">
          <span class="pipe-node-dot"></span><span class="pipe-node-label">${off ? "LLM 关" : "LLM 优化"}</span>
        </a>`;
    }
    const addLabel = ops.length ? "＋" : "＋ 处理";
    return `<div class="pipe-mw-chain ${ops.length ? "has-ops" : "is-empty"} ${open ? "open" : ""}">
        ${nodesHtml}${more}${llmNode}
        <button class="pipe-node add ${ops.length ? "tail" : "empty"}" type="button"
          data-chain-open="${esc(slot.key)}">${addLabel}</button>
      </div>`;
  };

  const opsEditor = (slot) => {
    const key = slot.key;
    const defs = PIPE_PARAM_OPS[key] || [];
    const ops = opsOf(key);
    const cards = ops.map((op, index) => {
      const def = opDef(key, op.op) || { label: op.op, desc: "", effect: "value", params: [] };
      const paramsHtml = (def.params || []).map((param) =>
        `<label class="pipe-field"><span>${esc(param.label)}</span>
          <input class="pipe-input" type="${param.type === "number" ? "number" : "text"}"
            data-op-param="${esc(param.key)}" data-op-slot="${esc(key)}" data-op-index="${index}"
            value="${esc((op.params || {})[param.key] == null ? "" : String((op.params || {})[param.key]))}"
            placeholder="${esc(param.placeholder || "")}"></label>`).join("");
      return `<div class="pipe-op-card ${op.enabled === false ? "disabled" : ""}">
        <div class="pipe-op-head">
          <span class="pipe-op-no">${String(index + 1).padStart(2, "0")}</span>
          <span class="pipe-op-name">${esc(def.label || op.op)}</span>
          <span class="pipe-chip ${def.effect === "transform" ? "warn" : ""}">${def.effect === "transform" ? "构建时转换" : "构建前改值"}</span>
          <span class="pipe-op-actions">
            <button class="pipe-icon" data-op-up="${index}" data-op-slot="${esc(key)}" type="button" title="上移">↑</button>
            <button class="pipe-icon" data-op-down="${index}" data-op-slot="${esc(key)}" type="button" title="下移">↓</button>
            <button class="pipe-icon" data-op-toggle="${index}" data-op-slot="${esc(key)}" type="button"
              title="${op.enabled === false ? "启用" : "停用"}">${op.enabled === false ? "○" : "●"}</button>
            <button class="pipe-icon danger" data-op-del="${index}" data-op-slot="${esc(key)}" type="button" title="删除">×</button>
          </span>
        </div>
        <div class="pipe-op-desc">${esc(def.desc || "")}</div>
        ${paramsHtml ? `<div class="pipe-op-params">${paramsHtml}</div>` : ""}
      </div>`;
    }).join("");
    const used = new Set(ops.map((op) => op.op));
    const addButtons = defs.filter((def) => !used.has(def.id)).map((def) =>
      `<button class="btn sm ghost" data-add-op="${esc(def.id)}" data-op-slot="${esc(key)}" type="button"
        title="${esc(def.desc || "")}">＋ ${esc(def.label)}</button>`).join("");
    return `<div class="chain-detail-title">处理链 · ${esc(slot.label || key)}</div>
      <div class="chain-hint">按顺序执行，只改标准层取值；处理失败自动回退原值</div>
      <div class="chain-ops">${cards || '<div class="pipe-panel-note">还没有处理动作，从下面添加。</div>'}</div>
      ${defs.length
        ? `<div class="pipe-op-add"><span class="pipe-help">添加处理：</span>${addButtons || '<span class="pipe-help">该参数的动作已全部添加</span>'}</div>`
        : '<div class="pipe-help">该参数暂不支持处理动作。</div>'}`;
  };

  const listEditor = (slot) => {
    const key = slot.key;
    const current = ((bindings[key] || {}).nodes || []).map(String);
    const fields = nodes().map((node) => {
      const ordered = current.indexOf(String(node.id));
      return { node, ordered };
    }).sort((a, b) => {
      if (a.ordered >= 0 && b.ordered >= 0) return a.ordered - b.ordered;
      if (a.ordered >= 0) return -1;
      if (b.ordered >= 0) return 1;
      return Number(a.node.id) - Number(b.node.id);
    });
    const chips = current.map((id, index) => `
      <span class="mapping-chip">#${esc(id)}
        <button type="button" data-list-up="${index}" data-list-slot="${esc(key)}" title="上移">↑</button>
        <button type="button" data-list-down="${index}" data-list-slot="${esc(key)}" title="下移">↓</button>
        <button type="button" data-list-del="${index}" data-list-slot="${esc(key)}" title="移除">×</button>
      </span>`).join("");
    return `<div class="chain-detail-title">节点列表 · ${esc(slot.label || key)}</div>
      <div class="chain-hint">勾选要写入的节点，顺序决定参考素材的编号</div>
      ${current.length ? `<div class="mapping-chips">${chips}</div>` : ""}
      <div class="chain-node-picks">
        ${fields.map(({ node, ordered }) => `
          <label class="chain-pick">
            <input type="checkbox" data-list-node="${esc(node.id)}" data-list-slot="${esc(key)}"
              ${ordered >= 0 ? "checked" : ""}>
            <span>#${esc(node.id)} ${esc(node.class_type || "")}</span>
            ${ordered >= 0 ? `<em>第 ${ordered + 1} 个</em>` : ""}
          </label>`).join("")}
      </div>`;
  };

  const detailHtml = (slot) => {
    const extra = slot.type === "media_list" ? listEditor(slot) : "";
    return `<div class="chain-detail">
      <div class="chain-detail-col">${opsEditor(slot)}</div>
      ${extra ? `<div class="chain-detail-col">${extra}</div>` : ""}
      <div class="chain-detail-col">
        <div class="chain-detail-title">这一步在做什么</div>
        <p class="chain-hint">① 选 UPdream 请求体里的参数（模型级映射，同模型端口共用）。</p>
        <p class="chain-hint">行首是参数项（固定契约，不可增删）；同一参数项在不同后端可以落到不同字段。</p>
        <p class="chain-hint">② 处理节点在构建后端参数前改值；转换类动作交给构建器换算一次。</p>
        <p class="chain-hint">③ 目标决定这个参数项最终写到哪个字段。</p>
      </div>
    </div>`;
  };

  const chainLinkHtml = (on) => `<div class="chain-link ${on ? "on" : ""}" aria-hidden="true">
    <span class="chain-link-dot"></span>
    <span class="chain-link-line"></span>
    <span class="chain-link-dot"></span>
  </div>`;

  const rowHtml = (slot) => {
    const paramKey = modelMapping[slot.key] || "";
    const usedBy = {};
    Object.entries(modelMapping).forEach(([key, param]) => {
      if (param) usedBy[param] = key;
    });
    const options = params().map((param) => {
      const other = usedBy[param.param] && usedBy[param.param] !== slot.key
        ? ` · 占用：${slotLabel(usedBy[param.param])}` : "";
      return `<option value="${esc(param.param)}" ${param.param === paramKey ? "selected" : ""}>${esc(param.label || param.param)} · ${esc(param.param)}${esc(other)}</option>`;
    }).join("");
    const missing = slot.required && !paramKey;
    const open = openSlot === slot.key;
    const binding = bindings[slot.key];
    const ops = opsOf(slot.key).length;
    const tags = [
      slot.required ? '<span class="mapping-pill req">必填</span>' : "",
      paramKey ? '<span class="wb-tag ok">已接参数</span>' : "",
      binding ? '<span class="wb-tag ok">已映射</span>' : "",
      (!paramKey && !binding && !ops && !slot.required) ? '<span class="wb-tag">未使用</span>' : "",
    ].join("");
    return `<div class="chain-card ${open ? "open" : ""} ${missing ? "miss" : ""}" data-chain-row="${esc(slot.key)}">
      <div class="chain-card-head">
        <span class="chain-slot-name">${esc(slot.label || slot.key)}</span>
        <span class="chain-slot-key"><span class="wb-key">${esc(slot.key)}</span> · ${esc(mappingTypeCn(slot.type))}</span>
        <span class="chain-row-tags">${tags}</span>
      </div>
      <div class="chain-flow">
        <div class="chain-box">
          <span class="chain-box-label">UPdream 参数</span>
          <select class="wb-select" data-model-param="${esc(slot.key)}" title="该参数项接哪个 UPdream 参数">
            <option value="">— 不连接 —</option>${options}
          </select>
        </div>
        ${chainLinkHtml(Boolean(paramKey))}
        <div class="chain-box proc">
          <span class="chain-box-label">处理</span>
          ${chainHtml(slot)}
        </div>
        ${chainLinkHtml(Boolean(binding))}
        <div class="chain-box">
          <span class="chain-box-label">${isCli() ? "CLI 参数" : "ComfyUI 字段"}</span>
          ${targetHtml(slot)}
        </div>
      </div>
      ${open ? detailHtml(slot) : ""}
    </div>`;
  };

  const stageStripHtml = () => {
    const model = modelOf(modelKey) || {};
    const image = media() === "image";
    const backendLoc = catalog.mode === "cli" ? "本机"
      : (catalog.mode === "comfy_local" ? "本机" : "云端");
    const backendName = catalog.mode === "cli" ? "Updream CLI"
      : (catalog.mode === "comfy_local" ? "ComfyUI" : "RunningHub");
    const telaWorkflow = Boolean(catalog.workflow && catalog.workflow.tela);
    const workflow = (catalog.workflow && (catalog.workflow.name || catalog.workflow.id))
      || (catalog.cli_model && catalog.cli_model.label) || "未绑定工作流";
    const upText = post.upscale !== "off" ? "超分 " + post.upscale : "超分关闭";
    const itpText = post.interp !== "off" ? "插帧 " + post.interp : "插帧关闭";
    const stages = [
      { no: "01", title: "UPdream 客户端",
        sub: model.label || "模型", tip: `${model.label || "模型"} · ${image ? "OpenAI Images" : "Seedance"} 协议`,
        loc: "客户端" },
      { no: "02", title: "参数处理", sub: "传入 / 处理 / 传出",
        tip: "当前页 · 参数处理 / 提示词优化", loc: "中转", goto: "params" },
      { no: "03", title: "生成", sub: telaWorkflow ? "Tela 本机引擎" : backendName,
        tip: telaWorkflow
          ? `Tela · ${workflow}，点击打开 Tela 参数与工作流库`
          : `${backendName} · ${workflow}，点击切换工作流库`,
        loc: telaWorkflow ? "本机" : backendLoc, goto: "models" },
      { no: "04", title: "后处理", sub: `${upText} · ${itpText}`,
        tip: `后处理：${upText} · ${itpText}；超分 / 插帧只是其中一类，点击进入后处理配置`,
        loc: "后处理", goto: "post" },
      { no: "05", title: "回传", sub: "结果 URL", loc: "客户端" },
    ];
    const body = stages.map((stage, index) => {
      const attrs = stage.href
        ? `href="${stage.href}" title="${esc(stage.tip || stage.title)}"`
        : (stage.goto
          ? `role="button" tabindex="0" href="#" data-chain-goto="${esc(stage.goto)}" title="${esc(stage.tip || stage.title)}"`
          : `title="${esc(stage.tip || stage.title)}"`);
      const tag = (stage.href || stage.goto) ? "a" : "div";
      const active = Boolean(stage.goto && stage.goto === activeTab);
      return `${index ? '<span class="chain-stage-arrow" aria-hidden="true"></span>' : ""}
        <${tag} class="chain-stage ${active ? "active" : ""} ${stage.remote ? "remote" : ""}" ${attrs}>
          <span class="chain-stage-no">${stage.no}</span>
          <span class="chain-stage-body"><b>${esc(stage.title)}</b><em>${esc(stage.sub)}</em></span>
          <span class="chain-stage-loc">${esc(stage.loc)}</span>
        </${tag}>`;
    }).join("");
    return `<div class="chain-stages" aria-label="运行位置">${body}</div>`;
  };

  let promptsPane = null;
  let postPane = null;
  let modelsPane = null;
  let activeTab = "params";
  let paramsView = "mapping"; // 参数处理页内的选项：mapping=参数处理 / prompts=提示词优化
  let genView = "port";       // 03 生成页内的选项：port=端口工作流 / library=工作流库
  let postView = "port";      // 04 后处理页内的选项：port=端口后处理 / global=全局参数
  let genPortId = "";
  let genBackend = "";
  let genPendingWf = "";
  let genDirty = false;
  let genBusy = false;
  let genMeta = { status: {}, cli: [] };

  const loadPromptPane = async (category) => {
    const body = $("#chain-prompt-body", view);
    if (!body) return;
    const cat = category || (media() === "image" ? "image" : "video");
    $$("[data-prompt-cat]", promptsPane).forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.promptCat === cat);
    });
    body.innerHTML = loadingHtml("读取提示词模板…");
    try {
      const [data, endpoints] = await Promise.all([
        api("/templates"), loadLlmEndpoints().catch(() => []),
      ]);
      await renderTemplates(body, { data, endpoints, category: cat });
      promptsPane.dataset.loaded = "1";
    } catch (err) {
      body.innerHTML = errorHtml(err.message);
    }
  };

  const loadSettingsPane = async () => {
    const body = $("#chain-settings-body", view);
    if (!body) return;
    body.innerHTML = loadingHtml("读取后处理全局参数…");
    try {
      await renderSettings(body, true);
      body.dataset.loaded = "1";
    } catch (err) {
      body.innerHTML = errorHtml(err.message);
    }
  };

  const renderTelaPane = async (body) => {
    const data = await api("/tela?port=" + encodeURIComponent(portId));
    const cfg = data.tela || {};
    const meta = data.meta || {};
    const quant = cfg.quant || {};
    const qChoices = meta.quant_choices || {};
    const checkpointOptions = Array.from(new Set(
      [].concat(meta.checkpoints || [], [cfg.checkpoint]).filter(Boolean)));
    const loraOptions = Array.from(new Set(
      ["none"].concat(meta.loras || [], [cfg.lora || "none"]).filter(Boolean)));
    const mpMap = cfg.resolution_megapixels || {};
    const optionHtml = (items, value) => items.map((item) =>
      `<option value="${esc(item)}" ${String(item) === String(value) ? "selected" : ""}>${esc(item)}</option>`).join("");
    const card = (title, sub, fields) => `<div class="card"><div class="card-head"><div>
        <div class="card-title">${esc(title)}</div><div class="card-sub">${esc(sub)}</div></div></div>
        <div class="grid settings-fields">${fields}</div></div>`;
    const input = (key, label, value, type, attrs) => `<div class="field"><label>${esc(label)}</label>
      <input type="${type || "text"}" data-tela-field="${esc(key)}" value="${esc(value == null ? "" : value)}" ${attrs || ""}></div>`;
    const select = (key, label, items, value) => `<div class="field"><label>${esc(label)}</label>
      <select data-tela-field="${esc(key)}">${optionHtml(items, value)}</select></div>`;
    const modelFields = [
      select("checkpoint", "主模型 Checkpoint", checkpointOptions, cfg.checkpoint),
      select("lora", "LoRA（none 为不启用）", loraOptions, cfg.lora || "none"),
      input("steps", "采样步数（4 快 / 6 平衡 / 8 稳）", cfg.steps, "number", 'min="1" max="50" step="1"'),
      input("fps", "帧率 FPS（H3 原生 24）", cfg.fps, "number", 'min="8" max="60" step="1"'),
      ...["dit", "vae-video-dec", "text"].map((part) =>
        select("quant|" + part, "量化 · " + part, qChoices[part] || [quant[part] || ""], quant[part])),
    ].join("");
    const sizeFields = [
      select("size_mode", "尺寸模式", ["auto", "fixed"], cfg.size_mode || "auto"),
      input("size", "固定尺寸（fixed 模式使用，如 736x1024）", cfg.size || "736x1024"),
      input("megapixels", "默认像素数（MP）", cfg.megapixels, "number", 'min="0.1" max="4" step="0.01"'),
      input("max_megapixels", "像素数上限（MP）", cfg.max_megapixels, "number", 'min="0.2" max="4" step="0.01"'),
      ...["480p", "720p", "1080p"].map((key) =>
        input("mp|" + key, "分辨率 " + key + "（MP）", mpMap[key], "number", 'min="0.1" max="4" step="0.01"')),
      input("ref_size", "参考图缩放（如 0.92mp，留空不缩放）", cfg.ref_size || ""),
    ].join("");
    const limitFields = [
      input("min_refs", "最少参考图数（0 不限制）", cfg.min_refs, "number", 'min="0" max="8" step="1"'),
      input("max_refs", "最多参考图数（0 不限制）", cfg.max_refs, "number", 'min="0" max="8" step="1"'),
      input("min_frames", "最少帧数", cfg.min_frames, "number", 'min="5" max="721" step="1"'),
      input("max_frames", "最多帧数（决定最长时长）", cfg.max_frames, "number", 'min="5" max="721" step="1"'),
      `<div class="field"><label>帧数对齐</label>
        <label class="check-line"><input type="checkbox" data-tela-field="align_frames" ${cfg.align_frames === false ? "" : "checked"}> 按 17n+5 对齐（1 秒≈39 帧）</label></div>`,
      select("audio", "音频", meta.audio_choices || ["generate", "none", "forced"], cfg.audio || "generate"),
      select("vram_budget", "显存预算", meta.vram_choices || ["auto", "6gb", "8gb", "12gb", "16gb", "24gb"], cfg.vram_budget || "16gb"),
      input("seed", "默认种子（0 为随机）", cfg.seed, "number", 'min="0" step="1"'),
      input("timeout", "任务超时（秒）", cfg.timeout, "number", 'min="30" max="14400" step="30"'),
    ].join("");
    const speedFields = [
      input("window_frames", "分窗帧数（0 关闭；建议 39-49）", cfg.window_frames, "number", 'min="0" max="361" step="1"'),
      input("window_overlap", "窗口重叠帧（建议 8）", cfg.window_overlap, "number", 'min="0" max="120" step="1"'),
      select("window_rope", "窗口位置编码", meta.window_rope_choices || ["global", "local"], cfg.window_rope || "global"),
      select("window_blend", "窗口融合方式", meta.window_blend_choices || ["auto", "average", "pin", "warmup"], cfg.window_blend || "auto"),
      select("pix_fmt", "像素格式", meta.pix_fmt_choices || ["yuv420p", "yuv444p"], cfg.pix_fmt || "yuv420p"),
    ].join("");
    const docs = (meta.param_docs || []).map((doc) =>
      `<div class="tela-doc"><b>${esc(doc.title)}</b><span>${esc(doc.desc)}</span></div>`).join("");
    body.innerHTML = `
      <div class="card">
        <div class="card-head"><div>
          <div class="card-title">Tela 本机引擎 · ${esc((data.workflow || {}).name || (data.workflow || {}).id || "")}</div>
          <div class="card-sub">端口 ${esc((data.port || {}).id || portId)} · 保存后业务端口自动读取新配置（无需重启）</div>
        </div>
        <label class="check-line"><input type="checkbox" data-tela-field="enabled" ${cfg.enabled === false ? "" : "checked"}> 启用 Tela</label>
        </div>
        <div class="chain-hint" style="display:flex;flex-wrap:wrap;gap:10px">
          <span class="wb-tag ${meta.exe_exists ? "ok" : "err"}">tela.exe ${meta.exe_exists ? "已找到" : "缺失"}</span>
          <span class="wb-tag ${meta.models_exists ? "ok" : "err"}">模型目录 ${meta.models_exists ? "已找到" : "缺失"}</span>
          <span class="wb-tag">单段最长 ${esc(meta.max_seconds)} 秒 · 最短 ${esc(meta.min_seconds)} 秒</span>
          <span class="wb-tag">${meta.frame_align && meta.frame_align.enabled ? "帧数 17n+5 对齐" : "帧数不对齐"}</span>
          <span class="wb-tag">已扫描 ${(meta.checkpoints || []).length} 个 Checkpoint / ${(meta.loras || []).length} 个 LoRA</span>
        </div>
      </div>
      <div class="card" id="tela-jobs-card">
        <div class="card-head"><div>
          <div class="card-title">任务队列与进度</div>
          <div class="card-sub">每 2 秒自动刷新 · 显示排队位置、运行阶段与耗时（Tela CLI 不输出逐 step 百分比）</div>
        </div><div class="chain-hint" id="tela-jobs-summary"></div>
        <button class="btn sm ghost" id="tela-jobs-log" style="margin-left:10px">运行日志</button></div>
        <div class="tela-jobs-list" id="tela-jobs-list"><div class="hint">读取任务队列…</div></div>
      </div>
      <div class="grid cols-3 settings-grid">
        ${card("模型与采样", "Checkpoint、LoRA、步数、量化与帧率", modelFields)}
        ${card("尺寸与画幅", "auto：请求画幅 + 分辨率自动算尺寸；fixed：固定尺寸按画幅方向旋转", sizeFields)}
        ${card("输入与输出限制", "参考图数量、时长帧数、音频、显存与超时", limitFields)}
      </div>
      <div class="card">
        <div class="card-head"><div>
          <div class="card-title">速度与画质</div>
          <div class="card-sub">长片分窗采样可大幅缩短长时长任务的耗时；保存后对下一个任务生效，无需重启代理</div>
        </div></div>
        <div class="grid settings-fields">${speedFields}</div>
      </div>
      <div class="card">
        <div class="card-head"><div>
          <div class="card-title">参数说明</div>
          <div class="card-sub">UPdream 请求参数 → Tela 命令的对应关系；分辨率与画幅会共同决定输出尺寸</div>
        </div></div>
        <div class="tela-doc-grid">${docs}</div>
        <div class="settings-actions">
          <button class="btn primary" id="tela-save" type="button">保存 Tela 设置</button>
          <span class="hint">参考视频/音频暂未接入；0 张参考图以 Tela 实际能力为准</span>
        </div>
      </div>`;
    const saveBtn = $("#tela-save", body);
    if (!saveBtn) return;
    saveBtn.addEventListener("click", async () => {
      const payload = JSON.parse(JSON.stringify(cfg));
      const quantNext = { ...(payload.quant || {}) };
      $$("[data-tela-field]", body).forEach((el) => {
        const key = el.dataset.telaField;
        if (key.startsWith("quant|")) {
          quantNext[key.slice(6)] = el.value;
        } else if (key.startsWith("mp|")) {
          payload.resolution_megapixels = payload.resolution_megapixels || {};
          payload.resolution_megapixels[key.slice(3)] = Number(el.value);
        } else if (el.type === "checkbox") {
          payload[key] = el.checked;
        } else if (el.type === "number") {
          payload[key] = Number(el.value);
        } else {
          payload[key] = el.value;
        }
      });
      payload.quant = quantNext;
      saveBtn.disabled = true;
      try {
        await api("/tela", { method: "POST", body: { port: portId, tela: payload } });
        toast("Tela 设置已保存", "ok");
        await renderTelaPane(body);
      } catch (err) {
        toast(err.message, "err");
        saveBtn.disabled = false;
      }
    });

    const jobsList = $("#tela-jobs-list", body);
    const jobsSummary = $("#tela-jobs-summary", body);
    const logBtn = $("#tela-jobs-log", body);
    if (logBtn) {
      logBtn.addEventListener("click", () => {
        state.consoleTarget = String(portId);
        location.hash = "#/consoles";
      });
    }
    const stageLabels = {
      queued: "排队等待 GPU", preparing: "准备参考图", loading: "加载模型",
      encoding: "编码提示词/参考图", sampling: "采样生成", rendering: "采样生成",
      decoding: "解码视频/音频", finalizing: "封装成片", done: "已完成", failed: "失败",
    };
    const fmtClock = (ts) => {
      if (!ts) return "—";
      try {
        return new Date(Number(ts) * 1000).toLocaleTimeString("zh-CN", { hour12: false });
      } catch (err) {
        return "—";
      }
    };
    const fmtElapsed = (value) => {
      const sec = Math.max(0, Math.round(Number(value) || 0));
      if (sec < 60) return sec + " 秒";
      return Math.floor(sec / 60) + " 分 " + (sec % 60) + " 秒";
    };
    const jobHtml = (job) => {
      const status = job.status === "succeeded" ? "ok"
        : (job.status === "failed" ? "fail" : (job.queue_pos > 0 ? "queued" : "running"));
      const statusText = job.status === "succeeded" ? "已完成"
        : (job.status === "failed" ? "失败"
          : (job.queue_pos > 0 ? `排队 #${job.queue_pos}` : "运行中"));
      const stage = stageLabels[job.stage] || job.stage || "等待";
      const pct = Math.max(0, Math.min(100, Number(job.progress) || 0));
      const meta = [job.size, job.frames ? `${job.frames} 帧` : "", job.ratio,
        job.duration ? `${job.duration}s` : "", job.resolution,
        job.refs ? `参考图 ${job.refs} 张` : ""].filter(Boolean).join(" · ");
      const elapsed = job.status === "running"
        ? (job.queue_pos > 0 ? `已等待 ${fmtElapsed(job.elapsed_s)}` : `已运行 ${fmtElapsed(job.elapsed_s)}`)
        : `耗时 ${fmtElapsed(job.elapsed_s)}`;
      const link = job.result_url
        ? ` · <a class="tela-job-link" href="${esc(job.result_url)}" target="_blank" rel="noopener">查看成片</a>`
        : "";
      const error = job.error ? `<div class="tela-job-error">${esc(job.error)}</div>` : "";
      return `<div class="tela-job ${status}">
        <div class="tela-job-head">
          <span class="tela-job-status ${status}">${statusText}</span>
          <span class="tela-job-id" title="${esc(job.id)}">${esc(String(job.id || "").slice(0, 16))}…</span>
          <span class="tela-job-time">${elapsed}</span>
        </div>
        <div class="tela-job-stage">${esc(stage)}${meta ? ` · ${esc(meta)}` : ""}</div>
        <div class="tela-progress"><span style="width:${pct}%"></span></div>
        <div class="tela-job-meta">提交 ${fmtClock(job.accepted_ts)}${job.started_ts ? ` · 启动 ${fmtClock(job.started_ts)}` : ""}${link}</div>
        ${error}
      </div>`;
    };
    const refreshJobs = async () => {
      if (!jobsList || !document.body.contains(jobsList)) return;
      try {
        const dataJobs = await api("/tela/jobs?port=" + encodeURIComponent(portId));
        if (!document.body.contains(jobsList)) return;
        if (!dataJobs.ok) {
          jobsSummary.innerHTML = "";
          jobsList.innerHTML = errorHtml(dataJobs.error || "读取任务队列失败");
        } else {
          const items = dataJobs.jobs || [];
          const running = items.filter((job) => job.status === "running"
            && !(job.queue_pos > 0)).length;
          const succeeded = items.filter((job) => job.status === "succeeded").length;
          const failed = items.filter((job) => job.status === "failed").length;
          jobsSummary.innerHTML = `<span class="wb-tag ok">运行 ${running}</span>`
            + `<span class="wb-tag">排队 ${Number(dataJobs.queue_count) || 0}</span>`
            + `<span class="wb-tag">完成 ${succeeded}</span>`
            + (failed ? `<span class="wb-tag err">失败 ${failed}</span>` : "");
          jobsList.innerHTML = items.length
            ? items.map(jobHtml).join("")
            : `<div class="hint">暂无 Tela 任务。提交后会显示排队位置、阶段和耗时。</div>`;
        }
      } catch (err) {
        if (document.body.contains(jobsList)) {
          jobsSummary.innerHTML = "";
          jobsList.innerHTML = errorHtml(err.message);
        }
      }
      window.setTimeout(refreshJobs, 2000);
    };
    refreshJobs();
  };

  const loadModelsPane = async (kind) => {
    const body = $("#chain-models-body", view);
    if (!body) return;
    const target = ["comfyui", "runninghub", "cli", "tela"].includes(kind) ? kind : "comfyui";
    $$("[data-model-kind]", modelsPane).forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.modelKind === target);
    });
    body.innerHTML = loadingHtml(target === "tela" ? "读取 Tela 配置…" : "读取模型库…");
    try {
      if (target === "cli") await renderCli(body);
      else if (target === "tela") await renderTelaPane(body);
      else await renderWorkflows(body, target);
      modelsPane.dataset.loaded = target;
    } catch (err) {
      body.innerHTML = errorHtml(err.message);
    }
  };

  // 参数处理页内选项：参数处理（mapping）/ 提示词优化（prompts）
  const syncParamsView = () => {
    const inParams = activeTab === "params";
    const showPrompts = inParams && paramsView === "prompts";
    if (mainEl) mainEl.hidden = !inParams || showPrompts;
    if (promptsPane) promptsPane.hidden = !showPrompts;
    const headEl = $("#chain-head", view);
    if (headEl) headEl.style.display = inParams ? "" : "none";
    const headBar = $(".chain-head-bar", view);
    if (headBar) headBar.style.display = showPrompts ? "none" : "";
    $$("[data-params-view]", view).forEach((node) => {
      node.classList.toggle("active", node.dataset.paramsView === paramsView);
    });
  };

  const switchTab = (key, options) => {
    let target = ["params", "prompts", "post", "settings", "models"].includes(key) ? key : "params";
    if (target === "prompts") {
      paramsView = "prompts";
      target = "params";
    } else if (target === "params") {
      paramsView = "mapping";
    } else if (target === "settings") {
      // 全局参数已并入 04 后处理页，作为页内选项
      target = "post";
      postView = "global";
    } else if (target === "post") {
      postView = "port";
    }
    activeTab = target;
    $$(".chain-stage[data-chain-goto]", view).forEach((node) => {
      node.classList.toggle("active", node.dataset.chainGoto === target);
    });
    if (postPane) postPane.hidden = target !== "post";
    if (modelsPane) modelsPane.hidden = target !== "models";
    syncParamsView();
    if (target === "post") {
      renderPostPane();
      syncPostView();
    }
    if (target === "params" && paramsView === "prompts" && !promptsPane.dataset.loaded) loadPromptPane("");
    if (target === "models") {
      genView = "port";
      genBackend = "";
      genDirty = false;
      genPendingWf = "";
      syncGenView();
      renderGenPortPane();
      loadGenMeta().then(() => {
        if (activeTab === "models") renderGenPortPane();
      });
    }
    if (!options || options.scroll !== false) {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  };

  const initLayout = () => {
    view.innerHTML = `
      <div class="chain-sticky" id="chain-sticky"></div>
      <div id="chain-head"></div>
      <div id="chain-main"></div>
      <div class="chain-pane" id="chain-pane-prompts" hidden>
        <div class="chain-tab-toolbar">
          <div class="chain-embed-tabs">
            <button class="chain-embed-tab" type="button" data-prompt-cat="video">视频模板</button>
            <button class="chain-embed-tab" type="button" data-prompt-cat="image">图片模板</button>
          </div>
          <span class="chain-hint">模板内容与 LLM 在这里维护；端口启用哪个模板在「参数处理」里配置</span>
        </div>
        <div id="chain-prompt-body"></div>
      </div>
      <div class="chain-pane" id="chain-pane-post" hidden>
        <div class="chain-embed-tabs chain-post-tabs">
          <button class="chain-embed-tab active" type="button" data-post-view="port">端口后处理</button>
          <button class="chain-embed-tab" type="button" data-post-view="global">全局参数</button>
        </div>
        <div id="post-port-view">
          <div class="chain-tab-toolbar">
            <label class="wb-field"><span>端口</span>
              <select id="post-port" class="wb-select wide"></select></label>
            <span class="chain-hint">后处理按端口生效，保存后新任务生效</span>
          </div>
          <div id="chain-post-body"></div>
        </div>
        <div id="post-global-view" hidden>
          <div class="chain-tab-toolbar">
            <span class="chain-hint">超分 / 插帧的全局参数与云端工作流 ID；端口用哪些项在上方「端口后处理」里配置</span>
          </div>
          <div id="chain-settings-body"></div>
        </div>
      </div>
      <div class="chain-pane" id="chain-pane-models" hidden>
        <div class="chain-embed-tabs chain-gen-tabs">
          <button class="chain-embed-tab active" type="button" data-gen-view="port">端口工作流</button>
          <button class="chain-embed-tab" type="button" data-gen-view="library">工作流库</button>
        </div>
        <div id="gen-port-view">
          <div class="chain-tab-toolbar">
            <label class="wb-field"><span>端口</span>
              <select id="gen-port" class="wb-select wide"></select></label>
            <span class="chain-hint">与端口管理同步：切换工作流会直接更新该端口配置</span>
          </div>
          <div id="gen-port-body"></div>
        </div>
        <div id="gen-library-body" hidden>
          <div class="chain-tab-toolbar">
            <div class="chain-embed-tabs">
              <button class="chain-embed-tab" type="button" data-model-kind="comfyui">ComfyUI 工作流库</button>
              <button class="chain-embed-tab" type="button" data-model-kind="runninghub">RunningHub 工作流库</button>
              <button class="chain-embed-tab" type="button" data-model-kind="cli">CLI 库</button>
            </div>
            <span class="chain-hint">全局管理：导入、扫描、修复与模型迁移；端口绑定在上方「端口工作流」里切换</span>
          </div>
          <div id="chain-models-body"></div>
        </div>
      </div>`;
    mainEl = $("#chain-main", view);
    promptsPane = $("#chain-pane-prompts", view);
    postPane = $("#chain-pane-post", view);
    modelsPane = $("#chain-pane-models", view);
    $$("[data-post-view]", postPane).forEach((btn) => btn.addEventListener("click", () => {
      postView = btn.dataset.postView === "global" ? "global" : "port";
      syncPostView();
    }));
    $$("[data-prompt-cat]", promptsPane).forEach((btn) => btn.addEventListener("click", () => {
      promptsPane.dataset.loaded = "";
      loadPromptPane(btn.dataset.promptCat);
    }));
    $$("[data-model-kind]", modelsPane).forEach((btn) => btn.addEventListener("click", () => {
      loadModelsPane(btn.dataset.modelKind);
    }));
    $$("[data-gen-view]", modelsPane).forEach((btn) => btn.addEventListener("click", () => {
      genView = btn.dataset.genView === "library" ? "library" : "port";
      syncGenView();
      if (genView === "library" && !modelsPane.dataset.loaded) {
        loadModelsPane((catalog.workflow && catalog.workflow.tela) ? "tela" : "comfyui");
      }
    }));
    const syncStickyTop = () => {
      const topbar = document.querySelector(".topbar");
      if (topbar) view.style.setProperty("--chain-sticky-top", topbar.offsetHeight + "px");
    };
    syncStickyTop();
    window.addEventListener("resize", syncStickyTop);
    switchTab("params", { scroll: false });
  };

  const jumpPort = (next, sourceSelect, keepTab) => {
    if (!next || String(next) === String(portId)) return;
    if (dirtyAny() && !confirm("当前有未保存的修改，切换端口会丢弃，继续？")) {
      if (sourceSelect) sourceSelect.value = String(portId);
      return;
    }
    if (keepTab) {
      try { sessionStorage.setItem("updream.chainPane", keepTab); } catch (err) { /* 忽略 */ }
    }
    location.hash = "#/chain/" + encodeURIComponent(next);
  };

  // 05 后处理站：端口级选择「用哪些后处理项」，方案参数在全局参数里维护
  const renderPostPane = () => {
    if (!postPane) return;
    const body = $("#chain-post-body", view);
    if (!body) return;
    const image = media() === "image";
    const port = portOf() || {};
    const upModels = (((settings || {}).models) || []).map((item) => [item.id, item.label || item.id]);
    const itpModels = ((((settings || {}).interp) || {}).templates || [])
      .filter((item) => item.id !== "off").map((item) => [item.id, item.name || item.id]);
    const upOptions = [["off", "关闭"]].concat(upModels);
    const itpOptions = [["off", "关闭"]].concat(itpModels);
    const optionHtml = (items, value) => items.map(([id, label]) =>
      `<option value="${esc(id)}" ${id === value ? "selected" : ""}>${esc(label)}</option>`).join("");
    const allParams = (settings || {}).params || {};
    const summary = (values) => Object.keys(values).slice(0, 5)
      .map((key) => key + "=" + String(values[key])).join(" · ");
    const upOn = post.upscale !== "off";
    const itpOn = post.interp !== "off";
    const portOptions = ports.map((item) =>
      `<option value="${esc(String(item.id))}" ${String(item.id) === String(portId) ? "selected" : ""}>${esc(String(item.id))} · ${esc(item.label || "")}</option>`).join("");
    const portChips = ports.map((item) => {
      const up = (item.upscale && item.upscale.template) || "off";
      const itp = (item.interp && item.interp.template) || "off";
      const on = up !== "off" || itp !== "off";
      const active = String(item.id) === String(portId);
      return `<button type="button" class="chain-port-chip ${on ? "has-ops" : ""} ${active ? "active" : ""}"
        data-post-port="${esc(String(item.id))}" title="${esc(item.label || "")} · ${on
          ? `超分 ${up} · 插帧 ${itp}` : "无后处理"}">
        <b>${esc(String(item.id))}</b><span>${on ? "超分+插帧" : "无后处理"}</span></button>`;
    }).join("");
    const portSel = $("#post-port", view);
    if (portSel) {
      portSel.innerHTML = portOptions;
      portSel.onchange = () => jumpPort(portSel.value, portSel, "post");
    }
    body.innerHTML = `
      <div class="chain-port-chips">${portChips}</div>
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">画质增强 · 超分 / 插帧</div>
            <div class="card-sub">生成完成、回传之前执行；按端口生效 · 当前 ${esc(String(portId))}${port.label ? " · " + esc(port.label) : ""}</div>
          </div>
          <div class="chain-post-tags">
            <span class="wb-tag ${upOn ? "ok" : ""}">${upOn ? "超分 · " + esc(post.upscale) : "超分关闭"}</span>
            <span class="wb-tag ${itpOn ? "ok" : ""}">${itpOn ? "插帧 · " + esc(post.interp) : "插帧关闭"}</span>
          </div>
        </div>
        ${image
          ? '<div class="chain-hint" style="margin:8px 0">图片端口不执行超分 / 插帧，本页配置仅对视频端口生效。</div>'
          : ""}
        <div class="post-grid">
          <div class="field">
            <label>超分方案</label>
            <select id="post-upscale" ${image ? "disabled" : ""}>${optionHtml(upOptions, post.upscale)}</select>
            <div class="chain-hint">${esc(summary(allParams[post.upscale] || {}) || "使用默认参数")}</div>
          </div>
          <div class="field">
            <label>插帧方案</label>
            <select id="post-interp" ${image ? "disabled" : ""}>${optionHtml(itpOptions, post.interp)}</select>
            <div class="chain-hint">${esc(summary(allParams[post.interp] || {}) || "使用默认参数")}</div>
          </div>
        </div>
        <div class="post-actions">
          <button class="btn primary" type="button" id="post-save" ${busy || !dirty.post || image ? "disabled" : ""}>${busy ? "保存中…" : "保存后处理"}</button>
          <button class="btn sm ghost" type="button" data-post-global>打开全局参数</button>
          ${dirty.post ? '<span class="wb-tag dirty">有未保存修改</span>' : '<span class="wb-tag ok">已同步</span>'}
        </div>
      </div>
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">其他后处理</div>
            <div class="card-sub">超分 / 插帧只是画质增强项；音频、字幕、修复、转码等尚未接入，接入后会按分类出现在本页</div>
          </div>
          <span class="wb-tag">暂未启用</span>
        </div>
        <div class="chain-hint">当前版本仅提供超分 / 插帧，不在此处重复配置生成参数或参数处理规则。</div>
      </div>`;
    const upSel = $("#post-upscale", body);
    if (upSel) upSel.onchange = () => {
      post.upscale = upSel.value;
      dirty.post = true;
      renderHead();
      renderPostPane();
    };
    const itpSel = $("#post-interp", body);
    if (itpSel) itpSel.onchange = () => {
      post.interp = itpSel.value;
      dirty.post = true;
      renderHead();
      renderPostPane();
    };
    const saveBtn = $("#post-save", body);
    if (saveBtn) saveBtn.onclick = savePost;
    const globalBtn = $("[data-post-global]", body);
    if (globalBtn) globalBtn.onclick = () => switchTab("settings");
    $$("[data-post-port]", body).forEach((node) => {
      node.addEventListener("click", () => jumpPort(node.dataset.postPort, node, "post"));
    });
  };

  // 03 生成页：端口工作流（默认视图）
  const GEN_KIND_LABEL = {
    local: "本地 ComfyUI", cloud: "云端 RunningHub", cli: "CLI 模型",
  };

  // 04 后处理页：端口后处理 / 全局参数 两个页内选项
  const syncPostView = () => {
    const portView = $("#post-port-view", view);
    const globalView = $("#post-global-view", view);
    if (portView) portView.hidden = postView !== "port";
    if (globalView) globalView.hidden = postView !== "global";
    $$("[data-post-view]", view).forEach((node) => {
      node.classList.toggle("active", node.dataset.postView === postView);
    });
    if (postView === "global") {
      const body = $("#chain-settings-body", view);
      if (body && !body.dataset.loaded) loadSettingsPane();
    }
  };

  const syncGenView = () => {
    const portView = $("#gen-port-view", view);
    const libView = $("#gen-library-body", view);
    if (portView) portView.hidden = genView !== "port";
    if (libView) libView.hidden = genView !== "library";
    $$("[data-gen-view]", view).forEach((node) => {
      node.classList.toggle("active", node.dataset.genView === genView);
    });
  };

  const genSelectedWorkflow = (port) => {
    const defaults = port.default_workflow || {};
    const backends = port.backends || {};
    if (backends.local && defaults.local) return `local:${defaults.local}`;
    if (backends.cloud && defaults.cloud) return `cloud:${defaults.cloud}`;
    const cliModelKey = (port.cli_model || {}).model || "";
    const telaWf = (portOptions.workflows || []).find((wf) => wf.tela
      && (String(wf.id) === String(defaults.cli || "")
        || (cliModelKey && (wf.variant === cliModelKey || String(wf.id) === cliModelKey))));
    if (backends.cli && telaWf) return `tela:${telaWf.id}`;
    if (backends.cli && cliModelKey) return `cli:${cliModelKey}`;
    if (defaults.local) return `local:${defaults.local}`;
    if (defaults.cloud) return `cloud:${defaults.cloud}`;
    if (cliModelKey) return `cli:${cliModelKey}`;
    return "";
  };

  const genKindOf = (port) => {
    const wfKind = genSelectedWorkflow(port).split(":")[0];
    const backends = port.backends || {};
    return ["local", "cloud", "cli", "tela"].includes(wfKind) ? wfKind
      : (backends.cli ? "cli" : (backends.cloud ? "cloud" : "local"));
  };

  const loadGenMeta = async () => {
    const [statusRes, cliRes] = await Promise.all([
      api("/ports/status").catch(() => ({ ports: [] })),
      api("/cli/models").catch(() => ({ registry: null })),
    ]);
    genMeta.status = {};
    (statusRes.ports || []).forEach((item) => { genMeta.status[String(item.id)] = item; });
    genMeta.cli = ((cliRes.registry || {}).models || []);
  };

  const renderGenPortPane = () => {
    const body = $("#gen-port-body", view);
    if (!body) return;
    if (!genPortId || !ports.some((item) => String(item.id) === String(genPortId))) {
      genPortId = String(portId || (ports[0] || {}).id || "");
    }
    const port = ports.find((item) => String(item.id) === String(genPortId)) || null;
    if (!port) {
      body.innerHTML = '<div class="card"><div class="empty">暂无端口，请先在端口管理新增</div></div>';
      return;
    }
    const type = port.type || "video";
    const currentWf = genSelectedWorkflow(port);
    const kind = genKindOf(port);
    const backendKind = genBackend || kind;
    const live = genMeta.status[String(port.id)] || null;
    const online = live ? !!live.online : null;
    const runningWf = (live && live.status && live.status.active_workflow) || "";
    const wfId = currentWf.split(":")[1] || "";
    const wfMeta = kind === "cli"
      ? (genMeta.cli.find((model) => model.key === wfId) || {})
      : ((portOptions.workflows || []).find((wf) => String(wf.id) === wfId) || {});
    const wfName = wfMeta.name || wfMeta.label || wfId || "未选择";
    const pendingRestart = !!(online && runningWf && wfName !== "未选择" && runningWf !== wfName);
    const pendingWf = genPendingWf || currentWf;
    const portOptionsHtml = ports.map((item) =>
      `<option value="${esc(String(item.id))}" ${String(item.id) === String(genPortId) ? "selected" : ""}>${esc(String(item.id))} · ${esc(item.label || "")}</option>`).join("");
    const upTpl = (port.upscale && port.upscale.template) || "off";
    const itpTpl = (port.interp && port.interp.template) || "off";
    const stateTag = online === null ? "状态未知" : (online
      ? (pendingRestart ? "在线 · 待重启" : "在线") : "离线");
    const kindShort = { local: "本地", cloud: "云端", cli: "CLI" };
    const portChips = ports.map((item) => {
      const kindKey = genKindOf(item);
      const active = String(item.id) === String(genPortId);
      return `<button type="button" class="chain-port-chip ${active ? "active" : ""}"
        data-gen-port-chip="${esc(String(item.id))}" title="${esc(item.label || "")} · ${esc(GEN_KIND_LABEL[kindKey] || kindKey)}">
        <b>${esc(String(item.id))}</b><span>${esc(kindShort[kindKey] || kindKey)}</span></button>`;
    }).join("");
    body.innerHTML = `
      <div class="chain-port-chips">${portChips}</div>
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">端口工作流</div>
            <div class="card-sub">与端口管理同步：在这里切换工作流会直接更新该端口配置</div>
          </div>
          <span class="wb-tag ${online === null ? "" : (online ? (pendingRestart ? "dirty" : "ok") : "")}">${esc(stateTag)}</span>
        </div>
        <div class="gen-grid">
          <div class="field">
            <label>当前端口</label>
            <div class="gen-value">${esc(String(port.id))} · ${esc(port.label || "")}</div>
            <div class="chain-hint">切换端口用上方工具栏或胶囊</div>
          </div>
          <div class="field">
            <label>类型 / 后端</label>
            <div class="gen-value">${type === "image" ? "图片" : "视频"} · ${esc(GEN_KIND_LABEL[backendKind] || backendKind)}</div>
            <div class="chain-hint">${backendKind === kind
              ? `协议：${esc(port.protocol || "—")}`
              : `端口当前为 ${esc(GEN_KIND_LABEL[kind] || kind)}，应用后切换`}</div>
          </div>
          <div class="field">
            <label>后端切换</label>
            <div class="gen-backend-row">
              ${[["local", "本地", "本机 ComfyUI"], ["cloud", "云端", "云端 RunningHub"],
                 ["cli", "CLI", "本机 CLI 模型"]]
                .map(([key, label, title]) => `<button type="button" class="port-be ${backendKind === key ? "on" : ""}"
                  data-gen-backend="${key}" title="${title}">${label}</button>`).join("")}
            </div>
            <div class="chain-hint">与端口管理一致；切换后端后从下方选择工作流</div>
          </div>
          <div class="field">
            <label>UPdream 模型</label>
            <div class="gen-value">${esc(port.updream_model || "跟随")}</div>
            <div class="chain-hint">跟随媒体级模型映射</div>
          </div>
        </div>
        <div class="field" style="margin-top:14px">
          <label>生成工作流</label>
          <select id="gen-workflow">${buildWorkflowOptions(portOptions, genMeta.cli, type, pendingWf, backendKind)}</select>
          <div class="chain-hint">${backendKind !== kind
            ? `已切换后端，请选择 ${esc(GEN_KIND_LABEL[backendKind] || backendKind)} 的工作流`
            : `当前：${esc(wfName)}${pendingRestart
              ? " · 运行中的端口仍在使用旧工作流，保存后需重启端口" : ""}`}</div>
        </div>
        <div class="post-actions">
          <button class="btn primary" type="button" id="gen-save" ${genBusy || !genDirty || !genPendingWf ? "disabled" : ""}>${genBusy ? "保存中…" : "应用工作流"}</button>
          <button class="btn sm ghost" type="button" data-gen-library-jump>前往工作流库管理</button>
          ${genDirty ? '<span class="wb-tag dirty">有未保存修改</span>' : '<span class="wb-tag ok">已同步</span>'}
          ${pendingRestart ? '<span class="wb-tag dirty">需重启端口</span>' : ""}
        </div>
      </div>
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">当前端口信息</div>
            <div class="card-sub">只读；修改类型、名称、后端或超分 / 插帧请到端口管理</div>
          </div>
          <button class="btn sm ghost" type="button" data-gen-port-jump>打开端口管理</button>
        </div>
        <div class="gen-grid">
          <div class="field"><label>端口名称</label><div class="gen-value">${esc(port.label || `端口 ${port.id}`)}</div></div>
          <div class="field"><label>运行中工作流</label><div class="gen-value">${esc(runningWf || "—")}</div></div>
          <div class="field"><label>超分 / 插帧</label><div class="gen-value">${esc(upTpl)} / ${esc(itpTpl)}</div></div>
        </div>
      </div>`;
    const portSel = $("#gen-port", view);
    if (portSel) {
      portSel.innerHTML = portOptionsHtml;
      portSel.onchange = () => {
        genPortId = portSel.value;
        genBackend = "";
        genPendingWf = "";
        genDirty = false;
        renderGenPortPane();
      };
    }
    $$("[data-gen-backend]", body).forEach((node) => {
      node.addEventListener("click", () => {
        if (node.dataset.genBackend === backendKind) return;
        genBackend = node.dataset.genBackend;
        genPendingWf = "";
        genDirty = genBackend !== kind;
        renderGenPortPane();
      });
    });
    const wfSel = $("#gen-workflow", body);
    if (wfSel) wfSel.onchange = () => {
      genPendingWf = wfSel.value;
      genDirty = genPendingWf !== currentWf;
      renderGenPortPane();
    };
    const saveBtn = $("#gen-save", body);
    if (saveBtn) saveBtn.onclick = () => saveGenWorkflow(port);
    const libBtn = $("[data-gen-library-jump]", body);
    if (libBtn) libBtn.onclick = () => {
      const libKind = backendKind === "local" ? "comfyui"
        : (backendKind === "cloud" ? "runninghub" : (backendKind === "cli" ? "cli" : "tela"));
      genView = "library";
      syncGenView();
      loadModelsPane(libKind);
    };
    const portJump = $("[data-gen-port-jump]", body);
    if (portJump) portJump.onclick = () => { location.hash = "#/ports"; };
    $$("[data-gen-port-chip]", body).forEach((node) => {
      node.addEventListener("click", () => {
        if (node.dataset.genPortChip === String(genPortId)) return;
        genPortId = node.dataset.genPortChip;
        genBackend = "";
        genPendingWf = "";
        genDirty = false;
        renderGenPortPane();
      });
    });
  };

  const saveGenWorkflow = async (port) => {
    if (genBusy) return;
    const value = genPendingWf || genSelectedWorkflow(port);
    if (!value) {
      toast("请选择工作流或 CLI 模型", "err");
      return;
    }
    const separator = value.indexOf(":");
    const kind = value.slice(0, separator);
    const wfId = value.slice(separator + 1);
    const telaWf = kind === "tela"
      ? (portOptions.workflows || []).find((wf) => String(wf.id) === wfId && wf.tela)
      : null;
    if (kind === "tela" && !telaWf) {
      toast("Tela 工作流不存在或未配置", "err");
      return;
    }
    const payload = {
      ...clone(port),
      id: String(port.id),
      backends: {
        ...(port.backends || {}),
        local: kind === "local",
        cloud: kind === "cloud",
        cli: kind === "cli" || kind === "tela",
      },
      default_workflow: {
        ...(port.default_workflow || {}),
        local: kind === "local" ? wfId : "",
        cloud: kind === "cloud" ? wfId : "",
        cli: kind === "tela" ? wfId : "",
      },
      cli_model: {
        ...(port.cli_model || {}),
        type: port.type || "video",
        model: kind === "tela" ? (telaWf.variant || telaWf.id || wfId)
          : (kind === "cli" ? wfId : ""),
      },
    };
    genBusy = true;
    renderGenPortPane();
    try {
      await api("/ports", { method: "POST", body: payload });
      toast("端口工作流已更新", "ok");
      genBusy = false;
      genBackend = "";
      genDirty = false;
      genPendingWf = "";
      await refresh();
      switchTab("models", { scroll: false });
    } catch (err) {
      genBusy = false;
      toast(err.message, "err");
      renderGenPortPane();
    }
  };

  // 端口后处理配置的唯一落库入口（参数链路保存与后处理站保存共用）
  const persistPost = async () => {
    const cfg = portOf() || {};
    await api("/ports", { method: "POST", body: {
      ...clone(cfg),
      id: String(portId),
      upscale: { ...(cfg.upscale || {}), template: post.upscale,
        backend: (cfg.upscale || {}).backend || "" },
      interp: { ...(cfg.interp || {}), template: post.interp,
        backend: (cfg.interp || {}).backend || "" },
    } });
    dirty.post = false;
  };

  const savePost = async () => {
    if (busy || !dirty.post) return;
    busy = true;
    renderPostPane();
    try {
      await persistPost();
      toast("后处理配置已保存", "ok");
      busy = false;
      await refresh();
      switchTab("post", { scroll: false });
    } catch (err) {
      busy = false;
      toast(err.message, "err");
      renderPostPane();
    }
  };

  const renderHead = () => {
    const headEl = $("#chain-head", view);
    if (!headEl) return;
    const model = modelOf(modelKey) || {};
    const modeText = isCli() ? "CLI"
      : (catalog.mode === "comfy_local" ? "本地 ComfyUI" : "云端 RunningHub");
    const currentOps = pipelineOpsInfo(portId);
    const portOptions = ports.map((item) => {
      const info = pipelineOpsInfo(item.id);
      const suffix = info.slots ? ` · 参数处理 ${info.slots} 项` : " · 无处理";
      return `<option value="${esc(String(item.id))}" ${String(item.id) === String(portId) ? "selected" : ""}>${esc(String(item.id))} · ${esc(item.label || "")}${esc(suffix)}</option>`;
    }).join("");
    const portChips = ports.map((item) => {
      const info = pipelineOpsInfo(item.id);
      const active = String(item.id) === String(portId);
      const title = `${item.label || `端口 ${item.id}`} · ${info.slots
        ? `已配置 ${info.slots} 个参数处理槽位、${info.ops} 个动作` : "尚未配置参数处理"}`;
      return `<button type="button" class="chain-port-chip ${info.slots ? "has-ops" : ""} ${active ? "active" : ""}"
        data-port-jump="${esc(String(item.id))}" title="${esc(title)}">
        <b>${esc(String(item.id))}</b><span>${info.slots ? `处理 ${info.slots} 项` : "无处理"}</span></button>`;
    }).join("");
    const stickyEl = $("#chain-sticky", view);
    if (stickyEl) stickyEl.innerHTML = stageStripHtml();
    headEl.innerHTML = `
      <div class="chain-embed-tabs chain-subtabs">
        <button type="button" class="chain-embed-tab ${paramsView === "mapping" ? "active" : ""}" data-params-view="mapping">参数处理</button>
        <button type="button" class="chain-embed-tab ${paramsView === "prompts" ? "active" : ""}" data-params-view="prompts">提示词优化</button>
      </div>
      <div class="wb-bar chain-head-bar"${paramsView === "prompts" ? ' style="display:none"' : ""}>
        <div class="wb-bar-main">
          <label class="wb-field"><span>端口</span>
            <select id="chain-port" class="wb-select wide">${portOptions}</select></label>
          <span class="wb-tag">${media() === "image" ? "图片" : "视频"}</span>
          <span class="wb-tag">${esc(modeText)}</span>
          <span class="wb-sep"></span>
          <div class="wb-ctx-name">
            <b>${esc(model.label || "未标注模型")} · 模型级映射</b>
            <em>同模型端口共用，改这里会影响其它端口</em>
          </div>
          <span class="wb-sep"></span>
          <label class="chain-switch" title="关闭后该端口跳过参数处理，直接按原值构建">
            <span>参数处理</span>
            <input type="checkbox" id="chain-enabled" ${runtimeEnabled() ? "checked" : ""}>
            <span class="chain-switch-track"></span>
            <b>${runtimeEnabled() ? "开" : "关"}</b>
          </label>
          <span class="wb-tag ${currentOps.slots ? "ok" : ""}" title="${currentOps.slots
            ? `当前端口工作流已配置 ${currentOps.slots} 个参数处理槽位、共 ${currentOps.ops} 个动作`
            : "当前端口工作流没有参数处理动作，可在下方卡片添加"}">${currentOps.slots
            ? `已配置 ${currentOps.slots} 项处理 · ${currentOps.ops} 个动作` : "未配置参数处理"}</span>
          <label class="wb-field"><span>筛选</span>
            <select id="chain-filter" class="wb-select">
              ${CHAIN_FILTERS.map(([value, label]) =>
                `<option value="${value}" ${filter === value ? "selected" : ""}>${label}</option>`).join("")}
            </select></label>
        </div>
        <div class="wb-bar-actions">
          ${dirtyAny() ? '<span class="wb-tag dirty">有未保存修改</span>' : '<span class="wb-tag ok">已同步</span>'}
          <button class="btn primary sm" id="chain-save" type="button" ${busy ? "disabled" : ""}>${busy ? "保存中…" : "保存"}</button>
        </div>
      </div>
      ${ports.length > 1 ? `<div class="chain-port-chips">${portChips}</div>` : ""}`;
    const portSelect = $("#chain-port", headEl);
    if (portSelect) {
      portSelect.addEventListener("change", () => jumpPort(portSelect.value, portSelect));
    }
    $$("[data-port-jump]", headEl).forEach((node) => {
      node.addEventListener("click", () => jumpPort(node.dataset.portJump));
    });
    $$("[data-params-view]", headEl).forEach((node) => {
      node.addEventListener("click", () => {
        switchTab(node.dataset.paramsView === "prompts" ? "prompts" : "params", { scroll: false });
      });
    });
  };

  const draw = () => {
    if (!catalog) return;
    const model = modelOf(modelKey) || {};
    const issueList = issues();
    const list = filtered();
    const linked = slots().filter((slot) => modelMapping[slot.key]).length;
    const withOps = slots().filter((slot) => activeOpsOf(slot.key).length).length;
    const mapped = slots().filter((slot) => bindings[slot.key]).length;
    const pipeline = boundPipeline();

    renderHead();
    mainEl.innerHTML = `
      <div class="wb-meta chain-meta">
          ${wbStat(slots().length, "个参数项")}
          ${wbStat(linked, "已接模型参数", linked ? "ok" : "")}
          ${wbStat(withOps, "有处理动作", withOps ? "ok" : "")}
          ${wbStat(mapped, "已映射目标", mapped ? "ok" : "")}
          ${issueList.length ? wbStat(issueList.length, "个问题", "err") : wbStat(0, "问题", "ok")}
          <span class="wb-sep"></span>
          <span class="wb-note">显示 ${list.length}/${slots().length} 行 · 筛选：${esc((CHAIN_FILTERS.find(([value]) => value === filter) || ["", "全部"])[1])} · ${pipeline
            ? `处理规则存放于端口专属配置${(pipelinesDoc.bindings && Object.values(pipelinesDoc.bindings).filter((id) => id === pipeline.id).length > 1) ? "（当前与他端口共用，保存时自动分叉）" : ""}`
            : "该端口还没有处理配置，保存时自动创建"}</span>
      </div>
      ${issueList.length ? `<div class="chain-issues">${issueList.slice(0, 4).map((item) =>
        `<button class="chain-issue ${item.level}" type="button" data-jump-slot="${esc(item.slot)}">${esc(item.text)}</button>`).join("")}
        ${issueList.length > 4 ? `<span class="chain-hint">还有 ${issueList.length - 4} 条…</span>` : ""}</div>` : ""}
      <div class="chain-cards">
        ${list.map(rowHtml).join("") || `<div class="chain-empty">${filter === "ops"
          ? "当前端口工作流还没有启用的参数处理动作；可在上方把筛选切到「本端口相关」查看全部参数项"
          : "没有符合筛选条件的参数项"}</div>`}
      </div>`;
    renderPostPane();
    bind();
  };

  const saveRules = async () => {
    const pipeline = boundPipeline();
    const usedBy = Object.values(pipelinesDoc.bindings || {}).filter((id) => id === (pipeline && pipeline.id)).length;
    const steps = clone((pipeline && pipeline.steps) || []);
    let step = steps.find((item) => item.type === "process.param_rules");
    if (step) {
      step.params = { ...(step.params || {}), rules };
    } else {
      step = { id: "param-rules", name: "参数处理", type: "process.param_rules",
        kind: "processor", enabled: true, when: {}, on_error: "fallback",
        params: { rules } };
      const at = Math.min(1, steps.length);
      steps.splice(at, 0, step);
    }
    if (!steps.length) {
      steps.push(
        { id: "ingest", name: "入参解析", type: "ingest.request", kind: "adapter",
          enabled: true, when: {}, on_error: "abort", params: {} },
        step,
        { id: "model", name: "选择模型", type: "route.model", kind: "adapter",
          enabled: true, when: {}, on_error: "fallback", params: {} },
      );
    }
    const needFork = !pipeline || pipeline.builtin || usedBy > 1;
    const targetId = needFork ? "port_" + portId + "_v1" : pipeline.id;
    await api("/pipelines/save", { method: "POST", body: {
      id: targetId,
      name: needFork ? "端口 " + portId + " 参数处理" : (pipeline.name || targetId),
      description: (pipeline && pipeline.description) || "",
      builtin: false,
      steps,
    } });
    if (needFork) {
      await api("/pipelines/bind", { method: "POST", body: { port: portId, pipeline: targetId } });
    }
  };

  const save = async () => {
    if (busy || !dirtyAny()) return;
    busy = true;
    draw();
    try {
      if (dirty.model) {
        await api("/updream/models", { method: "POST", body: { model: modelKey, mapping: modelMapping } });
      }
      if (dirty.out) {
        const body = isCli()
          ? { cli_mapping: mappingCompileCliBindings(bindings, cleared) }
          : { mapping: mappingCompileBindings(bindings, catalog.port_mapping || {}) };
        await api("/mapping/port/" + encodeURIComponent(portId), { method: "POST", body });
      }
      if (dirty.rules) {
        await saveRules();
      }
      if (dirty.post) {
        await persistPost();
      }
      toast("参数链路已保存", "ok");
      busy = false;
      await refresh();
    } catch (err) {
      busy = false;
      toast(err.message, "err");
      draw();
    }
  };

  const toggleEnabled = async () => {
    const all = ports.map((item) => String(item.id));
    const enabled = new Set(runtime.ports && runtime.ports.length ? runtime.ports.map(String) : all);
    if (enabled.has(String(portId))) enabled.delete(String(portId));
    else enabled.add(String(portId));
    const portsList = enabled.size === all.length ? [] : Array.from(enabled);
    try {
      const res = await api("/pipelines/runtime", { method: "POST", body: {
        mode: "active", backends: ["cloud", "local"], ports: portsList,
      } });
      runtime = res.runtime || runtime;
      toast(runtimeEnabled() ? "已启用该端口的参数处理" : "已关闭该端口的参数处理", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
    draw();
  };

  const setBinding = (key, value) => {
    const slot = slots().find((item) => item.key === key);
    if (!slot) return;
    if (!value) {
      delete bindings[key];
      cleared.add(key);
      dirty.out = true;
      return;
    }
    if (isCli()) {
      bindings[key] = { kind: "cli", param: value };
      cleared.delete(key);
      dirty.out = true;
      return;
    }
    const [nodeId, fieldName] = value.split("|");
    if (slot.type === "size") {
      bindings[key] = { kind: "pair", node: String(nodeId),
        widthField: "width", heightField: "height" };
    } else if (slot.type === "node") {
      bindings[key] = { kind: "single", node: String(nodeId), field: "" };
    } else {
      bindings[key] = { kind: "single", node: String(nodeId), field: fieldName || "" };
    }
    cleared.delete(key);
    dirty.out = true;
  };

  const bind = () => {

    const filterSelect = $("#chain-filter", view);
    if (filterSelect) filterSelect.addEventListener("change", () => {
      filter = filterSelect.value;
      draw();
    });
    const enabledBox = $("#chain-enabled", view);
    if (enabledBox) enabledBox.addEventListener("change", toggleEnabled);
    const saveBtn = $("#chain-save", view);
    if (saveBtn) saveBtn.addEventListener("click", save);
    $$("[data-jump-slot]", view).forEach((node) => node.addEventListener("click", () => {
      openSlot = node.dataset.jumpSlot;
      filter = "all";
      draw();
      const row = view.querySelector('[data-chain-row="' + CSS.escape(openSlot) + '"]');
      if (row) row.scrollIntoView({ block: "center", behavior: "smooth" });
    }));
    $$("[data-chain-goto]", view).forEach((node) => node.addEventListener("click", (event) => {
      event.preventDefault();
      switchTab(node.dataset.chainGoto);
    }));
    $$("[data-model-param]", view).forEach((select) => {
      select.addEventListener("change", () => {
        const key = select.dataset.modelParam;
        const value = select.value;
        if (value) {
          Object.keys(modelMapping).forEach((slotKey) => {
            if (slotKey !== key && modelMapping[slotKey] === value) delete modelMapping[slotKey];
          });
          modelMapping[key] = value;
        } else {
          delete modelMapping[key];
        }
        dirty.model = true;
        draw();
      });
    });
    $$("[data-target]", view).forEach((select) => {
      select.addEventListener("change", () => {
        setBinding(select.dataset.target, select.value);
        draw();
      });
    });
    $$("[data-chain-open]", view).forEach((node) => {
      node.addEventListener("click", (event) => {
        event.stopPropagation();
        const key = node.dataset.chainOpen;
        openSlot = openSlot === key ? "" : key;
        draw();
      });
    });
    $$("[data-add-op]", view).forEach((node) => {
      node.addEventListener("click", () => {
        const key = node.dataset.opSlot;
        const def = opDef(key, node.dataset.addOp);
        if (!def) return;
        const rule = ensureRule(key);
        const params = {};
        (def.params || []).forEach((param) => { params[param.key] = ""; });
        rule.ops.push({ op: def.id, enabled: true, params });
        dirty.rules = true;
        openSlot = key;
        draw();
      });
    });
    $$("[data-op-param]", view).forEach((node) => {
      node.addEventListener("change", () => {
        const rule = ruleOf(node.dataset.opSlot);
        const op = rule && rule.ops[Number(node.dataset.opIndex)];
        if (!op) return;
        op.params = op.params || {};
        if (node.value === "") delete op.params[node.dataset.opParam];
        else op.params[node.dataset.opParam] = node.value;
        dirty.rules = true;
        draw();
      });
    });
    const moveOp = (key, index, delta) => {
      const rule = ruleOf(key);
      if (!rule) return;
      const target = index + delta;
      if (target < 0 || target >= rule.ops.length) return;
      const [op] = rule.ops.splice(index, 1);
      rule.ops.splice(target, 0, op);
      dirty.rules = true;
      draw();
    };
    $$("[data-op-up]", view).forEach((node) => node.addEventListener("click", () => {
      moveOp(node.dataset.opSlot, Number(node.dataset.opUp), -1);
    }));
    $$("[data-op-down]", view).forEach((node) => node.addEventListener("click", () => {
      moveOp(node.dataset.opSlot, Number(node.dataset.opDown), 1);
    }));
    $$("[data-op-toggle]", view).forEach((node) => node.addEventListener("click", () => {
      const rule = ruleOf(node.dataset.opSlot);
      const op = rule && rule.ops[Number(node.dataset.opToggle)];
      if (!op) return;
      op.enabled = op.enabled === false;
      dirty.rules = true;
      draw();
    }));
    $$("[data-op-del]", view).forEach((node) => node.addEventListener("click", () => {
      const key = node.dataset.opSlot;
      const rule = ruleOf(key);
      if (!rule) return;
      rule.ops.splice(Number(node.dataset.opDel), 1);
      if (!rule.ops.length) rules = rules.filter((item) => item !== rule);
      dirty.rules = true;
      draw();
    }));
    $$("[data-list-node]", view).forEach((node) => {
      node.addEventListener("change", () => {
        const key = node.dataset.listSlot;
        const current = ((bindings[key] || {}).nodes || []).map(String);
        const id = String(node.dataset.listNode);
        if (node.checked) {
          if (current.indexOf(id) < 0) current.push(id);
        } else {
          const at = current.indexOf(id);
          if (at >= 0) current.splice(at, 1);
        }
        if (current.length) bindings[key] = { kind: "list", nodes: current };
        else delete bindings[key];
        cleared.delete(key);
        dirty.out = true;
        draw();
      });
    });
    const moveList = (key, index, delta) => {
      const binding = bindings[key];
      if (!binding || !Array.isArray(binding.nodes)) return;
      const target = index + delta;
      if (target < 0 || target >= binding.nodes.length) return;
      const list = [...binding.nodes];
      [list[index], list[target]] = [list[target], list[index]];
      bindings[key] = { kind: "list", nodes: list };
      dirty.out = true;
      draw();
    };
    $$("[data-list-up]", view).forEach((node) => node.addEventListener("click", () => {
      moveList(node.dataset.listSlot, Number(node.dataset.listUp), -1);
    }));
    $$("[data-list-down]", view).forEach((node) => node.addEventListener("click", () => {
      moveList(node.dataset.listSlot, Number(node.dataset.listDown), 1);
    }));
    $$("[data-list-del]", view).forEach((node) => node.addEventListener("click", () => {
      const key = node.dataset.listSlot;
      const binding = bindings[key];
      if (!binding || !Array.isArray(binding.nodes)) return;
      const list = binding.nodes.filter((_, index) => index !== Number(node.dataset.listDel));
      if (list.length) bindings[key] = { kind: "list", nodes: list };
      else delete bindings[key];
      dirty.out = true;
      draw();
    }));
  };

  try {
    await loadDocs();
    if (!portId || !portOf()) portId = String((ports[0] || {}).id || "");
    await loadCatalog();
    initLayout();
    draw();
    let paneIntent = "";
    try { paneIntent = sessionStorage.getItem("updream.chainPane") || ""; } catch (err) { paneIntent = ""; }
    if (paneIntent) {
      try { sessionStorage.removeItem("updream.chainPane"); } catch (err) { /* 忽略 */ }
      switchTab(paneIntent);
    }
  } catch (err) {
    view.innerHTML = errorHtml(err.message);
  }
}
