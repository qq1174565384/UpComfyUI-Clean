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
  loading: {},
};

const ROUTES = {
  bases: {
    title: "运行状态",
    sub: "ComfyUI、LLM 与 RunningHub 的运行状态与配置；所有校验和生成都依赖这里",
  },
  longvideo: {
    title: "长视频",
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
    sub: "生成资源与配置的导入导出：工作流、端口、提示词模板、CLI；先预览，再执行",
  },
  ports: {
    title: "端口管理",
    sub: "端口、提示词优化模板、超分与插帧统一在这里配置；端口决定协议与任务类型",
  },
  prompts: {
    title: "提示词模板",
    sub: "长视频拆段、视频提示词优化、图片提示词优化三类模板",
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
  consoles: {
    title: "控制台",
    sub: "查看 ComfyUI 与各业务端口的实时运行日志",
  },
};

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

function backendBadges(backends) {
  const out = [];
  if (backends && backends.local) out.push(badge("本地", "local"));
  if (backends && backends.cloud) out.push(badge("云端", "cloud"));
  if (backends && backends.cli) out.push(badge("CLI", "cli"));
  return out.join(" ") || badge("未启用", "off");
}

function onlineDot(online) {
  return `<span class="dot ${online ? "ok" : "err"}"></span>`;
}

function optionsHtml(items, selected, placeholder) {
  const rows = [`<option value="">${esc(placeholder || "请选择")}</option>`];
  for (const item of items || []) {
    rows.push(`<option value="${esc(item.id)}" ${String(item.id) === String(selected || "") ? "selected" : ""}>${esc(item.name || item.id)}</option>`);
  }
  return rows.join("");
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

function downloadText(text, filename) {
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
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

function currentRoute() {
  const raw = (location.hash || "#bases").replace(/^#\/?/, "");
  const route = raw.split("?")[0].replace(/\/+$/, "") || "bases";
  return ROUTES[route] ? route : "bases";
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
  let route = currentRoute();
  if (route === "prompts") {
    state.portsTab = "templates";
    location.replace("#/ports");
    return;
  }
  if (route === "settings") {
    state.portsTab = "upscale";
    location.replace("#/ports");
    return;
  }
  state.route = route;
  const meta = ROUTES[route];
  $("#page-title").textContent = meta.title;
  $("#page-sub").textContent = meta.sub;
  $$(".nav-item").forEach((node) => {
    node.classList.toggle("active", node.dataset.route === route);
  });
  const envRoutes = ["bases", "workflows", "rh-workflows", "cli", "ports", "backup",
    "help", "diagnostics", "consoles"];
  const envGroup = $("#nav-group-env");
  const envSub = $("#nav-sub-env");
  const inEnv = envRoutes.includes(route);
  if (envGroup) envGroup.classList.toggle("active", inEnv);
  if (inEnv && envSub && envSub.classList.contains("collapsed")) {
    envSub.classList.remove("collapsed");
    if (envGroup) envGroup.classList.remove("collapsed");
    localStorage.setItem("navEnvCollapsed", "0");
  }
  const view = $("#view");
  view.innerHTML = loadingHtml();
  try {
    if (route === "bases") await renderBases(view);
    else if (route === "longvideo") await renderLongVideo(view);
    else if (route === "workflows") await renderWorkflows(view, "comfyui");
    else if (route === "rh-workflows") await renderWorkflows(view, "runninghub");
    else if (route === "cli") await renderCli(view);
    else if (route === "backup") await renderBackup(view);
    else if (route === "ports") await renderPorts(view);
    else if (route === "help") renderHelp(view);
    else if (route === "diagnostics") await renderDiagnostics(view);
    else if (route === "consoles") await renderConsoles(view);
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
  if (location.hash === target) {
    if (btn.dataset.route === "ports") {
      state.portsTab = "ports";
      renderPorts($("#view"));
    }
    return;
  }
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

function portTemplateOptions(kind, media) {
  const items = (state.ports && state.ports.options && state.ports.options.templates &&
    state.ports.options.templates[kind]) || [];
  return items.filter((item) => !media || item.media === "both" || item.media === media);
}

/* ---------------- 端口管理（端口 / 提示词优化模板 / 超分插帧） ---------------- */

const PORTS_TABS = [
  ["ports", "端口"],
  ["templates", "提示词优化模板"],
  ["upscale", "超分 / 插帧"],
];

const PROMPT_CATS = [
  ["video", "视频模板"],
  ["image", "图片模板"],
  ["long", "长视频模板"],
];

let portsPanelSeq = 0;

async function renderPorts(view) {
  const tab = PORTS_TABS.some(([key]) => key === state.portsTab) ? state.portsTab : "ports";
  state.portsTab = tab;
  view.innerHTML = `
    <div class="tpl-shell">
      <div class="tabs">
        ${PORTS_TABS.map(([key, label]) =>
          `<button class="tab ${key === tab ? "active" : ""}" data-ports-tab="${key}">${label}</button>`).join("")}
      </div>
      <div id="ports-panel" style="margin-top:14px">${loadingHtml()}</div>
    </div>`;
  $$("[data-ports-tab]", view).forEach((node) => node.addEventListener("click", () => {
    if (node.dataset.portsTab === state.portsTab) return;
    state.portsTab = node.dataset.portsTab;
    renderPortsPanel(view);
  }));
  await renderPortsPanel(view);
}

// 只切换面板内容，不重建标签栏；保留滚动位置与面板高度，避免闪烁和跳回顶部
async function renderPortsPanel(view) {
  const panel = $("#ports-panel", view);
  if (!panel) return;
  const tab = state.portsTab;
  const seq = ++portsPanelSeq;
  $$("[data-ports-tab]", view).forEach((node) =>
    node.classList.toggle("active", node.dataset.portsTab === tab));
  const scrollY = window.scrollY;
  const prevHeight = panel.offsetHeight;
  if (prevHeight) panel.style.minHeight = prevHeight + "px";
  try {
    if (tab === "ports") {
      await renderPortsBody(panel);
    } else if (tab === "templates") {
      if (!PROMPT_CATS.some(([key]) => key === state.promptCategory)) {
        state.promptCategory = "video";
      }
      state.promptTemplateId = state.promptTemplateId || "";
      // 先取齐数据再替换面板，避免加载过程中旧内容被清空造成闪烁
      let prefetched = null;
      try {
        const [info, endpoints, tplData] = await Promise.all([
          api("/settings/llm"),
          loadLlmEndpoints().catch(() => []),
          api("/templates"),
        ]);
        prefetched = { info, endpoints, data: tplData };
      } catch (err) {
        prefetched = { info: null, endpoints: [], error: err.message };
      }
      if (seq !== portsPanelSeq) return;
      panel.innerHTML = `
        ${sectionHead("提示词优化 LLM", "提示词优化与长视频拆段共用这个 LLM，与运行环境 LLM 完全独立；端点列表共用，模型与参数分别保存。")}
        <div id="ports-tpl-llm"></div>
        <div id="ports-tpl-body"></div>`;
      await Promise.all([
        renderPromptLlmPanel($("#ports-tpl-llm", panel), prefetched),
        renderTemplates($("#ports-tpl-body", panel), true, { data: prefetched.data }),
      ]);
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

async function renderPortsBody(view) {
  const data = await api("/ports");
  state.ports = data;
  try {
    state.cliRegistry = (await api("/cli/models")).registry;
  } catch (err) {
    state.cliRegistry = null;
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

  const workflowOptions = (type, current) => {
    const parts = ['<option value="">请选择工作流 / CLI</option>'];
    const seen = new Set();
    const groups = [
      ["local", "本地 ComfyUI", "comfyui", "本地"],
      ["cloud", "云端 RunningHub", "runninghub", "云端"],
    ];
    for (const [kind, groupLabel, backend, tag] of groups) {
      const items = (options.workflows || []).filter(
        (wf) => wf.backend === backend && wf.type === type);
      if (!items.length) continue;
      parts.push(`<optgroup label="${groupLabel}">${items.map((wf) => {
        const value = `${kind}:${wf.id}`;
        seen.add(value);
        return `<option value="${esc(value)}" data-wf-type="${esc(type)}" ${value === current ? "selected" : ""}>【${tag}】${esc(wf.name || wf.id)}</option>`;
      }).join("")}</optgroup>`);
    }
    const cliModels = ((state.cliRegistry || {}).models || []).filter(
      (model) => model.type === type && model.usable === true && model.enabled !== false);
    if (cliModels.length) {
      parts.push(`<optgroup label="CLI 模型">${cliModels.map((model) => {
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
      const backend = kind === "local" ? "comfyui" : (kind === "cloud" ? "runninghub" : "");
      const valid = kind === "cli"
        ? ((state.cliRegistry || {}).models || []).some((model) =>
          model.key === workflowId && model.type === type && model.usable === true)
        : (options.workflows || []).some((wf) =>
          String(wf.id) === workflowId && wf.type === type && wf.backend === backend);
      if (valid) {
        parts.push(`<option value="${esc(current)}" data-wf-type="${esc(type)}" selected>当前配置（${esc(current)}）</option>`);
      }
    }
    return parts.join("");
  };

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
    if (backends.cli && port.cli_model && port.cli_model.model) return `cli:${port.cli_model.model}`;
    if (defaults.local) return `local:${defaults.local}`;
    if (defaults.cloud) return `cloud:${defaults.cloud}`;
    if (port.cli_model && port.cli_model.model) return `cli:${port.cli_model.model}`;
    return "";
  };
  const optionalTemplateOptions = (field, type, current, scopeLabel) => {
    const items = templatesFor(field, type, false);
    const preferred = field === "upscale" ? "rtx" : "rtx_2x";
    const ids = items.map((tpl) => tpl.id);
    let value = ids.includes(current) ? current
      : (ids.includes(preferred) ? preferred : (ids[0] || ""));
    return items.map((tpl) => {
      const raw = tpl.name || tpl.id;
      const short = /^RTX/i.test(raw) ? "RTX" : raw;
      const label = field === "interp" ? short.replace(/\s*插帧\s*$/, "") : short;
      const suffix = scopeLabel ? `（${scopeLabel}）` : "";
      return `<option value="${esc(tpl.id)}" ${tpl.id === value ? "selected" : ""}>${esc(label + suffix)}</option>`;
    }).join("");
  };

  const rowHtml = (port, isNew) => {
    const type = port.type || "video";
    const promptOn = !!(port.enhancer && port.enhancer.enabled);
    const promptTpl = (port.enhancer && port.enhancer.template) || "";
    const longOn = !!(port.long_video && port.long_video.enabled);
    const upTpl = (port.upscale && port.upscale.template) || "off";
    const interpTpl = (port.interp && port.interp.template) || "off";
    const upOn = upTpl !== "off";
    const interpOn = interpTpl !== "off";
    const upAvailable = templatesFor("upscale", type, false).length > 0;
    const interpAvailable = templatesFor("interp", type, false).length > 0;
    const backends = port.backends || {};
    const scopeLabel = backends.local && backends.cloud ? "本地/云端"
      : (backends.cloud ? "云端" : (backends.local ? "本地" : ""));
    return `<tr data-port-row data-original-id="${isNew ? "" : esc(port.id)}">
      <td class="port-drag-cell">${isNew ? "" : `<span class="port-drag" draggable="true" title="拖动调整顺序">⠿</span>`}</td>
      <td>
        <div class="port-inline">
          <input class="port-name" data-f="name" type="text" value="${esc(port.label || (isNew ? "新端口" : `端口 ${port.id}`))}">
          <button class="btn sm primary port-sync-btn" data-sync-name title="按所选工作流/CLI 模型自动命名">自动命名</button>
        </div>
      </td>
      <td>
        <input class="port-id mono" data-f="id" type="text" value="${esc(port.id)}">
      </td>
      <td>
        <div class="port-inline">
          <select data-f="type" title="视频：Seedance 协议；图片：OpenAI Images 协议">
            <option value="video" ${type === "video" ? "selected" : ""}>视频</option>
            <option value="image" ${type === "image" ? "selected" : ""}>图片</option>
          </select>
          <label class="port-check port-long" data-long-wrap ${type === "image" ? "hidden" : ""}>
            <input type="checkbox" data-f="long" ${longOn && type === "video" ? "checked" : ""}> 长视频（忽略传入时长）
          </label>
        </div>
      </td>
      <td>
        <div class="port-inline">
          <label class="port-check" title="提示词优化"><input type="checkbox" data-f="enhancer" aria-label="提示词优化" ${promptOn ? "checked" : ""}></label>
          <select class="port-tpl" data-f="prompt-template" ${promptOn ? "" : "hidden"}>${promptOptions(type, promptTpl)}</select>
        </div>
      </td>
      <td>
        <select class="port-wf" data-f="workflow">${workflowOptions(type, selectedWorkflow(port))}</select>
      </td>
      <td>
        <div class="port-inline" data-opt-wrap="upscale" ${type === "image" ? "hidden" : ""}>
          <label class="port-check" title="超分"><input type="checkbox" data-f="upscale" aria-label="超分" ${upOn && type !== "image" ? "checked" : ""} ${upAvailable && type !== "image" ? "" : "disabled"}></label>
          <select class="port-opt-tpl" data-f="upscale-template" ${upOn && upAvailable && type !== "image" ? "" : "hidden"} ${upAvailable ? "" : "disabled"}>${optionalTemplateOptions("upscale", type, upTpl, scopeLabel)}</select>
        </div>
        <span class="faint" data-opt-na="upscale" ${type === "image" ? "" : "hidden"}>—</span>
      </td>
      <td>
        <div class="port-inline" data-opt-wrap="interp" ${type === "image" ? "hidden" : ""}>
          <label class="port-check" title="插帧"><input type="checkbox" data-f="interp" aria-label="插帧" ${interpOn && type !== "image" ? "checked" : ""} ${interpAvailable && type !== "image" ? "" : "disabled"}></label>
          <select class="port-opt-tpl" data-f="interp-template" ${interpOn && interpAvailable && type !== "image" ? "" : "hidden"} ${interpAvailable ? "" : "disabled"}>${optionalTemplateOptions("interp", type, interpTpl, scopeLabel)}</select>
        </div>
        <span class="faint" data-opt-na="interp" ${type === "image" ? "" : "hidden"}>—</span>
      </td>
      <td class="right">
        <div class="port-actions">
          ${isNew ? `<button class="btn sm primary" data-port-save>创建</button>
            <button class="btn sm ghost" data-port-cancel>取消</button>`
            : `<button class="btn sm danger" data-port-delete>删除</button>
               <button class="btn sm" data-port-updream title="打开 UPdream API 配置">UPdreamAPI配置</button>`}
        </div>
      </td>
    </tr>`;
  };

  const groups = [["video", "视频端口"], ["image", "图片端口"]];
  const rows = groups.map(([type, label]) => {
    const list = ports.filter((port) => (port.type || "video") === type);
    const draft = state.portDraft && (state.portDraft.type || "video") === type
      ? rowHtml(state.portDraft, true) : "";
    const body = list.map((port) => rowHtml(port, false)).join("") + draft;
    return `<tr class="port-group-row" data-group="${esc(type)}"><td colspan="9">${label}<span class="port-group-count">${list.length}</span></td></tr>`
      + (body || `<tr><td colspan="9"><div class="empty">没有${label}</div></td></tr>`);
  }).join("");
  const videoPorts = ports.filter((port) => (port.type || "video") === "video").length;
  const imagePorts = ports.filter((port) => port.type === "image").length;
  const enabledPorts = ports.filter((port) => port.enabled !== false).length;
  const boundPorts = ports.filter((port) => {
    const defaults = port.default_workflow || {};
    return Boolean(defaults.local || defaults.cloud || (port.cli_model && port.cli_model.model));
  }).length;
  view.innerHTML = `
    ${sectionHead("端口概览", "端口是 UPdream 生成请求的唯一入口：每个端口绑定一条工作流和一种协议，视频端口走 Seedance 异步协议，图片端口走 OpenAI Images 同步协议。")}
    ${overviewTiles([
      {
        name: "端口总数",
        value: ports.length,
        badge: badge(enabledPorts === ports.length && ports.length ? "全部启用" : `${enabledPorts} 个启用`, enabledPorts ? "ok" : "off"),
        desc: "已配置的业务端口数量；新增、删除与排序都在下方列表中完成。",
        meta: `启用 ${enabledPorts} 个 · 停用 ${Math.max(0, ports.length - enabledPorts)} 个`,
        tone: enabledPorts ? "" : "warn",
      },
      {
        name: "视频端口",
        value: videoPorts,
        desc: "支持长视频、超分与插帧的视频生成入口。",
        meta: "Seedance 异步协议",
      },
      {
        name: "图片端口",
        value: imagePorts,
        desc: "用于图片生成与编辑，不参与长视频与超分/插帧。",
        meta: "OpenAI Images 协议",
      },
      {
        name: "已绑定工作流",
        value: `${boundPorts}/${ports.length}`,
        badge: badge(boundPorts === ports.length && ports.length ? "全部就绪" : "有待绑定", boundPorts === ports.length && ports.length ? "ok" : "warn"),
        desc: "端口必须绑定本地、云端或 CLI 工作流后才能接收任务。",
        meta: boundPorts === ports.length && ports.length ? "可以接收任务" : "未绑定的端口无法生成",
        tone: boundPorts === ports.length && ports.length ? "ok" : "warn",
      },
    ])}
    <div class="card" style="padding:0;margin-top:14px">
      <div style="display:flex;align-items:center;justify-content:space-between;padding:16px 18px;gap:12px">
        <div>
          <div class="card-title">端口列表</div>
          <div class="card-sub">一行对应一个端口和一个工作流；可直接在列表内编辑，修改即自动保存，业务端口重启后生效。</div>
        </div>
        <div style="display:flex;align-items:center;gap:8px">
          <button class="btn primary" id="btn-add-port">新增端口</button>
          <button class="btn" id="btn-import-updream">导入到 updream</button>
          <button class="btn danger" id="btn-reset-updream">清空并重建 API</button>
        </div>
      </div>
      <div class="table-wrap" style="border-left:0;border-right:0;border-bottom:0;border-radius:0">
        <table class="port-table">
          <colgroup>
            <col class="col-drag"><col class="col-name"><col class="col-port"><col class="col-type"><col class="col-prompt">
            <col class="col-workflow"><col class="col-up"><col class="col-interp"><col class="col-actions">
          </colgroup>
          <thead><tr><th class="port-drag-cell"></th><th>名称</th><th>端口</th><th>类型 / 协议</th><th>提示词优化</th><th>工作流</th><th class="col-up-head" title="云端端口走云端超分，本地端口走本地超分">超分（云端/本地）</th><th class="col-interp-head" title="云端端口走云端插帧，本地端口走本地插帧">插帧（云端/本地）</th><th></th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </div>
  `;

  const togglePrompt = (row) => {
    const on = row.querySelector('[data-f="enhancer"]').checked;
    row.querySelector('[data-f="prompt-template"]').hidden = !on;
  };
  const refreshTypeControls = (row) => {
    const type = row.querySelector('[data-f="type"]').value;
    const wfSelect = row.querySelector('[data-f="workflow"]');
    const currentWf = wfSelect.value;
    wfSelect.innerHTML = workflowOptions(type, "");
    if ([...wfSelect.options].some((opt) => opt.value === currentWf)) wfSelect.value = currentWf;
    const promptSelect = row.querySelector('[data-f="prompt-template"]');
    const currentTpl = promptSelect.value;
    promptSelect.innerHTML = promptOptions(type, "");
    if ([...promptSelect.options].some((opt) => opt.value === currentTpl)) promptSelect.value = currentTpl;
    const longWrap = row.querySelector("[data-long-wrap]");
    const longBox = row.querySelector('[data-f="long"]');
    longWrap.hidden = type === "image";
    if (type === "image") longBox.checked = false;
    for (const key of ["upscale", "interp"]) {
      const box = row.querySelector(`[data-f="${key}"]`);
      const wrap = row.querySelector(`[data-opt-wrap="${key}"]`);
      const na = row.querySelector(`[data-opt-na="${key}"]`);
      const available = templatesFor(key, type, false).length > 0;
      wrap.hidden = type === "image";
      na.hidden = type !== "image";
      box.disabled = !available || type === "image";
      if (!available || type === "image") box.checked = false;
      const templateSelect = row.querySelector(`[data-f="${key}-template"]`);
      const currentTemplate = templateSelect.value;
      templateSelect.innerHTML = optionalTemplateOptions(key, type, "");
      if ([...templateSelect.options].some((opt) => opt.value === currentTemplate)) {
        templateSelect.value = currentTemplate;
      }
      templateSelect.disabled = !available;
      templateSelect.hidden = !box.checked || !available || type === "image";
    }
  };

  $$("[data-port-row]", view).forEach((row) => {
    row.querySelector('[data-f="type"]').addEventListener("change", () => refreshTypeControls(row));
    row.querySelector('[data-f="enhancer"]').addEventListener("change", () => togglePrompt(row));
    for (const key of ["upscale", "interp"]) {
      row.querySelector(`[data-f="${key}"]`).addEventListener("change", (event) => {
        const templateSelect = row.querySelector(`[data-f="${key}-template"]`);
        templateSelect.hidden = !event.target.checked || templateSelect.disabled;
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
      const prefix = backend === "cloud" ? "[云端] " : backend === "cli" ? "[CLI] " : "[本地] ";
      name = (name || "").replace(/^\[(云端|本地|CLI)\]\s*/, "");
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
    const upscaleTemplate = row.querySelector('[data-f="upscale-template"]').value;
    const interpTemplate = row.querySelector('[data-f="interp-template"]').value;
    const baseLong = base.long_video || {};
    const payload = {
      id,
      original_id: originalId,
      label,
      enabled: base.enabled !== false,
      type,
      protocol: typeProtocol(type),
      backends: {
        local: kind === "local",
        cloud: kind === "cloud",
        cli: kind === "cli",
        local_concurrency: Number((base.backends || {}).local_concurrency || 1),
      },
      default_workflow: {
        local: kind === "local" ? workflowId : "",
        cloud: kind === "cloud" ? workflowId : "",
        cli: "",
      },
      cli_model: { type, model: kind === "cli" ? workflowId : "" },
      enhancer: {
        ...(base.enhancer || {}),
        enabled: enhancerOn,
        template: promptTemplate,
      },
      upscale: {
        ...(base.upscale || {}),
        template: upscaleOn
          ? (upscaleTemplate || pickTemplate("upscale", (base.upscale || {}).template, "rtx")) : "off",
      },
      interp: {
        ...(base.interp || {}),
        template: interpOn
          ? (interpTemplate || pickTemplate("interp", (base.interp || {}).template, "rtx_2x")) : "off",
      },
      long_video: {
        ...baseLong,
        enabled: type === "video" && row.querySelector('[data-f="long"]').checked,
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
        <div class="table-wrap"><table><thead><tr><th>端口</th><th>动作</th><th>名称</th><th>地址</th></tr></thead><tbody>${rows}</tbody></table></div>`,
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
      showUpdreamResult("已导入到 updream", res,
        `新增 ${res.inserted} 条，跳过已存在 ${res.skipped} 条。`);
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
      { title: "清空并重建 API", okText: "清空重建" }))) return;
    const button = $("#btn-reset-updream");
    button.disabled = true;
    try {
      const res = await api("/updream/reset", { method: "POST", body: {} });
      if (!res.ok) {
        toast(res.error || "重建失败", "err");
        return;
      }
      showUpdreamResult("已清空并重建 API", res,
        `已删除 ${res.deleted} 条，重新写入 ${res.inserted} 条。`);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      button.disabled = false;
    }
  });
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

function portWfOptions(type, backend, current) {
  const items = ((state.ports.options || {}).workflows || [])
    .filter((wf) => wf.type === type && wf.backend === backend);
  if (current && !items.some((wf) => wf.id === current)) {
    items.unshift({ id: current, name: current + "（当前配置，工作流不存在）", type, backend });
  }
  return items.map((wf) => {
    const extra = wf.generate_type && !GEN_TYPE_RE.test(wf.name || "")
      ? `（${wf.generate_type}）` : "";
    return `<option value="${esc(wf.id)}" ${wf.id === current ? "selected" : ""}>${esc((wf.name || wf.id) + extra)}</option>`;
  }).join("");
}

function portCliModelOptions(type, current) {
  const models = ((state.cliRegistry || {}).models || []).filter((m) => m.type === type);
  const platformNames = {};
  for (const p of ((state.ports.options || {}).cli_platforms || [])) platformNames[p.id] = p.name;
  const rows = models.map((m) => {
    const label = `${platformNames[m.platform || "updream"] || "UPdream"} CLI · ${m.label || m.key}`;
    return `<option value="${esc(m.key)}" ${m.key === current ? "selected" : ""}>${esc(label)}${m.enabled ? "" : "（未启用）"}</option>`;
  });
  if (current && !models.some((m) => m.key === current)) {
    rows.unshift(`<option value="${esc(current)}" selected>${esc(current)}（当前配置）</option>`);
  }
  return rows.join("");
}

function renderPortEditorInline(port, isNew) {
  const box = $("#port-editor");
  if (!box) return;
  const options = (state.ports && state.ports.options) || {};
  const rhKey = (state.ports && state.ports.runninghub_key) || {};
  const editing = !!port && !port.__isNew && !isNew;
  const p = port || {
    __isNew: true,
    id: nextPortId((state.ports.ports || [])),
    label: "新端口",
    enabled: true,
    type: "video",
    protocol: "seedance_async",
    backends: { local: true, cloud: false, cli: false, local_concurrency: 1 },
    default_workflow: { local: "", cloud: "" },
    cli_model: { type: "video", model: "" },
    enhancer: { enabled: false, template: "video_default" },
    upscale: { template: "off" },
    interp: { template: "off" },
    long_video: { enabled: false, mode: "keyword", keyword: "长视频：", template: "long_video_default", max_total_seconds: 90 },
    updream_client: {},
  };
  const type = p.type || "video";
  const media = type;
  const promptTpls = portTemplateOptions("prompt", media);
  const upscaleTpls = portTemplateOptions("upscale", media);
  const interpTpls = portTemplateOptions("interp", media);
  const lvTpls = portTemplateOptions("long_video", media);
  const client = p.updream_client || {};
  const upOn = (p.upscale && p.upscale.template && p.upscale.template !== "off");
  const interpOn = (p.interp && p.interp.template && p.interp.template !== "off");
  const lv = p.long_video || {};

  box.innerHTML = `
    <div class="card">
      <div class="card-head">
        <div>
          <div class="card-title">${editing ? "编辑端口 " + esc(p.id) : "新增端口"}</div>
          <div class="card-sub">按 ① 端口 → ② 长视频 → ③ 提示词优化 → ④ 工作流 → ⑤ 超分 → ⑥ 插帧 的顺序配置</div>
        </div>
        <div class="row-actions">
          ${editing ? `<button class="btn sm danger" id="pe-delete">删除端口</button>` : ""}
        </div>
      </div>

      <div class="section-title">① 端口 <span class="line"></span></div>
      <div class="field-row three">
        <div class="field"><label>端口号</label><input id="pe-id" type="text" value="${esc(p.id)}" placeholder="例如 8012"></div>
        <div class="field"><label>显示名称</label><input id="pe-label" type="text" value="${esc(p.label || "")}"></div>
        <div class="field"><label>启用</label><label class="check-line"><input id="pe-enabled" type="checkbox" ${p.enabled !== false ? "checked" : ""}> 参与调度与状态探测</label></div>
      </div>
      <div class="field-row three">
        <div class="field"><label>任务类型</label>
          <select id="pe-type">
            <option value="video" ${type === "video" ? "selected" : ""}>视频</option>
            <option value="image" ${type === "image" ? "selected" : ""}>图片</option>
          </select>
        </div>
        <div class="field"><label>协议</label>
          <select id="pe-protocol">
            ${(options.protocols || []).map((item) => `<option value="${esc(item.id)}" ${p.protocol === item.id ? "selected" : ""}>${esc(item.label)}</option>`).join("")}
          </select>
        </div>
        <div class="field"><label>本地并发上限</label><input id="pe-concurrency" type="number" min="1" max="16" value="${esc((p.backends && p.backends.local_concurrency) || 1)}"></div>
      </div>
      <div class="field-row three">
        <div class="field"><label>UPdream API 地址</label><input id="pe-client-base" type="text" value="${esc(client.api_base || ("http://127.0.0.1:" + p.id))}"></div>
        <div class="field"><label>UPdream 模型名</label><input id="pe-client-model" type="text" value="${esc(client.model_name || "")}" placeholder="例如 minimax-h3 / gpt-image-2"></div>
        <div class="field"><label>API Key</label><input id="pe-client-key" type="password" value="" placeholder="${client.api_key_set ? "已配置：" + esc(client.api_key_masked || "") + "，留空不变" : "未配置"}"></div>
      </div>

      <div class="section-title">② 长视频 <span class="line"></span></div>
      <div class="field-row three">
        <div class="field"><label>启用</label><label class="check-line"><input id="pe-lv-on" type="checkbox" ${lv.enabled ? "checked" : ""}> 该端口先走长视频流程</label></div>
        <div class="field"><label>触发方式</label>
          <select id="pe-lv-mode">
            <option value="keyword" ${lv.mode !== "force" ? "selected" : ""}>关键词触发</option>
            <option value="force" ${lv.mode === "force" ? "selected" : ""}>强制所有任务</option>
          </select>
        </div>
        <div class="field"><label>触发关键词</label><input id="pe-lv-keyword" type="text" value="${esc(lv.keyword || "长视频：")}"></div>
      </div>
      <div class="field-row">
        <div class="field"><label>拆分提示词模板</label>
          <select id="pe-lv-tpl">${lvTpls.map((t) => `<option value="${esc(t.id)}" ${t.id === (lv.template || "long_video_default") ? "selected" : ""}>${esc(t.name || t.id)}</option>`).join("")}</select>
          <span class="hint">模板在「端口管理 → 提示词优化模板 → 长视频模板」里维护。</span>
        </div>
        <div class="field"><label>总时长上限（秒）</label><input id="pe-lv-max" type="number" min="5" max="600" value="${esc(lv.max_total_seconds || 90)}"></div>
      </div>

      <div class="section-title">③ 提示词优化 <span class="line"></span></div>
      <div class="field-row">
        <div class="field"><label>状态</label><label class="check-line"><input id="pe-enh-on" type="checkbox" ${p.enhancer && p.enhancer.enabled ? "checked" : ""}> 启用提示词优化</label></div>
        <div class="field"><label>优化提示词模板</label>
          <select id="pe-enh-tpl">${promptTpls.map((t) => `<option value="${esc(t.id)}" ${t.id === (p.enhancer && p.enhancer.template) ? "selected" : ""}>${esc(t.name || t.id)}</option>`).join("")}</select>
          <span class="hint">模板在「端口管理 → 提示词优化模板」里维护；图片/视频模板分开。</span>
        </div>
      </div>

      <div class="section-title">④ 工作流 <span class="line"></span></div>
      <div class="field-row three">
        <div class="field"><label class="check-line"><input id="pe-local" type="checkbox" ${p.backends && p.backends.local ? "checked" : ""}> 本地 ComfyUI</label>
          <select id="pe-local-wf">${portWfOptions(type, "comfyui", (p.default_workflow || {}).local)}</select>
        </div>
        <div class="field"><label class="check-line"><input id="pe-cloud" type="checkbox" ${p.backends && p.backends.cloud ? "checked" : ""}> 云端 RunningHub <span class="hint">${rhKey.configured ? "Key 已配置" : "Key 未配置"}</span></label>
          <select id="pe-cloud-wf">${portWfOptions(type, "runninghub", (p.default_workflow || {}).cloud)}</select>
        </div>
        <div class="field"><label class="check-line"><input id="pe-cli" type="checkbox" ${p.backends && p.backends.cli ? "checked" : ""}> CLI</label>
          <select id="pe-cli-wf">${portWfOptions(type, "updream_cli", (p.default_workflow || {}).cli)}</select>
          <select id="pe-cli-model">${portCliModelOptions(type, (p.cli_model || {}).model)}</select>
        </div>
      </div>
      <div class="hint">本地/云端同时勾选时：本地 ComfyUI 空闲走本地，本地占用或不可达走云端；只勾一个则固定走该后端。CLI 走 UPdream 命令行。</div>

      <div class="section-title">⑤ 超分 <span class="line"></span></div>
      <div class="field-row">
        <div class="field"><label>状态</label><label class="check-line"><input id="pe-up-on" type="checkbox" ${upOn ? "checked" : ""}> 生成后执行超分</label></div>
        <div class="field"><label>超分模型 / 模板</label>
          <select id="pe-up-tpl" ${upOn ? "" : "disabled"}>${upscaleTpls.filter((t) => t.id !== "off").map((t) => `<option value="${esc(t.id)}" ${t.id === (p.upscale || {}).template ? "selected" : ""}>${esc(t.name || t.id)}</option>`).join("")}</select>
          <span class="hint">模型参数在「端口管理 → 超分 / 插帧」里统一维护。</span>
        </div>
      </div>

      <div class="section-title">⑥ 插帧 <span class="line"></span></div>
      <div class="field-row">
        <div class="field"><label>状态</label><label class="check-line"><input id="pe-interp-on" type="checkbox" ${interpOn ? "checked" : ""}> 生成后执行插帧</label></div>
        <div class="field"><label>插帧模板</label>
          <select id="pe-interp-tpl" ${interpOn ? "" : "disabled"}>${interpTpls.filter((t) => t.id !== "off").map((t) => `<option value="${esc(t.id)}" ${t.id === (p.interp || {}).template ? "selected" : ""}>${esc(t.name || t.id)}</option>`).join("")}</select>
        </div>
      </div>

      <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:18px">
        <button class="btn ghost" id="pe-cancel">取消</button>
        <button class="btn primary" id="pe-save">保存端口</button>
      </div>
    </div>
  `;

  $("#pe-up-on").addEventListener("change", () => {
    $("#pe-up-tpl").disabled = !$("#pe-up-on").checked;
  });
  $("#pe-interp-on").addEventListener("change", () => {
    $("#pe-interp-tpl").disabled = !$("#pe-interp-on").checked;
  });
  $("#pe-type").addEventListener("change", () => {
    state.portDraft = collectPortEditor(p);
    renderPortEditorInline(state.portDraft, !editing);
  });
  $("#pe-cancel").addEventListener("click", () => {
    state.portDraft = null;
    renderPorts($("#view"));
  });
  $("#pe-save").addEventListener("click", async () => {
    const payload = collectPortEditor(p);
    if (!payload) return;
    try {
      await api("/ports", { method: "POST", body: payload });
      toast("端口已保存", "ok");
      state.portDraft = null;
      state.selectedPortId = String(payload.id);
      await renderPorts($("#view"));
    } catch (err) {
      toast(err.message, "err");
    }
  });
  if (editing) {
    $("#pe-delete").addEventListener("click", async () => {
      try {
        await api("/ports/" + encodeURIComponent(p.id), { method: "DELETE" });
        toast("端口已删除", "ok");
        state.selectedPortId = "";
        await renderPorts($("#view"));
      } catch (err) {
        toast(err.message, "err");
      }
    });
  }
}

function collectPortEditor(base) {
  const id = ($("#pe-id").value || "").trim();
  if (!/^\d+$/.test(id)) {
    toast("端口号必须是数字", "err");
    return null;
  }
  const type = $("#pe-type").value;
  const upOn = $("#pe-up-on").checked;
  const interpOn = $("#pe-interp-on").checked;
  const upTpl = $("#pe-up-tpl").value || "rtx";
  const interpTpl = $("#pe-interp-tpl").value || "rtx_2x";
  const payload = {
    id,
    original_id: base && !base.__isNew ? String(base.id) : "",
    label: ($("#pe-label").value || "").trim(),
    enabled: $("#pe-enabled").checked,
    type,
    protocol: $("#pe-protocol").value,
    backends: {
      local: $("#pe-local").checked,
      cloud: $("#pe-cloud").checked,
      cli: $("#pe-cli").checked,
      local_concurrency: Number($("#pe-concurrency").value || 1),
    },
    default_workflow: {
      local: $("#pe-local-wf").value || "",
      cloud: $("#pe-cloud-wf").value || "",
      cli: $("#pe-cli-wf").value || "",
    },
    cli_model: { type, model: $("#pe-cli-model").value || "" },
    enhancer: { enabled: $("#pe-enh-on").checked, template: $("#pe-enh-tpl").value || "" },
    upscale: { template: upOn ? upTpl : "off" },
    interp: { template: interpOn ? interpTpl : "off" },
    long_video: {
      enabled: $("#pe-lv-on").checked,
      mode: $("#pe-lv-mode").value,
      keyword: ($("#pe-lv-keyword").value || "长视频：").trim(),
      template: $("#pe-lv-tpl").value || "long_video_default",
      max_total_seconds: Number($("#pe-lv-max").value || 90),
    },
    updream_client: {
      api_base: ($("#pe-client-base").value || "").trim(),
      model_name: ($("#pe-client-model").value || "").trim(),
      api_key: $("#pe-client-key").value,
    },
  };
  return payload;
}

/* ---------------- 工作流库 ---------------- */

async function renderWorkflows(view, fixedSource) {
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
        name: "超分 / 插帧",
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
      <div style="display:flex;align-items:center;gap:10px;padding:14px 18px">
        <div class="card-title">视频</div>
        <span class="small muted">共 ${videos.length} 个</span>
      </div>
      <div class="table-wrap" style="border-left:0;border-right:0;border-bottom:0;border-radius:0">
        <table class="wf-table">
          <thead><tr><th>名称 / ID</th><th>来源</th><th>能力</th><th>状态</th><th>文件</th><th></th></tr></thead>
          <tbody id="wf-video-tbody"></tbody>
        </table>
      </div>
    </div>
    <div class="card" style="padding:0;margin-top:14px">
      <div style="display:flex;align-items:center;gap:10px;padding:14px 18px">
        <div class="card-title">图片</div>
        <span class="small muted">共 ${images.length} 个</span>
      </div>
      <div class="table-wrap" style="border-left:0;border-right:0;border-bottom:0;border-radius:0">
        <table class="wf-table">
          <thead><tr><th>名称 / ID</th><th>来源</th><th>能力</th><th>状态</th><th>文件</th><th></th></tr></thead>
          <tbody id="wf-image-tbody"></tbody>
        </table>
      </div>
    </div>
    <div class="card" style="padding:0;margin-top:14px">
      <div style="display:flex;align-items:center;gap:10px;padding:14px 18px">
        <div class="card-title">其他类别</div>
        <span class="small muted">超分 / 插帧 · 共 ${others.length + otherWfs.length} 个</span>
      </div>
      <div class="table-wrap" style="border-left:0;border-right:0;border-bottom:0;border-radius:0">
        <table class="wf-table">
          <thead><tr><th>名称 / ID</th><th>来源</th><th>能力</th><th>状态</th><th>文件</th><th></th></tr></thead>
          <tbody id="wf-other-tbody"></tbody>
        </table>
      </div>
      <div class="hint" style="padding:0 18px 14px">${fixedSource === "runninghub"
        ? "超分/插帧使用云端工作流，workflow_id 与参数在「端口管理 → 超分 / 插帧」标签调整。"
        : "RTX 条目可点「修复」自动部署节点、nvvfx 依赖与工作流；超分/插帧参数在「端口管理 → 超分 / 插帧」标签调整。"}</div>
    </div>
    <div class="hint" style="margin-top:10px">重命名会同时更新旧版 WebUI 显示名称；「导出」会生成可迁移的 JSON（含映射与工作流文件内容）。RTX 超分/补帧为内置工作流，不支持重命名与删除。</div>
  `;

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
            : `<div>图${caps.max_images || 0} · 音${caps.max_audios || 0} · 视频${caps.max_videos || 0}</div>
          <div class="faint">${capsLine}</div>`}
        </td>
        <td>${wf.archived ? badge("已归档", "off") : badge("已发布", "ok")}${wf.cloud && wf.cloud.workflow_id ? `<div class="small mono faint wf-status-id" title="${esc(wf.cloud.workflow_id)}">${esc(wf.cloud.workflow_id)}</div>` : ""}</td>
        <td class="small wf-file">${missing.length ? badge(missing.length + " 个缺失", "err") : badge("完整", "ok")}<div class="mono faint">${esc(files[0] ? files[0].path : (wf.backend === "comfyui" ? "-" : "云端引用"))}</div></td>
        <td class="right">
          <div class="row-actions" style="justify-content:flex-end">
            ${wf.repair ? `<button class="btn sm" data-wf-repair="${esc(wf.repair)}">修复</button>` : ""}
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
      state.portsTab = node.dataset.openPortsTab || "ports";
      if (location.hash === "#/ports") renderPorts($("#view"));
      else location.hash = "#/ports";
    }));
    $$("[data-wf-repair]").forEach((node) => node.addEventListener("click", async () => {
      const action = node.dataset.wfRepair;
      const label = node.textContent;
      node.disabled = true;
      node.textContent = "修复中…";
      try {
        const data = await api("/repair/" + encodeURIComponent(action), { method: "POST" });
        showRepairResult(data);
        await renderWorkflows($("#view"), fixedSource);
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
        await renderWorkflows($("#view"), fixedSource);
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
      await renderWorkflows($("#view"), fixedSource);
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
    title: data.ok ? "RTX 修复完成" : "RTX 修复未完成",
    body: `<div class="small muted" style="margin-bottom:10px">修复包：<span class="mono">${esc(data.package || "-")}</span></div>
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
      await renderWorkflows($("#view"), state.route === "rh-workflows" ? "runninghub" : "comfyui");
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
        await renderWorkflows($("#view"), state.route === "rh-workflows" ? "runninghub" : "comfyui");
      } catch (err) {
        toast(err.message, "err");
        button.disabled = false;
        button.textContent = "保存能力";
      }
    });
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
        await renderWorkflows($("#view"), state.route === "rh-workflows" ? "runninghub" : "comfyui");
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
          hint: "长视频任务先由 LLM 按此规则拆段；端口勾选长视频后引用。" },
  video: { label: "视频提示词优化", kind: "prompt", media: "video",
           hint: "视频端口开启提示词优化时使用；选择即应用，保存直接更新模板内容。" },
  image: { label: "图片提示词优化", kind: "prompt", media: "image",
           hint: "图片端口开启提示词优化时使用；与视频模板分开维护。" },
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

function templateStatsHtml() {
  const templates = state.templates || {};
  const prompts = templates.prompt || [];
  const longRules = templates.long_video || [];
  const isVideo = (item) => item.media === "both" || item.media === "video";
  const isImage = (item) => item.media === "both" || item.media === "image";
  const videoCount = prompts.filter(isVideo).length;
  const imageCount = prompts.filter(isImage).length;
  const customCount = prompts.filter((item) => !item.builtin).length
    + longRules.filter((item) => !item.builtin).length;
  const builtinCount = prompts.length + longRules.length - customCount;
  return overviewTiles([
    {
      name: "视频模板",
      value: videoCount,
      desc: "视频端口开启「提示词优化」时使用；选择即应用。",
      meta: "按画面比例与时长重写提示词",
    },
    {
      name: "图片模板",
      value: imageCount,
      desc: "图片端口专用的提示词优化模板，与视频模板分开维护。",
      meta: "图片生成 / 编辑共用",
    },
    {
      name: "长视频规则",
      value: longRules.length,
      desc: "长视频任务先按此规则由 LLM 拆段；端口勾选长视频后引用。",
      meta: "决定拆段方式与镜头衔接",
    },
    {
      name: "自定义模板",
      value: customCount,
      badge: badge(customCount ? "已自定义" : "全部内置", customCount ? "info" : "off"),
      desc: "新增或修改过的模板；内置模板可改内容但不可删除。",
      meta: `内置 ${builtinCount} 个 · 自定义 ${customCount} 个`,
    },
  ]);
}

async function renderTemplates(view, embedded, prefetched) {
  const data = prefetched && prefetched.data ? prefetched.data : await api("/templates");
  state.templates = data.templates || {};
  const refresh = () => renderTemplates(view, embedded);
  const category = state.promptCategory || "video";
  const meta = PROMPT_CATEGORIES[category] || PROMPT_CATEGORIES.video;
  const items = (state.templates[meta.kind] || [])
    .filter((t) => t.media === "both" || t.media === meta.media || meta.kind === "long_video");
  const tabs = Object.entries(PROMPT_CATEGORIES).map(([key, value]) =>
    `<button class="tab ${key === category ? "active" : ""}" data-prompt-cat="${key}">${value.label}</button>`).join("");
  const shell = embedded
    ? `<div id="tpl-main"></div>`
    : `<div class="base-layout even">
      <div class="base-main" id="tpl-main"></div>
      <aside class="base-side wide" id="tpl-llm"></aside>
    </div>`;
  const scrollY = window.scrollY;
  const restoreScroll = () => {
    const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    window.scrollTo(0, Math.min(scrollY, maxScroll));
  };
  const bindCategoryTabs = () => {
    $$("[data-prompt-cat]", view).forEach((node) => node.addEventListener("click", () => {
      state.promptCategory = node.dataset.promptCat;
      state.promptTemplateId = "";
      refresh();
    }));
  };
  if (!items.length) {
    view.innerHTML = shell;
    $("#tpl-main").innerHTML = `
      ${sectionHead("提示词模板", "按视频、图片与长视频分类管理模板；端口开启「提示词优化」或「长视频」后选择对应模板即可生效。")}
      ${templateStatsHtml()}
      <div class="tabs" style="margin:14px 0">${tabs}</div>
      <div class="card"><div class="empty">该分类还没有模板；可切换分类查看，或稍后新增。</div></div>`;
    bindCategoryTabs();
    if (!embedded) await renderPromptLlmPanel($("#tpl-llm"));
    restoreScroll();
    return;
  }
  const selectedId = items.some((t) => t.id === state.promptTemplateId)
    ? state.promptTemplateId : items[0].id;
  state.promptTemplateId = selectedId;
  const options = items.map((t) =>
    `<option value="${esc(t.id)}" ${t.id === selectedId ? "selected" : ""}>${esc(t.name || t.id)}${t.builtin ? "" : "（自定义）"}</option>`).join("");
  const tpl = items.find((t) => t.id === selectedId);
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
  view.innerHTML = shell;
  $("#tpl-main").innerHTML = `
    ${sectionHead("提示词模板", "按视频、图片与长视频分类管理模板；端口开启「提示词优化」或「长视频」后选择对应模板即可生效。")}
    ${templateStatsHtml()}
    <div class="tabs" style="margin:14px 0">${tabs}</div>
    <div class="card">
      <div class="card-head">
        <div>
          <div class="card-title">${esc(meta.label)}</div>
          <div class="card-sub">${esc(meta.hint)}</div>
        </div>
      </div>
      <div class="field"><label>模板</label>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <select id="ptpl-select" style="flex:1;min-width:240px">${options}</select>
          <button class="btn sm" id="ptpl-new">新增模板</button>
          <button class="btn sm" id="ptpl-rename">重命名</button>
          <button class="btn sm danger" id="ptpl-del">删除模板</button>
        </div>
      </div>
      <div class="field"><label>模板内容</label>
        <textarea id="ptpl-content" style="min-height:420px;font-family:Cascadia Code,Consolas,monospace;font-size:12px">${esc(content)}</textarea>
        <span class="hint">${tpl && tpl.file ? "文件：" + esc(tpl.file) : "参数模板"}</span>
      </div>
      <div style="display:flex;justify-content:flex-end;gap:10px">
        <button class="btn ghost" id="ptpl-reload">重新读取</button>
        <button class="btn primary" id="ptpl-save">保存模板</button>
      </div>
    </div>
  `;
  bindCategoryTabs();
  $("#ptpl-select").addEventListener("change", () => {
    state.promptTemplateId = $("#ptpl-select").value;
    refresh();
  });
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
      await api("/templates/" + meta.kind + "/" + encodeURIComponent(selectedId), {
        method: "POST",
        body: { name: (tpl && tpl.name) || selectedId, media: meta.media },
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
  $("#ptpl-del").addEventListener("click", async () => {
    if (!tpl) return;
    if (tpl.builtin) {
      toast("内置模板不可删除，可重命名或改内容", "err");
      return;
    }
    if (!(await uiConfirm("确定删除模板 " + (tpl.name || tpl.id) + "？"))) return;
    try {
      await api("/templates/" + meta.kind + "/" + encodeURIComponent(tpl.id), { method: "DELETE" });
      toast("模板已删除", "ok");
      state.promptTemplateId = "";
      await refresh();
    } catch (err) {
      toast(err.message, "err");
    }
  });
  if (!embedded) await renderPromptLlmPanel($("#tpl-llm"));
  restoreScroll();
}

async function renderPromptLlmPanel(container, prefetched) {
  if (!container) return;
  let info = prefetched ? prefetched.info : null;
  if (!prefetched) {
    try {
      info = await api("/settings/llm");
    } catch (err) {
      container.innerHTML = `<div class="card"><div class="card-title">提示词优化 LLM</div>
        <div class="small muted" style="margin-top:8px">${esc(err.message)}</div></div>`;
      return;
    }
  } else if (!info) {
    container.innerHTML = `<div class="card"><div class="card-title">提示词优化 LLM</div>
      <div class="small muted" style="margin-top:8px">${esc(prefetched.error || "读取失败")}</div></div>`;
    return;
  }
  const enhancer = info.enhancer || {};
  const lm = enhancer.lmstudio || {};
  let endpoints = prefetched ? (prefetched.endpoints || []) : [];
  if (!prefetched) {
    try { endpoints = await loadLlmEndpoints(); } catch (err) { endpoints = []; }
  }
  const endpointNow = endpoints.find((item) => item.id === enhancer.endpoint_id) || endpoints[0] || null;
  const endpointOptions = endpoints.map((item) =>
    `<option value="${esc(item.id)}" ${endpointNow && item.id === endpointNow.id ? "selected" : ""}>${esc(item.name)}</option>`).join("");
  container.innerHTML = `
    <div class="card">
      <div class="card-head">
        <div>
          <div class="card-title">连接配置</div>
          <div class="card-sub">端点与运行环境 LLM 共用；模型和高级参数只作用于提示词优化与长视频拆段。</div>
        </div>
        ${badge("独立配置", "info")}
      </div>
      <div class="field-row">
        <div class="field"><label>服务（OpenAI 兼容）</label>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <select id="pt-llm-endpoint" style="flex:1;min-width:160px">${endpointOptions}</select>
            <button class="btn sm ghost" id="pt-llm-add" type="button">新增</button>
            <button class="btn sm ghost" id="pt-llm-edit" type="button">编辑</button>
          </div>
        </div>
        <div class="field"><label>模型（下拉选择）</label>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <select id="pt-llm-model" style="flex:1;min-width:160px"></select>
            <button class="btn sm ghost" id="pt-llm-models" type="button">刷新模型列表</button>
          </div>
          <div class="hint" id="pt-llm-models-hint"></div>
        </div>
      </div>
      <div class="hint" id="pt-llm-engine-hint"></div>
      <div id="pt-llm-local-opt" class="hint" style="display:none">
        <label class="check-line"><input id="pt-llm-unload" type="checkbox" ${lm.unload_after !== false ? "checked" : ""}> 优化后卸载模型（仅本地 LM Studio 有效）</label>
      </div>
      <details class="llm-adv">
        <summary>
          <span>高级参数</span>
          <span class="llm-adv-state">${lm.temperature != null || lm.max_tokens != null ? "已自定义" : "留空则不发送"}</span>
        </summary>
        <div class="field-row three">
          <div class="field"><label>Temperature</label><input id="pt-llm-temp" type="number" step="0.1" min="0" max="2" placeholder="留空则不发送" value="${lm.temperature == null ? "" : esc(lm.temperature)}"></div>
          <div class="field"><label>Max Tokens</label><input id="pt-llm-maxtokens" type="number" min="1" placeholder="留空则不发送" value="${lm.max_tokens == null ? "" : esc(lm.max_tokens)}"></div>
          <div class="field"><label>Timeout（秒）</label><input id="pt-llm-timeout" type="number" min="1" placeholder="120" value="${lm.timeout == null ? "" : esc(lm.timeout)}"></div>
        </div>
        <div class="hint">Temperature 与 Max Tokens 留空时不会发送，由模型服务端使用自己的默认值；Timeout 只控制本地等待，留空按 120 秒。</div>
      </details>
      <div class="form-actions">
        <button class="btn" id="pt-llm-test">测试连接</button>
        <button class="btn primary" id="pt-llm-save">保存</button>
      </div>
      <div id="pt-llm-result" class="small muted" style="margin-top:8px"></div>
    </div>
  `;
  const endpointSel = $("#pt-llm-endpoint");
  const modelSel = $("#pt-llm-model");
  let endpointModels = [];
  const enhancerModelMemoryKey = "updream.llmModelMap.enhancer";
  const enhancerModelMemory = readLlmModelMemory(enhancerModelMemoryKey);
  let selectedModel = enhancerModelMemory[endpointSel.value]
    || ((enhancer.endpoint_id || endpointSel.value) === endpointSel.value ? String(lm.model || "") : "");

  function currentEndpoint() {
    return endpoints.find((item) => item.id === endpointSel.value) || endpoints[0] || null;
  }

  function fillModels() {
    const endpoint = currentEndpoint();
    const isComfy = !!endpoint && (endpoint.kind || "openai") === "comfyui";
    modelSel.disabled = isComfy;
    const names = endpointModels.slice();
    if (selectedModel && !names.includes(selectedModel)) names.unshift(selectedModel);
    modelSel.innerHTML = (isComfy ? `<option value="">固定 Qwen3-VL（工作流）</option>`
      : `<option value="">自动（第一个可用模型）</option>`) +
      (isComfy ? "" : names.map((name) => `<option value="${esc(name)}">${esc(name)}</option>`).join(""));
    modelSel.value = isComfy ? "" : (names.includes(selectedModel) ? selectedModel : "");
    selectedModel = modelSel.value;
    const isLocal = !!endpoint && /127\.0\.0\.1:1234|localhost:1234/.test(endpoint.base_url || "");
    $("#pt-llm-local-opt").style.display = isLocal ? "" : "none";
    $("#pt-llm-engine-hint").textContent = !endpoint
      ? "还没有可用服务，点击「新增」添加 OpenAI 兼容端点。"
      : (isComfy ? "ComfyUI 本地工作流（固定 Qwen3-VL 模型），确保运行状态 ComfyUI 地址可用。" : "");
  }

  async function loadModels(quiet) {
    const endpoint = currentEndpoint();
    if (!endpoint) return;
    if ((endpoint.kind || "openai") === "comfyui") {
      endpointModels = [];
      fillModels();
      $("#pt-llm-models-hint").textContent = "ComfyUI 本地引擎无模型列表";
      return;
    }
    const result = await api("/llm/models", {
      method: "POST",
      body: { endpoint_id: endpoint.id },
    });
    endpointModels = result.models || [];
    fillModels();
    $("#pt-llm-models-hint").textContent = result.ok
      ? `${endpointModels.length} 个模型` : (result.error || "读取失败");
    if (!quiet) {
      toast(result.ok ? `读取到 ${endpointModels.length} 个模型` : (result.error || "读取失败"),
        result.ok ? "ok" : "error");
    }
  }

  const optionalNumber = (selector) => {
    const raw = $(selector).value.trim();
    return raw === "" ? null : Number(raw);
  };
  function enhancerPayload() {
    return {
      model: modelSel.value,
      temperature: optionalNumber("#pt-llm-temp"),
      max_tokens: optionalNumber("#pt-llm-maxtokens"),
      timeout: optionalNumber("#pt-llm-timeout"),
      unload_after: $("#pt-llm-unload").checked,
    };
  }

  modelSel.addEventListener("change", () => {
    selectedModel = modelSel.value;
    const endpoint = currentEndpoint();
    if (endpoint && (endpoint.kind || "openai") !== "comfyui") {
      rememberLlmModel(enhancerModelMemoryKey, endpoint.id, selectedModel);
    }
  });
  endpointSel.addEventListener("change", async () => {
    endpointModels = [];
    const memory = readLlmModelMemory(enhancerModelMemoryKey);
    selectedModel = memory[endpointSel.value] || "";
    fillModels();
    try { await loadModels(true); } catch (err) { /* 手动刷新时再提示 */ }
  });
  $("#pt-llm-models").addEventListener("click", async () => {
    try { await loadModels(false); } catch (err) { toast(err.message, "error"); }
  });
  $("#pt-llm-add").addEventListener("click", () => {
    openLlmEndpointDialog(null, async () => { await renderPromptLlmPanel(container); });
  });
  $("#pt-llm-edit").addEventListener("click", () => {
    const endpoint = currentEndpoint();
    if (!endpoint) { toast("请先新增一个服务", "err"); return; }
    openLlmEndpointDialog(endpoint, async () => { await renderPromptLlmPanel(container); });
  });
  fillModels();
  loadModels(true).catch(() => {});

  $("#pt-llm-test").addEventListener("click", async () => {
    const endpoint = currentEndpoint();
    if (!endpoint) { toast("请先新增一个服务", "err"); return; }
    $("#pt-llm-result").textContent = "测试中…";
    try {
      const result = await api("/test/enhancer", {
        method: "POST",
        body: { endpoint_id: endpoint.id, model: modelSel.value },
      });
      const modeLabel = result.mode === "comfyui" ? "ComfyUI" : endpoint.name;
      $("#pt-llm-result").textContent = result.ok
        ? `在线 · ${modeLabel} · ${(result.models || []).length} 个模型 · ${result.latency_ms || 0}ms`
        : `失败：${result.error || "无法连接"}`;
    } catch (err) {
      $("#pt-llm-result").textContent = err.message;
    }
  });
  $("#pt-llm-save").addEventListener("click", async () => {
    const endpoint = currentEndpoint();
    if (!endpoint) { toast("请先新增一个服务", "err"); return; }
    if ((endpoint.kind || "openai") !== "comfyui") {
      rememberLlmModel(enhancerModelMemoryKey, endpoint.id, modelSel.value);
    }
    try {
      await api("/settings/llm/enhancer", {
        method: "POST",
        body: { endpoint_id: endpoint.id, lmstudio: enhancerPayload() },
      });
      toast("提示词优化 LLM 已保存", "ok");
      await renderPromptLlmPanel(container);
    } catch (err) {
      toast(err.message, "error");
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
      await renderPorts($("#view"));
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
  view.innerHTML = `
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

    ${sectionHead("底座状态", "ComfyUI、LLM 与 updream 客户端是所有生成链路的底座；任一项离线都会影响对应的本地工作流、提示词优化或诊断能力。")}
    <div class="grid cols-3">
      <div class="card">
        <div class="card-head"><div class="card-title">ComfyUI ${(diagData.comfyui_process || {}).pid ? badge("PID " + diagData.comfyui_process.pid, "ok") : ""}</div>${comfyStatus.ok ? badge("在线", "ok") : (comfyStarting ? badge("启动中", "warn") : badge("离线", "err"))}</div>
        <dl class="kv" style="grid-template-columns:110px 1fr"><dt>地址</dt><dd class="mono">${esc(comfyStatus.url || "-")}</dd><dt>版本</dt><dd>${esc(comfyStatus.version || "-")}</dd><dt>队列</dt><dd>${esc(comfyStatus.queue_running == null ? "-" : comfyStatus.queue_running + " 运行 / " + (comfyStatus.queue_pending || 0) + " 排队")}</dd><dt>延迟</dt><dd>${esc(comfyStatus.latency_ms ? comfyStatus.latency_ms + "ms" : "-")}</dd><dt>ComfyUI 目录</dt><dd class="mono">${esc(dirsStatus.path || "-")} ${dirsStatus.exists ? badge("存在", "ok") : badge("缺失", "warn")}</dd><dt>models 目录</dt><dd>${dirsStatus.models_dir ? badge("存在", "ok") : badge("缺失", "warn")}</dd></dl>
        ${comfyStarting ? `<div class="starting-box"><i class="dot warn pulse"></i><span>ComfyUI 正在启动，端口 ${esc(comfyStatus.url || "")} 尚未就绪${comfyElapsed ? "（已等待 " + comfyElapsed + " 秒）" : ""}；启动完成后会自动刷新。</span></div>` : (comfyStatus.error ? `<div class="error-box" style="margin-top:8px">${esc(comfyStatus.error)}</div>` : "")}
        <div style="display:flex;gap:8px;margin-top:10px">
          <button class="btn sm" data-comfy-action="restart" ${comfyStarting ? "disabled" : ""}>${comfyStarting ? "正在启动…" : "重启 ComfyUI"}</button>
          <button class="btn sm danger" data-comfy-action="stop">停止 ComfyUI</button>
        </div>
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">LLM</div>${llmStatus.ok ? badge("在线", "ok") : badge(llmStatus.configured ? "离线" : "未配置", "warn")}</div>
        <dl class="kv" style="grid-template-columns:110px 1fr"><dt>地址</dt><dd class="mono">${esc(llmStatus.base_url || "-")}</dd><dt>模型</dt><dd>${esc(llmStatus.model || "-")}</dd><dt>可用模型</dt><dd>${(llmStatus.models || []).length}</dd><dt>延迟</dt><dd>${esc(llmStatus.latency_ms ? llmStatus.latency_ms + "ms" : "-")}</dd><dt>RunningHub Key</dt><dd>${rhStatus.configured ? badge("已配置 · " + (rhStatus.source || ""), "ok") : badge("未配置", "warn")} <span class="mono small">${esc(rhStatus.masked || "")}</span></dd></dl>
        ${llmStatus.error ? `<div class="error-box" style="margin-top:8px">${esc(llmStatus.error)}</div>` : ""}
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">updream</div>${updreamStatus.exe_exists ? badge("客户端已安装", "ok") : badge("未找到客户端", "warn")}</div>
        <dl class="kv" style="grid-template-columns:110px 1fr">
          <dt>updream CLI</dt><dd class="mono">${esc(cliStatus.path || "-")} ${cliStatus.exists ? badge("存在", "ok") : badge("未找到", "warn")}</dd>
          <dt>Updream 客户端</dt><dd class="mono">${esc(updreamStatus.exe || "未找到")} ${updreamStatus.exe_exists ? badge("存在", "ok") : badge("未找到", "warn")}</dd>
          <dt>已登记 API 配置</dt><dd>${esc(updreamStatus.config_count == null ? "-" : updreamStatus.config_count)} 条</dd>
        </dl>
      </div>
    </div>

    ${sectionHead("连接配置", "在这里调整 ComfyUI 地址与目录、运行环境 LLM 以及 updream 路径；「测试连接」只验证连通性，点击「保存」后才会写入配置。")}
    <div class="grid cols-3">
      <div class="card">
        <div class="card-head"><div><div class="card-title">ComfyUI</div><div class="card-sub">任意位置、任意版本，只要 HTTP API 可达</div></div><span id="test-comfy-badge"></span></div>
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

      <div class="card">
        <div class="card-head"><div><div class="card-title">运行环境 LLM</div><div class="card-sub">只用于工作流解析与映射建议，与提示词优化完全独立</div></div><span id="test-llm-badge"></span></div>
        <div class="field-row">
          <div class="field"><label>服务（OpenAI 兼容）</label>
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
              <select id="base-llm-endpoint" style="flex:1;min-width:160px">${endpointOptions}</select>
              <button class="btn sm ghost" id="base-llm-add" type="button">新增</button>
              <button class="btn sm ghost" id="base-llm-edit" type="button">编辑</button>
            </div>
          </div>
          <div class="field"><label>模型（下拉选择）</label>
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
              <select id="base-llm-model" style="flex:1;min-width:160px"></select>
              <button class="btn sm ghost" id="btn-llm-models" type="button">刷新模型列表</button>
            </div>
            <div class="hint" id="base-llm-models-hint"></div>
          </div>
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

      <div class="card">
        <div class="card-head"><div><div class="card-title">Updream 路径</div><div class="card-sub">updream CLI 与客户端可执行文件位置</div></div></div>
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

    <div class="section-title">端口监听 <span class="line"></span></div>
    <div class="diag-section-desc">每个端口都是一条独立的调用入口，显示实时监听与占用情况；重启或清理占用会中断该端口正在执行的任务。</div>
    <div class="card" style="padding:0"><div class="table-wrap"><table><thead><tr><th>端口</th><th>状态</th><th>占用</th><th>当前工作流</th><th>后端</th><th></th></tr></thead><tbody>${portRows || `<tr><td colspan="6"><div class="empty">无端口</div></td></tr>`}</tbody></table></div></div>
  `;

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
  $("#btn-detect-cli").addEventListener("click", async () => {
    try {
      const res = await api("/updream/detect", { method: "POST", body: { cli: true } });
      if (res.path) {
        $("#base-cli-path").value = res.path;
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
  if (gotoScan) gotoScan.addEventListener("click", () => { location.hash = "#/workflows"; });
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
        <div class="roadmap-item"><div class="roadmap-phase">01</div><div><strong>安装平台 CLI</strong><div class="small muted">UPdream 装到 <span class="mono">%USERPROFILE%\\bin\\updream.exe</span>；即梦 <span class="mono">dreamina-canvas</span>、RunningHub <span class="mono">rh</span> 安装后会自动探测，无需手填命令。</div></div></div>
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
        <thead><tr><th>选择</th><th>模型 Key</th><th>显示名</th><th>类型</th><th>能力</th></tr></thead>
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
    box.innerHTML = `<div class="card small muted">尚未选择工作流文件。图片和视频各有一个上传入口，上传后会自动做解析、分类和映射建议。</div>`;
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
    const unavailable = `<span class="faint">当前 CLI 链路未转发</span>`;
    const rows = [
      ["text / prompt", "提示词", `<span class="mono">--prompt（固定）</span>`, badge("已接入", "ok")],
      ["images[]", "参考图，按顺序", paramSelect("images", "ref_images"), badge("已接入", "ok")],
      ["ratio / aspect_ratio", "画面比例", paramSelect("ratio", "aspect_ratio"), badge("已接入", "ok")],
      ["resolution / megapixels", "分辨率或像素", paramSelect("resolution", "resolution"), badge("已接入", "ok")],
      ["duration", "视频时长", paramSelect("duration", "duration"), badge("已接入", "ok")],
      ["generate_type", "文生视频 / 参考图模式", paramSelect("generate_type", "generate_type"), badge("已接入", "ok")],
      ["audios[]", "参考音频", unavailable, badge("未接入", "warn")],
      ["videos[]", "参考视频", unavailable, badge("未接入", "warn")],
      ["seed", "种子", unavailable, badge("未接入", "warn")],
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
      <div class="small muted">提示词固定走 <span class="mono">--prompt</span>；其余槽位可选择写入 <span class="mono">--param</span> 的参数名。未接入的槽位当前不会转发。</div>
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
        await renderCli($("#view"));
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
      ? `未检测到本地 ${platform.name} CLI（${cliName}）：安装后刷新本页会自动探测模型`
      : "该平台还没有模型；确认 CLI 已安装并有可用模型后刷新本页";
    const table = items.length ? `
      <div class="table-wrap"><table>
        <thead><tr><th>名称</th><th>类型</th><th>来源</th><th>能力</th><th></th></tr></thead>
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
          <thead><tr><th>名称</th><th>类型</th><th>来源</th><th>能力</th><th></th></tr></thead>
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
        await renderCli($("#view"));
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
  const autoProbe = tab === "probe" ? platforms.find((p) => (p.id === "jimeng" || p.id === "runninghub")
    && p.installed && !p.model_count) : null;
  if (autoProbe) {
    probePlatformCli(autoProbe.id, true);
  }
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

  const cloudKeys = ["rtx_sr", "rtx_interp", "rtx_sr_interp", "seedvr2", "relayvsr"];
  const cloudConfigured = cloudKeys.filter((key) => cloudIds[key]).length;
  const modelLabel = model.id === "rtx" ? "RTX" : (model.label || model.id);
  const interpLabel = interpModel.id === "rtx" ? "RTX" : (interpModel.label || interpModel.id);

  view.innerHTML = `
    ${sectionHead("超分 / 插帧概览", "超分与插帧分别保存参数；每个端口通过自身的「超分 / 插帧」开关决定是否启用，云端端口会自动使用云端工作流。")}
    ${overviewTiles([
      {
        name: "超分模型",
        value: modelLabel,
        desc: "当前编辑的超分模型；每个模型独立保存一套参数。",
        meta: `可选 ${models.length} 个模型`,
      },
      {
        name: "超分参数",
        value: upscaleFields.length,
        desc: "缩放方式、倍率或目标尺寸等；由端口上的「超分」开关启用。",
        meta: "修改后点击保存生效",
      },
      {
        name: "插帧参数",
        value: interpFields.length,
        desc: "帧率倍率与补帧质量；由端口上的「插帧」开关启用。",
        meta: `当前模型 ${interpLabel}`,
      },
      {
        name: "云端工作流",
        value: `${cloudConfigured}/${cloudKeys.length}`,
        tone: cloudConfigured === cloudKeys.length ? "ok" : (cloudConfigured ? "warn" : ""),
        badge: badge(cloudConfigured ? "部分已配置" : "使用默认", cloudConfigured ? "warn" : "off"),
        desc: "RunningHub 云端超分 / 补帧工作流 ID；留空时使用默认值。",
        meta: cloudConfigured ? "部分能力使用自定义 ID" : "全部使用默认工作流",
      },
    ])}
    <div class="grid cols-3" style="align-items:start;margin-top:14px">
      <div class="card" id="set-upscale-card">
        <div class="card-head">
          <div>
            <div class="card-title">超分参数</div>
            <div class="card-sub">缩放方式决定下方显示「缩放倍数」或「目标宽 / 目标高」；由端口「超分」开关启用。</div>
          </div>
        </div>
        <div class="field">
          <label>超分模型</label>
          <select id="set-model">${modelOptions}</select>
        </div>
        <div class="grid settings-fields">${upscaleFieldsHtml}</div>
        <div style="display:flex;justify-content:flex-end;margin-top:12px">
          <button class="btn primary" id="set-save">保存超分参数</button>
        </div>
      </div>
      <div class="card" id="set-interp-card">
        <div class="card-head">
          <div>
            <div class="card-title">插帧参数</div>
            <div class="card-sub">帧率倍率与补帧质量；由端口「插帧」开关启用。</div>
          </div>
        </div>
        <div class="field">
          <label>插帧模型</label>
          <select id="set-interp-model">${interpModelOptions}</select>
        </div>
        <div class="grid settings-fields">${interpFieldsHtml}</div>
        <div style="display:flex;justify-content:flex-end;margin-top:12px">
          <button class="btn primary" id="set-save-interp">保存插帧参数</button>
        </div>
      </div>
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">云端工作流 ID</div>
            <div class="card-sub">RunningHub 上对应的超分 / 补帧工作流；留空则使用默认值。</div>
          </div>
        </div>
        <div class="grid settings-fields">${cloudFields}</div>
        <div style="display:flex;justify-content:flex-end;margin-top:12px">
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
  exportSections: { workflows: true, cli: true, ports: true, templates: true },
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
          ${[["workflows", "工作流（含注册表）"], ["cli", "CLI 平台与模型"], ["ports", "端口绑定"], ["templates", "提示词模板"]]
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
        + (counts.skipped_ports || 0) + (counts.skipped_templates || 0);
      toast(`导入完成：工作流 ${counts.workflows || 0} · 端口 ${counts.ports || 0} · 模板 ${counts.templates || 0} · 注册表 ${counts.registry || 0} · CLI 模型 ${counts.cli_models || 0} · 跳过 ${skipped}`, "ok");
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

  await refreshExport();
}

function renderHelp(view) {
  const errors = [
    ["E_NOT_WORKFLOW", "JSON 不是图片/视频生成工作流", "重新导出 API 格式，或手动指定类型"],
    ["E_NO_COMFY", "ComfyUI 不可达", "运行状态页启动 ComfyUI"],
    ["E_NODE_MISSING", "缺少自定义节点", "安装节点包后重启 ComfyUI"],
    ["E_MODEL_MISSING", "缺少模型文件", "在 ComfyUI 导入页勾选模型迁移，关联或复制"],
    ["E_MAPPING_FAILED", "映射槽位不完整", "补齐提示词/尺寸/时长/参考图映射"],
    ["E_NO_CLOUD", "RunningHub 未就绪", "配置 Key 并填写云端工作流 ID"],
    ["E_RUN_FAILED", "实跑失败", "按 OOM / dtype / 节点错误处理"],
    ["E_PORT_DISABLED", "端口已停用", "到端口管理启用"],
    ["E_PORT_TYPE", "端口类型与请求不符", "图片请求发图片端口，视频请求发视频端口"],
    ["E_PORT_BACKEND", "端口没有勾选后端", "至少勾选本地、云端或 CLI"],
    ["E_PORT_WF", "端口绑定的工作流不可用", "重新选择默认工作流"],
  ];
  view.innerHTML = `
    <div class="diag-section-desc" style="margin-top:-4px">这里说明控制台的作用、端口配置与完整运行流程；遇到错误时可对照末尾的错误码表排查。</div>
    <div class="section-title">这是什么 <span class="line"></span></div>
    <div class="card">
      <div class="small muted">本机 HTTP 中转：UPdream 把生成请求发到端口，端口再翻译给本机 ComfyUI（免费、串行）、RunningHub 云端（计费、可并发）或本机 updream CLI。同一套代理代码跑多个端口，每个端口绑定一条工作流和一种协议（视频异步 / 图片同步）。</div>
      <div class="small muted" style="margin-top:6px">一键启动：<span class="mono">start_all.bat</span>（ComfyUI + 全部已启用端口）；只开控制台：<span class="mono">start_updream_console.bat</span>。</div>
      <div class="small muted" style="margin-top:6px">控制台只读写配置和做测试，不代替业务端口；在「端口管理」改完设置后，重启对应端口才生效。</div>
    </div>
    <div class="section-title">当前端口 <span class="line"></span></div>
    <div class="diag-section-desc">来自「端口管理」的实时配置。增删改、拖动排序都在那里；视频 / 图片端口会自动分类。</div>
    <div class="card" style="padding:0">
      <div class="table-wrap" id="help-ports" style="border:0;border-radius:12px"><div class="loading">读取端口…</div></div>
    </div>
    <div class="section-title">整体运行流程 <span class="line"></span></div>
    <div class="diag-section-desc">按 01 → 05 的顺序完成配置；底座不通时，后续的工作流导入与端口任务都无法正常校验。</div>
    <div class="card">
      <div class="roadmap">
        <div class="roadmap-item"><div class="roadmap-phase">01</div><div><strong>配底座</strong><div class="small muted">ComfyUI 地址/目录、运行环境 LLM（运行状态页，用于导入映射）、RunningHub Key；提示词优化 LLM 在「端口管理 → 提示词优化模板」里单独配。底座不通，后面都无法校验。</div></div></div>
        <div class="roadmap-item"><div class="roadmap-phase">02</div><div><strong>导工作流</strong><div class="small muted">上传 API JSON → 规则+LLM 映射 → 静态/实跑校验 → 发布到 ComfyUI 或 RunningHub 工作流库；CLI 模型在 CLI 导入登记。</div></div></div>
        <div class="roadmap-item"><div class="roadmap-phase">03</div><div><strong>绑端口</strong><div class="small muted">每个端口决定协议和任务类型；勾选本地/云端/CLI 并绑定对应工作流，再选长视频、提示词、超分、插帧模板。</div></div></div>
        <div class="roadmap-item"><div class="roadmap-phase">04</div><div><strong>接任务</strong><div class="small muted">UPdream 把生成任务发到端口；端口按配置优化提示词、跑长视频拆段，再把任务提交给 ComfyUI / RunningHub / CLI。</div></div></div>
        <div class="roadmap-item"><div class="roadmap-phase">05</div><div><strong>回传</strong><div class="small muted">结果按端口协议回传；超分/插帧在生成后单独执行；任务终态清理后端记忆。</div></div></div>
      </div>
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

async function boot() {
  try {
    const health = await api("/health");
    setHealth(true, "控制台在线");
  } catch (err) {
    setHealth(false, "控制台未响应");
  }
  await navigate();
}

(function initNavGroup() {
  const group = $("#nav-group-env");
  const sub = $("#nav-sub-env");
  if (!group || !sub) return;
  let collapsed = localStorage.getItem("navEnvCollapsed") === "1";
  const apply = () => {
    sub.classList.toggle("collapsed", collapsed);
    group.classList.toggle("collapsed", collapsed);
  };
  apply();
  group.addEventListener("click", () => {
    collapsed = !collapsed;
    localStorage.setItem("navEnvCollapsed", collapsed ? "1" : "0");
    apply();
  });
})();

$("#btn-refresh").addEventListener("click", () => {
  refreshHealth();
  navigate();
});

initTheme();
$("#theme-toggle").addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});

boot();
