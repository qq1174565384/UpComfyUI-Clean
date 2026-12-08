"""8010 控制台 API：配置读写、端口/工作流/模板管理、底座诊断。"""

import base64
import concurrent.futures
import copy
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from urllib.parse import parse_qs, quote, unquote, urlencode

from updream_core import (adapters, cli_models, cloud_seed, comfy_client, config_store,
                          llm_gateway, longvideo_queue, model_migrate, paths, p2p_share,
                          pipeline, pipeline_store, port_process, rtx_repair, schema,
                          secrets, setup_wizard, task_feed, thumbs, upscale_schema,
                          updream_client, workflow_import, workflow_repair,
                          workflow_repo, workflow_sync, workflow_tuning)


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


_UPDREAM_MODEL_LOCK = threading.Lock()


# 提示词优化 LLM 的引擎与云端模型（与执行底座 LLM 完全独立）
ENHANCER_ENGINES = [
    {"id": "runninghub", "label": "RunningHub 云端 LLM"},
    {"id": "lmstudio", "label": "LM Studio / OpenAI 兼容"},
    {"id": "comfyui", "label": "ComfyUI 本地 LLM 节点"},
]
ENHANCER_MODELS = [
    {"id": "deepseek/deepseek-v4.1-flash", "label": "DeepSeek V4.1 Flash · 默认"},
    {"id": "bytedance/doubao-seed-2.1-pro", "label": "Doubao Seed 2.1 Pro"},
    {"id": "bytedance/doubao-seed-2.1-turbo", "label": "Doubao Seed 2.1 Turbo · 更快"},
]
DEFAULT_ENHANCER_MODEL = ENHANCER_MODELS[0]["id"]


def _http_json(url, timeout):
    request = urllib.request.Request(url)
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _probe_port(port_id, timeout=3.0):
    port_id = str(port_id or "").strip()
    if not port_id.isdigit() or not (1 <= int(port_id) <= 65535):
        return {"online": False, "url": "", "error": "端口号必须是 1-65535 的数字", "status": None}
    base = "http://127.0.0.1:%s" % port_id
    result = {"online": False, "url": base, "error": "", "status": None}
    try:
        result["status"] = _http_json(base + "/api/status?lite=1", timeout)
        result["online"] = True
    except urllib.error.HTTPError as exc:
        result["error"] = "端口已监听，但返回 HTTP %s" % exc.code
    except Exception:
        result["error"] = "无法连接端口 %s（连接被拒绝或服务未启动）" % port_id
    return result


RUNNINGHUB_LLM_URL = "https://llm.runninghub.cn/v1"

LLM_ENDPOINT_DEFAULTS = [
    {"id": "lmstudio", "name": "LM Studio（本地）",
     "base_url": "http://127.0.0.1:1234/v1", "kind": "openai", "builtin": True},
    {"id": "runninghub", "name": "RunningHub 云端 LLM",
     "base_url": RUNNINGHUB_LLM_URL, "kind": "openai", "builtin": True},
    {"id": "comfyui", "name": "ComfyUI 本地 LLM（Qwen3-VL）",
     "base_url": "", "kind": "comfyui", "builtin": True},
]


def _llm_endpoint_rows(settings):
    """内置端点 + 用户新增端点；同 id 的配置覆盖内置默认值。"""
    stored = {}
    for row in (settings or {}).get("llm_endpoints") or []:
        if isinstance(row, dict) and row.get("id"):
            stored[str(row["id"])] = row
    rows = []
    for default in LLM_ENDPOINT_DEFAULTS:
        row = copy.deepcopy(default)
        row.update(copy.deepcopy(stored.pop(default["id"], {}) or {}))
        row["id"] = default["id"]
        row["builtin"] = True
        row.setdefault("kind", default["kind"])
        rows.append(row)
    for row in stored.values():
        row = copy.deepcopy(row)
        row.setdefault("kind", "openai")
        row["builtin"] = False
        rows.append(row)
    return rows


def _find_llm_endpoint(data, endpoint_id):
    endpoint_id = str(endpoint_id or "").strip()
    if not endpoint_id:
        return None
    for row in _llm_endpoint_rows((data or {}).get("settings") or {}):
        if str(row.get("id")) == endpoint_id:
            return row
    return None


def _endpoint_api_key(row, base):
    key = str((row or {}).get("api_key") or "")
    if not key and (row or {}).get("id") == "runninghub":
        key, _source = secrets.resolve_runninghub_key(base or {})
    return key


def _endpoint_public(row, base):
    key = _endpoint_api_key(row, base)
    return {
        "id": row.get("id"),
        "name": row.get("name") or row.get("id"),
        "base_url": row.get("base_url") or "",
        "kind": row.get("kind") or "openai",
        "builtin": bool(row.get("builtin")),
        "api_key_set": bool(key),
        "api_key_masked": secrets.mask_secret(key),
    }


def _effective_llm_config(base, data=None):
    """执行底座 LLM 的有效配置：按 endpoint_id 解析地址与 Key。"""
    llm = copy.deepcopy((base or {}).get("llm") or {})
    endpoint_id = str(llm.get("endpoint_id") or "").strip()
    row = _find_llm_endpoint(data, endpoint_id) if (data and endpoint_id) else None
    if row and (row.get("kind") or "openai") != "comfyui":
        llm["endpoint_id"] = endpoint_id
        llm["base_url"] = str(row.get("base_url") or "").strip()
        llm["api_key"] = _endpoint_api_key(row, base)
        llm["engine"] = "runninghub" if endpoint_id == "runninghub" else "lmstudio"
        if endpoint_id == "runninghub" and not llm.get("model"):
            llm["model"] = DEFAULT_ENHANCER_MODEL
        return llm
    engine = str(llm.get("engine") or "").strip().lower()
    if engine not in ("runninghub", "lmstudio"):
        engine = "runninghub" if "llm.runninghub.cn" in str(llm.get("base_url") or "") else "lmstudio"
    llm["engine"] = engine
    llm.setdefault("endpoint_id", "runninghub" if engine == "runninghub" else "lmstudio")
    if engine == "runninghub":
        llm["base_url"] = RUNNINGHUB_LLM_URL
        key, _source = secrets.resolve_runninghub_key(base or {})
        if key:
            llm["api_key"] = key
        if not llm.get("model"):
            llm["model"] = DEFAULT_ENHANCER_MODEL
    return llm


def _probe_llm_chat(cfg, timeout=8.0):
    """真实对话探测：/models 不校验 Key，必须发一次最小对话才能确认可用。"""
    try:
        client = llm_gateway.LLMClient(
            cfg, timeout=max(5.0, min(float(timeout or 8), 30.0)))
        client.chat([{"role": "user", "content": "只回复两个字母：OK"}], max_tokens=64)
        return True, ""
    except Exception as exc:  # noqa: BLE001 - 诊断接口需要回传所有错误
        return False, str(exc)[:400]


def _quick_llm(base, data=None):
    cfg = _effective_llm_config(base, data)
    context = {"base_url": str(cfg.get("base_url") or ""),
               "model": str(cfg.get("model") or "")}
    if not cfg.get("base_url"):
        return {"configured": False, "ok": False, "error": "未配置 LLM 地址",
                "models": [], **context}
    client = llm_gateway.LLMClient(cfg, timeout=2.5)
    started = time.time()
    try:
        models = client.list_models(timeout=2.5)
    except llm_gateway.LLMError as exc:
        return {"configured": True, "ok": False, "error": str(exc),
                "models": [], **context}
    passed, chat_error = _probe_llm_chat(cfg, 8)
    latency = int((time.time() - started) * 1000)
    if not passed:
        return {"configured": True, "ok": False,
                "error": "对话测试失败：%s" % chat_error,
                "models": models[:50], "latency_ms": latency, **context}
    return {
        "configured": True, "ok": True, "error": "",
        "models": models[:50],
        "latency_ms": latency,
        **context,
    }


def _public_base(base):
    out = copy.deepcopy(base or {})
    comfy = out.setdefault("comfyui", {})
    if comfy.get("dir"):
        comfy["dir"] = paths.relative(paths.resolve(str(comfy["dir"])))
    llm = out.setdefault("llm", {})
    engine = str(llm.get("engine") or "").strip().lower()
    if engine not in ("runninghub", "lmstudio"):
        engine = "runninghub" if "llm.runninghub.cn" in str(llm.get("base_url") or "") else "lmstudio"
    llm["engine"] = engine
    llm["endpoint_id"] = str(llm.get("endpoint_id") or (
        "runninghub" if engine == "runninghub" else "lmstudio"))
    llm_key = llm.pop("api_key", "") or ""
    llm["api_key_set"] = bool(llm_key)
    llm["api_key_masked"] = secrets.mask_secret(llm_key)
    search = llm.setdefault("search", {})
    search_key = search.pop("api_key", "") or ""
    search["api_key_set"] = bool(search_key)
    search["api_key_masked"] = secrets.mask_secret(search_key)
    rh = out.setdefault("runninghub", {})
    status = secrets.runninghub_key_status({"runninghub": rh})
    rh["api_key"] = ""
    rh["api_key_set"] = status["configured"]
    rh["api_key_masked"] = status["masked"]
    rh["api_key_source"] = status["source"]
    return out


def _public_port(port, data):
    out = copy.deepcopy(port)
    client = out.setdefault("updream_client", {})
    key = client.pop("api_key", "") or ""
    client["api_key_set"] = bool(key)
    client["api_key_masked"] = secrets.mask_secret(key)
    out["bound"] = workflow_repo.port_workflows(out, data)
    return out


def _updream_cli_path(settings):
    """updream CLI 路径：显式设置 > wan3 平台配置 > 自动探测默认安装位置/PATH。"""
    settings = settings or {}
    explicit = str(settings.get("updream_cli_path") or "").strip()
    if explicit:
        return paths.resolve(explicit)
    wan3 = settings.get("updream_wan3")
    if isinstance(wan3, dict):
        path = str(wan3.get("cli") or "").strip()
        if path:
            return paths.resolve(path)
    return cli_models.resolve_cli("")


def _updream_cli_status(settings):
    path = _updream_cli_path(settings)
    configured = str((settings or {}).get("updream_cli_path") or "").strip()
    return {"configured": configured, "path": path,
            "exists": bool(path and os.path.exists(path))}


def _json_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# ---------------- CLI 模型映射冒烟校验 ----------------

SMOKE_SYSTEM_PROMPT = """你是 UP-ComfyUI 的 CLI 模型映射校验器。
你只做静态映射校验：不要生成、不要调用任何付费接口、不要建议实际出图出片。
根据「注册表映射」和「CLI 实时元数据」判断该模型是否可以被调度。
生成模式含义：t2i=文生图，i2i=图生图，t2v=文生视频，i2v=图生视频，firstlast=首尾帧，ref2v=参考生视频，video_edit=视频编辑。
必须逐项检查：
1. 端点/模型在实时元数据中存在，输出类型与注册 type 一致；
2. 实时 task 与注册 generate_types 兼容；
3. 实时 required 参数能被该模式的输入满足（文本/图片/视频/音频）；缺少必需素材或模式不支持时判失败；
4. 注册 defaults 的 resolution / duration / aspect_ratio 在实时 options 或数值范围内；
5. 注册的参考素材上限不低于实时必需输入数量；
6. 已下架（Deprecated/已下架）直接判失败；
7. 不确定时保守判失败。
只输出一个 JSON 对象，不要 Markdown：
{"pass": true 或 false, "confidence": 0 到 1, "summary": "不超过 80 字", "issues": ["问题"], "suggestions": ["建议"]}"""


def _smoke_compact(model, live):
    """压缩注册表与实时元数据，避免默认提示词等长文本占用上下文。"""
    def short(value, limit=160):
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return text[:limit]

    registry = {
        key: model.get(key) for key in (
            "key", "platform", "type", "label", "cli_model", "generate_types",
            "resolutions", "durations", "supports_audio", "max_reference_images",
            "max_reference_videos", "max_reference_audios", "defaults", "enabled")
        if model.get(key) not in (None, "", [], {})
    }
    if model.get("notes"):
        registry["notes"] = short(model["notes"], 200)
    live_summary = {
        key: live.get(key) for key in (
            "endpoint", "model", "name_cn", "name_en", "task", "output_type",
            "category", "label", "type", "generate_types", "resolutions",
            "durations", "max_reference_images", "max_reference_videos",
            "max_reference_audios", "supports_audio", "defaults")
        if live.get(key) not in (None, "", [], {})
    }
    params = []
    for item in live.get("params") or []:
        if not isinstance(item, dict):
            continue
        row = {key: item.get(key) for key in (
            "key", "type", "required", "min", "max", "step", "maxItems")
            if item.get(key) is not None}
        options = item.get("options") or []
        if options:
            row["options"] = [str(value)[:60] for value in options[:30]]
        if item.get("default") not in (None, ""):
            row["default"] = short(item["default"], 120)
        params.append(row)
    if params:
        live_summary["params"] = params[:40]
    return registry, live_summary


# ---------------- AI 诊断助手 ----------------

DIAG_SYSTEM_PROMPT = """你是 UPdream ComfyUI 控制台内置的「AI 诊断助手」。
你只能依据下面提供的健康快照和最近日志做判断，不要编造不存在的信息。
回答要求：
1. 先用一句话给出最可能的原因或结论；
2. 再用编号列出排查/解决步骤，尽量具体到端口、路径、配置项；
3. 如果信息不足，只追问一个最关键的问题；
4. 需要重启或停止 ComfyUI / 端口时，提示用户点击页面上的快捷操作按钮（执行前会二次确认），不要声称你已经执行过操作；
5. 不要输出任何密钥、Token；不要建议修改系统级文件；
6. 用简体中文回答，保持简洁。"""

_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{6,}"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9_\-\.]{8,}", re.I),
    re.compile(
        r"((?:api[_-]?key|access[_-]?token|secret)\s*[\"']?\s*[:=]\s*[\"']?)"
        r"[A-Za-z0-9_\-\.]{6,}", re.I),
)


def _diag_secret_values(base, data):
    values = set()
    llm = (base or {}).get("llm") or {}
    if llm.get("api_key"):
        values.add(str(llm["api_key"]))
    for row in (data or {}).get("settings", {}).get("llm_endpoints") or []:
        if isinstance(row, dict) and row.get("api_key"):
            values.add(str(row["api_key"]))
    try:
        key, _source = secrets.resolve_runninghub_key(base or {})
        if key:
            values.add(str(key))
    except Exception:
        pass
    return [value for value in values if len(value) >= 6]


def _diag_redact(text, secret_values):
    out = str(text or "")
    for value in secret_values or []:
        out = out.replace(value, "***")
    out = _SECRET_PATTERNS[0].sub("sk-***", out)
    out = _SECRET_PATTERNS[1].sub(lambda m: m.group(1) + "***", out)
    out = _SECRET_PATTERNS[2].sub(lambda m: m.group(1) + "***", out)
    return out


def _diag_recent_logs(max_files=4, per_file_lines=80, limit_chars=12000):
    """读取 data/logs 下最近的日志尾部，供诊断助手参考。"""
    log_dir = port_process.LOG_DIR
    if not os.path.isdir(log_dir):
        return {"files": [], "text": ""}
    entries = []
    for name in os.listdir(log_dir):
        path = os.path.join(log_dir, name)
        if os.path.isfile(path) and name.lower().endswith(".log"):
            try:
                entries.append((os.path.getmtime(path), name, path))
            except OSError:
                continue
    entries.sort(reverse=True)
    chunks = []
    used = []
    for _mtime, name, path in entries[:max_files]:
        try:
            with open(path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 80000))
                raw = fh.read().decode("utf-8", "replace")
        except OSError:
            continue
        lines = raw.splitlines()[-per_file_lines:]
        if not lines:
            continue
        chunks.append("### %s（最近 %d 行）\n%s" % (name, len(lines), "\n".join(lines)))
        used.append(name)
    text = "\n\n".join(chunks)
    if len(text) > limit_chars:
        text = "…（更早日志已省略）\n" + text[-limit_chars:]
    return {"files": used, "text": text}


class Console:
    def __init__(self, store=None, migration=None):
        self.store = store or config_store.ConfigStore()
        self.migration = migration or {}
        self.started_at = time.time()
        # 由 admin_server 注入：停止 8010 控制台自身（终止服务时使用）
        self.request_shutdown = None
        # 按配置自动加入 P2P 算力共享网络（默认关闭）
        try:
            p2p_share.ensure_started()
        except Exception:
            pass

    # ---------------- 基础 ----------------

    def health(self):
        app_version = ""
        try:
            with open(os.path.join(paths.BASE_DIR, "upcomfyui_version.json"),
                      "r", encoding="utf-8") as fh:
                app_version = str(json.load(fh).get("version") or "")
        except Exception:
            pass
        return {
            "ok": True,
            "name": "UpComfyUI 网关控制台",
            "version": "2.0.0-p0",
            "app_version": app_version,
            "time": schema.now_iso(),
            "uptime_s": int(time.time() - self.started_at),
            "config_path": self.store.path,
            "base_dir": paths.BASE_DIR,
            "config_version": self.store.read().get("version", 1),
        }

    def update_check(self, force=False):
        """检查 GitHub main 是否有新提交。"""
        from updream_core import updater
        try:
            return updater.check(force=bool(force))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def update_apply(self):
        """下载 GitHub main 并覆盖程序代码（保留配置、数据与运行时）。"""
        from updream_core import updater
        try:
            return updater.apply_update()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def system_comfyui(self):
        """托盘「打开ComfyUI」：返回配置地址与运行状态。"""
        try:
            data = self.store.read()
            base = data.get("base") or {}
            url = str((base.get("comfyui") or {}).get("url") or "").strip().rstrip("/")
            if not url:
                return {"ok": False, "url": "", "running": False,
                        "error": "未配置 ComfyUI 地址"}
            probe = comfy_client.probe(url, 2.0)
            return {"ok": True, "url": url, "running": bool(probe.get("ok"))}
        except Exception as exc:
            return {"ok": False, "url": "", "running": False, "error": str(exc)}

    def free_comfyui_memory(self):
        """托盘「清理ComfyUI显存占用」：调用 ComfyUI /free。"""
        info = self.system_comfyui()
        if not info.get("url"):
            return {"ok": False, "error": info.get("error") or "未配置 ComfyUI 地址"}
        if not info.get("running"):
            return {"ok": False, "error": "ComfyUI 未运行，无法清理显存"}
        try:
            comfy_client.ComfyClient(info["url"], timeout=10).free_memory(10)
            return {"ok": True, "url": info["url"], "message": "ComfyUI 显存已清理"}
        except Exception as exc:
            return {"ok": False, "error": "清理失败：%s" % exc}

    def free_llm_memory(self):
        """托盘「清理本地LLM显存占用」：卸载 LM Studio 已加载模型。"""
        try:
            data = self.store.read()
            settings = data.get("settings") or {}
            lm_cfg = dict(settings.get("prompt_enhancer_lmstudio") or {})
            base_url = str(lm_cfg.get("base_url") or "").strip().rstrip("/")
            # 「本地 LLM」只认本机地址，配置成云端时回落到 LM Studio 默认端口
            if not re.match(r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?",
                            base_url, re.I):
                base_url = "http://127.0.0.1:1234/v1"
            api = base_url[:-3] if base_url.endswith("/v1") else base_url
            try:
                with urllib.request.urlopen(api + "/api/v0/models", timeout=3) as resp:
                    payload = json.loads(resp.read().decode("utf-8", "replace"))
            except Exception:
                return {"ok": True, "skipped": True, "models": [],
                        "message": "LM Studio 未运行，无需清理"}
            loaded = []
            for item in (payload or {}).get("data") or []:
                state = str(item.get("state") or "").strip().lower()
                mid = str(item.get("id") or "").strip()
                if mid and state in ("loaded", "loading"):
                    loaded.append(mid)
            if not loaded:
                return {"ok": True, "skipped": True, "models": [],
                        "message": "没有已加载的本地模型"}
            import prompt_enhancer as enhancer
            if not enhancer._lms_exe(lm_cfg):
                return {"ok": False, "models": loaded,
                        "error": "未找到 lms 命令，请在设置中填写 LM Studio lms 路径"}
            failures = []
            for model in loaded:
                rc, out = enhancer._lms_run(lm_cfg, ["unload", model], timeout=60)
                if rc != 0:
                    failures.append({"model": model, "error": (out or "")[:200]})
            if failures:
                return {"ok": False, "models": loaded, "failures": failures,
                        "error": "有 %d 个模型卸载失败" % len(failures)}
            return {"ok": True, "models": loaded,
                    "message": "已清理 %d 个本地模型显存" % len(loaded)}
        except Exception as exc:
            return {"ok": False, "error": "清理失败：%s" % exc}

    def snapshot(self):
        data = self.store.read()
        return {
            "version": data.get("version", 1),
            "base": _public_base(data.get("base")),
            "ports": [_public_port(p, data) for p in data.get("ports") or []],
            "templates": data.get("templates") or {},
            "registry": data.get("registry") or {},
            "migration": data.get("migration") or {},
            "issues": schema.validate_config(data),
            "workflow_count": len(data.get("workflows") or []),
            "config_path": self.store.path,
            "backup_exists": os.path.exists(self.store.backup_path),
            "backup_path": self.store.backup_path,
        }

    def overview(self):
        data = self.store.read()
        base = data.get("base") or {}
        ports = data.get("ports") or []
        summaries = workflow_repo.list_summaries(data)
        issues = schema.validate_config(data)
        rh_status = secrets.runninghub_key_status(base)

        port_probes = {}
        comfy_probe = {}
        llm_probe = {}
        comfy_start = port_process.comfy_start_state(base.get("comfyui") or {})
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = {}
            for port in ports:
                if port.get("enabled", True):
                    futures[("port", str(port.get("id")))] = pool.submit(
                        _probe_port, port.get("id"), 1.5)
            futures[("comfy", "")] = pool.submit(
                comfy_client.probe, (base.get("comfyui") or {}).get("url", ""), 2.0)
            futures[("llm", "")] = pool.submit(_quick_llm, base, data)
            for (kind, key), future in futures.items():
                try:
                    value = future.result()
                except Exception as exc:
                    value = {"ok": False, "error": str(exc)}
                if kind == "port":
                    port_probes[key] = value
                elif kind == "comfy":
                    comfy_probe = value
                elif kind == "llm":
                    llm_probe = value

        comfy_probe["starting"] = bool(comfy_start.get("starting")) and not comfy_probe.get("ok")
        comfy_probe["starting_elapsed_s"] = (
            comfy_start.get("elapsed_s") if comfy_probe["starting"] else 0)
        port_rows = []
        warnings = list(issues)
        for port in ports:
            pid = str(port.get("id"))
            probe = port_probes.get(pid, {"online": False, "error": "未启用"})
            bound = workflow_repo.port_workflows(port, data)
            backends = port.get("backends") or {}
            cloud_cfg = {}
            if bound["cloud"]["exists"]:
                wf = workflow_repo.find(data, bound["cloud"]["id"])
                entry = (data.get("registry") or {}).get(bound["cloud"]["id"]) or {}
                cloud_cfg = workflow_repo.effective_cloud_config(wf, entry)
            cloud_ready = bool(backends.get("cloud")) and bool(cloud_cfg.get("workflow_id"))
            port_rows.append({
                "id": pid,
                "label": port.get("label", ""),
                "enabled": port.get("enabled", True),
                "type": port.get("type", "video"),
                "protocol": port.get("protocol", ""),
                "backends": {
                    "local": bool(backends.get("local")),
                    "cloud": bool(backends.get("cloud")),
                    "cli": bool(backends.get("cli")),
                },
                "bound": bound,
                "cloud_ready": cloud_ready and rh_status["configured"],
                "online": probe.get("online", False),
                "probe_error": probe.get("error", ""),
                "runtime": probe.get("status") or {},
                "enhancer": port.get("enhancer") or {},
                "upscale": port.get("upscale") or {},
                "interp": port.get("interp") or {},
                "long_video": port.get("long_video") or {},
                "updream_client": _public_port(port, data).get("updream_client") or {},
            })
            if backends.get("cloud") and not cloud_cfg.get("workflow_id"):
                warnings.append({
                    "level": "error", "code": "E_PORT_RH_ID",
                    "message": "端口 %s 勾选云端，但绑定的云端工作流缺少 RunningHub 工作流 ID" % pid,
                    "target": pid,
                })
            if backends.get("cloud") and not rh_status["configured"]:
                warnings.append({
                    "level": "warning", "code": "E_RH_KEY",
                    "message": "端口 %s 勾选云端，但 RunningHub API Key 未配置" % pid,
                    "target": pid,
                })
            if (backends.get("local") and not comfy_probe.get("ok")
                    and not comfy_probe.get("starting")):
                warnings.append({
                    "level": "warning", "code": "E_COMFY_OFFLINE",
                    "message": "端口 %s 勾选本地，但 ComfyUI 当前不可达" % pid,
                    "target": pid,
                })
            if port.get("enabled", True) and not probe.get("online"):
                warnings.append({
                    "level": "info", "code": "E_PORT_OFFLINE",
                    "message": "端口 %s 当前未监听（可能未启动）" % pid,
                    "target": pid,
                })

        counts = {"total": len(summaries), "video": 0, "image": 0,
                  "comfyui": 0, "runninghub": 0, "updream_cli": 0, "archived": 0,
                  "missing_files": 0}
        for item in summaries:
            counts[item["type"]] = counts.get(item["type"], 0) + 1
            counts[item["backend"]] = counts.get(item["backend"], 0) + 1
            if item["archived"]:
                counts["archived"] += 1
            if not item["file_ok"]:
                counts["missing_files"] += 1
                warnings.append({
                    "level": "error", "code": "E_WF_FILE",
                    "message": "工作流「%s」的文件缺失" % item["name"],
                    "target": item["id"],
                })

        seen = set()
        deduped = []
        for issue in warnings:
            key = (issue.get("code"), issue.get("target"), issue.get("message"))
            if key not in seen:
                seen.add(key)
                deduped.append(issue)

        return {
            "generated_at": schema.now_iso(),
            "config": {
                "version": data.get("version", 1),
                "path": self.store.path,
                "backup_exists": os.path.exists(self.store.backup_path),
                "backup_path": self.store.backup_path,
                "migration": data.get("migration") or {},
                "port_count": len(ports),
                "workflow_count": counts["total"],
            },
            "bases": {
                "comfyui": comfy_probe,
                "llm": llm_probe,
                "runninghub": {
                    "base_url": (base.get("runninghub") or {}).get("base_url", ""),
                    "api_key": rh_status,
                },
            },
            "ports": port_rows,
            "workflows": counts,
            "warnings": deduped,
        }

    # ---------------- 工作流 ----------------

    def workflows(self, query):
        data = self.store.read()
        items = workflow_repo.list_summaries(data)
        wf_type = (query.get("type") or [""])[0]
        source = (query.get("source") or [""])[0]
        keyword = (query.get("q") or [""])[0].strip().lower()
        archived = (query.get("archived") or [""])[0]
        out = []
        for item in items:
            if wf_type and item["type"] != wf_type:
                continue
            if source and item["backend"] != source:
                continue
            if archived == "0" and item["archived"]:
                continue
            if archived == "1" and not item["archived"]:
                continue
            if keyword and keyword not in (item["name"] + " " + item["id"]).lower():
                continue
            out.append(item)
        return {"workflows": out, "total": len(out)}

    def workflow_detail(self, workflow_id):
        data = self.store.read()
        wf = workflow_repo.find(data, workflow_id)
        if not wf:
            raise ApiError(404, "工作流不存在：%s" % workflow_id)
        entry = (data.get("registry") or {}).get(workflow_id) or {}
        summary = workflow_repo.summarize(wf, entry)
        detail = {
            "workflow": wf,
            "registry": entry,
            "summary": summary,
            "ports": [p.get("id") for p in data.get("ports") or []
                      if workflow_id in ((p.get("default_workflow") or {}).get("local"),
                                         (p.get("default_workflow") or {}).get("cloud"))],
            "file_inspect": None,
            "tuning": workflow_tuning.schema(workflow_id),
            "tuning_settings": entry.get("tuning") or {},
        }
        wf_file = wf.get("workflow_file")
        if wf_file:
            detail["file_inspect"] = self._inspect_workflow_file(wf_file)
        node_options = {"": self._workflow_node_options(wf.get("workflow_file"))}
        for name, variant in (wf.get("variants") or {}).items():
            node_options[str(name)] = self._workflow_node_options(
                (variant or {}).get("workflow_file"))
        detail["node_options"] = node_options
        return detail

    def _workflow_node_options(self, rel_path):
        """读取工作流文件里的节点与输入字段，供映射槽位下拉选择。"""
        if not rel_path:
            return []
        absolute = paths.resolve(rel_path)
        if not os.path.exists(absolute):
            return []
        if os.path.getsize(absolute) > 30 * 1024 * 1024:
            return []
        try:
            with open(absolute, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, json.JSONDecodeError):
            return []
        nodes = []
        if isinstance(raw, dict) and isinstance(raw.get("nodes"), list):
            for node in raw["nodes"]:
                if not isinstance(node, dict):
                    continue
                nodes.append({
                    "id": str(node.get("id") or ""),
                    "class_type": str(node.get("type") or ""),
                    "title": str(node.get("title") or node.get("type") or ""),
                    "inputs": [],
                })
        elif isinstance(raw, dict):
            for node_id, node in raw.items():
                if not isinstance(node, dict) or not node.get("class_type"):
                    continue
                inputs = node.get("inputs") or {}
                meta = node.get("_meta") or {}
                nodes.append({
                    "id": str(node_id),
                    "class_type": str(node["class_type"]),
                    "title": str(meta.get("title") or node["class_type"]),
                    "inputs": [str(key) for key in inputs.keys()][:80],
                })

        def sort_key(node):
            try:
                return (0, int(node["id"]))
            except (TypeError, ValueError):
                return (1, node["id"])

        nodes.sort(key=sort_key)
        return nodes[:400]

    def _inspect_workflow_file(self, rel_path):
        absolute = paths.resolve(rel_path)
        if not os.path.exists(absolute):
            return {"ok": False, "error": "文件不存在：%s" % rel_path}
        if os.path.getsize(absolute) > 30 * 1024 * 1024:
            return {"ok": False, "error": "文件过大，暂不解析"}
        try:
            with open(absolute, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            return {"ok": False, "error": "JSON 解析失败：%s" % exc}
        nodes = data.get("nodes") if isinstance(data, dict) else None
        is_api_format = True
        if isinstance(nodes, list):
            is_api_format = False
            count = len(nodes)
        elif isinstance(data, dict):
            count = len([k for k, v in data.items()
                         if isinstance(v, dict) and "class_type" in v])
        else:
            count = 0
        class_types = {}
        if isinstance(data, dict) and is_api_format:
            for node in data.values():
                if isinstance(node, dict) and node.get("class_type"):
                    cls = node["class_type"]
                    class_types[cls] = class_types.get(cls, 0) + 1
        return {
            "ok": True,
            "format": "api" if is_api_format else "ui",
            "node_count": count,
            "class_types": dict(sorted(class_types.items(), key=lambda kv: -kv[1])[:30]),
            "size": os.path.getsize(absolute),
        }

    def rename_workflow(self, workflow_id, body):
        name = (body.get("name") or "").strip()
        if not name:
            raise ApiError(400, "名称不能为空")
        self.store.rename_workflow(workflow_id, name)
        return {"ok": True, "id": workflow_id, "name": name}

    def archive_workflow(self, workflow_id, body):
        archived = bool(body.get("archived"))
        self.store.set_workflow_flags(workflow_id, archived=archived)
        return {"ok": True, "id": workflow_id, "archived": archived}

    def delete_workflow(self, workflow_id):
        data = self.store.read()
        wf = workflow_repo.find(data, workflow_id)
        if not wf:
            raise ApiError(404, "工作流不存在：%s" % workflow_id)
        used_by = []
        for port in data.get("ports") or []:
            default = port.get("default_workflow") or {}
            if workflow_id in (default.get("local"), default.get("cloud"), default.get("cli")):
                used_by.append(str(port.get("id")))
        if used_by:
            raise ApiError(400, "端口 %s 正在使用该工作流，请先在端口管理里解绑" % "、".join(used_by))
        self.store.delete_workflow(workflow_id)
        return {"ok": True, "id": workflow_id}

    def repair_rtx(self):
        """检查并部署 RTX 超分/补帧所需的节点、nvvfx 依赖与工作流。"""
        return rtx_repair.repair(self.store.read())

    def repair_workflow(self, workflow_id):
        """一键修复本地工作流：补齐工作流文件、模型与自定义节点。"""
        return workflow_repair.start_repair(self.store.read(), workflow_id)

    def repair_status(self, job_id=""):
        return workflow_repair.job_status(job_id)

    # ---------------- 首次初始化 / 工作流探测 ----------------

    def setup_status(self):
        return setup_wizard.status(self.store)

    def setup_apply(self, body):
        return setup_wizard.apply(self.store, body)

    def setup_launch(self, body):
        return updream_client.launch(self.store.read().get("settings") or {},
                                     (body or {}).get("path") or "")

    def workflow_scan(self, body):
        body = body or {}
        return workflow_sync.scan(
            import_new=bool(body.get("import", True)),
            bind_ports=bool(body.get("bind_ports", True)),
            sync_updream=bool(body.get("sync_updream", True)),
            start_ports=bool(body.get("start_ports", True)),
            use_llm=bool(body.get("use_llm", False)),
            source=str(body.get("source") or "manual"))

    def workflow_scan_status(self):
        return workflow_sync.status()

    def updream_configs(self):
        settings = self.store.read().get("settings") or {}
        return updream_client.list_api_configs(settings=settings)

    def updream_status(self):
        settings = self.store.read().get("settings") or {}
        status = updream_client.status(settings)
        status["cli"] = _updream_cli_status(settings)
        return status

    def updream_restart(self):
        settings = self.store.read().get("settings") or {}
        return updream_client.restart_client(settings)

    def longvideo_tasks(self):
        return longvideo_queue.list_tasks()

    def longvideo_submit(self, body):
        body = body or {}
        port_id = str(body.get("port") or "").strip()
        data = self.store.read()
        port = next((item for item in (data.get("ports") or [])
                     if str(item.get("id")) == port_id), None)
        if not port:
            raise ApiError(400, "请选择运行端口")
        if not port.get("enabled", True):
            raise ApiError(400, "端口 %s 已停用" % port_id)
        if (port.get("type") or "video") != "video":
            raise ApiError(400, "端口 %s 不是视频端口" % port_id)
        try:
            duration = int(body.get("duration") or 5)
        except (TypeError, ValueError):
            duration = 5
        duration = max(1, min(duration, 60))
        try:
            task = longvideo_queue.submit(
                port_id, port.get("label") or "", body.get("prompt"), duration,
                str(body.get("ratio") or "16:9"))
        except ValueError as exc:
            raise ApiError(400, str(exc))
        return {"ok": True, "task": task}

    def longvideo_cancel(self, task_id):
        return {"ok": True, "task": longvideo_queue.cancel(task_id)}

    def longvideo_clear(self):
        return {"ok": True, "removed": longvideo_queue.clear_finished()}

    def updream_detect(self, body=None):
        if (body or {}).get("cli"):
            return {"ok": True, "path": cli_models.resolve_cli("")}
        settings = self.store.read().get("settings") or {}
        return {"ok": True, "path": updream_client.detect_exe(settings)}

    def save_updream_path(self, body):
        body = body or {}
        path = paths.store(str(body.get("path") or "").strip())
        cli_path = paths.store(str(body.get("cli") or "").strip())

        def mutator(data):
            settings = data.setdefault("settings", {})
            if "path" in body:
                settings["updream_client_path"] = path
            if "cli" in body:
                settings["updream_cli_path"] = cli_path
                wan3 = settings.get("updream_wan3")
                if not isinstance(wan3, dict):
                    wan3 = {}
                wan3["cli"] = cli_path
                settings["updream_wan3"] = wan3

        self.store.mutate(mutator)
        settings = self.store.read().get("settings") or {}
        return {"ok": True, "path": path,
                "exists": bool(path and os.path.isfile(paths.resolve(path))),
                "cli": _updream_cli_status(settings),
                "status": updream_client.status(settings)}

    def _ports_with_updream_model(self, data):
        """给端口副本注入其绑定的 UPdream 模型，用于同步 Updream 的 API 配置。

        provider / model / endpoint_id 都跟模型条目走：模型 key 即 Updream 的
        model 名（也是 endpoint_id）。端口自己配了 updream_client 的字段优先。
        """
        template_file = self._load_interface_json(
            "mapping_templates.json", {"version": 0, "models": {}, "selected_models": {}})
        models = template_file.get("models") or {}
        selected = template_file.get("selected_models") or {}
        out = []
        for port in data.get("ports") or []:
            item = dict(port)
            picked = adapters.select_updream_model(port, models, selected)
            key = str(picked.get("key") or "")
            model = picked.get("model") or {}
            client = dict(item.get("updream_client") or {})
            if key:
                if model.get("provider"):
                    client["provider"] = str(model["provider"])
                client["model_name"] = client.get("model_name") or key
                client["endpoint_id"] = client.get("endpoint_id") or \
                    str(model.get("endpoint_id") or key)
            if not client.get("api_key"):
                client["api_key"] = updream_client.port_api_key(
                    port, data.get("base") or {})
            if client:
                item["updream_client"] = client
            out.append(item)
        entry_port = str(p2p_share.load_config().get("entry_port") or 8099)
        if not any(str(item.get("id")) == entry_port for item in out):
            out.insert(0, {
                "id": entry_port,
                "label": "P2P 共享算力",
                "enabled": True,
                "type": "video",
                "updream_model": "sed2",
                "updream_client": {
                    "provider": "seedance",
                    "model_name": "sed2",
                    "endpoint_id": "sed2",
                    "api_key": "local-%s" % entry_port,
                    "notes": "P2P 共享算力入口：参数可传，任务自动分发给开启共享的节点",
                },
            })
        return out

    def import_updream(self):
        """只新增端口对应的 Updream API 配置，已存在的跳过，完成后重启客户端。"""
        data = self.store.read()
        settings = data.get("settings") or {}
        result = updream_client.import_ports(
            self._ports_with_updream_model(data), settings=settings)
        if result.get("ok"):
            result["client"] = updream_client.restart_client(settings)
        return result

    def reset_updream(self):
        """清空 Updream 全部 API 配置，再按当前端口重建，完成后重启客户端。"""
        data = self.store.read()
        settings = data.get("settings") or {}
        result = updream_client.reset_ports(
            self._ports_with_updream_model(data), settings=settings)
        if result.get("ok"):
            result["client"] = updream_client.restart_client(settings)
        return result

    def update_workflow_backends(self, workflow_id, body):
        """局部更新工作流 backend 元数据（工作流库页用）。"""
        def mutator(data):
            registry = data.setdefault("registry", {}).setdefault(workflow_id, {})
            backends = registry.setdefault("backends", {})
            if "local_enabled" in body:
                backends.setdefault("local", {})["enabled"] = bool(body["local_enabled"])
            if "cloud_enabled" in body:
                backends.setdefault("cloud", {})["enabled"] = bool(body["cloud_enabled"])
            if "runninghub_workflow_id" in body:
                backends.setdefault("cloud", {})["runninghub_workflow_id"] = str(
                    body.get("runninghub_workflow_id") or "").strip()
            if "endpoint_type" in body:
                backends.setdefault("cloud", {})["endpoint_type"] = str(
                    body.get("endpoint_type") or "workflow").strip()
            if "instance_type" in body:
                backends.setdefault("cloud", {})["instance_type"] = str(
                    body.get("instance_type") or "default").strip()
            registry["updated_at"] = schema.now_iso()
            return copy.deepcopy(registry)
        result = self.store.mutate(mutator)
        return {"ok": True, "registry": result}

    def update_workflow_capabilities(self, workflow_id, body):
        """手动覆盖工作流能力：参考素材上限、长视频与编辑开关。"""
        body = body or {}
        data = self.store.read()
        wf = workflow_repo.find(data, workflow_id)
        if not wf:
            raise ApiError(404, "工作流不存在：%s" % workflow_id)

        def num(field):
            try:
                return max(0, min(99, int(body.get(field) or 0)))
            except (TypeError, ValueError):
                raise ApiError(400, "%s 必须是 0-99 的整数" % field)

        def mutator(data):
            registry = data.setdefault("registry", {}).setdefault(workflow_id, {})
            caps = registry.setdefault("capabilities", {})
            for field in ("max_images", "max_audios", "max_videos"):
                if field in body:
                    caps[field] = num(field)
            for field in ("long_video", "edit"):
                if field in body:
                    caps[field] = bool(body[field])
            if (wf.get("type") or "video") == "image":
                caps["long_video"] = False
            registry["updated_at"] = schema.now_iso()
            return copy.deepcopy(registry)

        registry = self.store.mutate(mutator)
        return {"ok": True, "registry": registry,
                "capabilities": registry.get("capabilities") or {}}

    def update_workflow_tuning(self, workflow_id, body):
        """保存内置工作流的质量/速度调节；只影响采样参数，不动分辨率与比例。"""
        body = body or {}
        schema_def = workflow_tuning.schema(workflow_id)
        if not schema_def:
            raise ApiError(400, "该工作流没有专属调节项")
        data = self.store.read()
        if not workflow_repo.find(data, workflow_id):
            raise ApiError(404, "工作流不存在：%s" % workflow_id)
        incoming = body.get("values")
        values = workflow_tuning.sanitize(
            workflow_id, incoming if isinstance(incoming, dict) else {})
        try:
            level = int(body.get("level") or workflow_tuning.DEFAULT_LEVEL)
        except (TypeError, ValueError):
            level = workflow_tuning.DEFAULT_LEVEL
        level = max(1, min(workflow_tuning.LEVEL_COUNT, level))

        def mutator(data):
            registry = data.setdefault("registry", {}).setdefault(workflow_id, {})
            tuning = registry.setdefault("tuning", {})
            tuning["level"] = level
            tuning["values"] = values
            tuning["updated_at"] = schema.now_iso()
            return copy.deepcopy(tuning)

        tuning = self.store.mutate(mutator)
        return {"ok": True, "workflow": workflow_id, "tuning": tuning,
                "schema": schema_def}

    def update_workflow_mapping(self, workflow_id, body):
        """手动替换基础映射或某个变体的映射槽位。"""
        body = body or {}
        scope = str(body.get("scope") or "").strip()
        mapping = body.get("mapping")
        if not isinstance(mapping, dict):
            raise ApiError(400, "mapping 必须是 JSON 对象")
        data = self.store.read()
        wf = workflow_repo.find(data, workflow_id)
        if not wf:
            raise ApiError(404, "工作流不存在：%s" % workflow_id)
        if scope and not (wf.get("variants") or {}).get(scope):
            raise ApiError(400, "工作流变体不存在：%s" % scope)
        clean = {}
        for key, value in mapping.items():
            if not isinstance(key, str) or not key:
                continue
            if value is None:
                continue
            clean[key] = value.strip() if isinstance(value, str) else value
        old_auto = schema.workflow_capabilities(wf)

        def mutator(data):
            target = workflow_repo.find(data, workflow_id)
            if scope:
                target["variants"][scope]["mapping"] = clean
            else:
                target["mapping"] = clean
            registry = data.setdefault("registry", {}).setdefault(workflow_id, {})
            current = registry.get("capabilities") or {}
            cap_keys = ("max_images", "max_audios", "max_videos", "long_video", "edit")
            if not current or all(current.get(k) == old_auto.get(k) for k in cap_keys):
                registry["capabilities"] = schema.workflow_capabilities(target)
            registry.pop("capabilities_manual", None)
            registry["updated_at"] = schema.now_iso()
            return {"mapping": copy.deepcopy(clean),
                    "capabilities": copy.deepcopy(registry.get("capabilities") or {})}

        result = self.store.mutate(mutator)
        return {"ok": True, **result}

    # ---------------- 端口映射设置（接口标准中间层） ----------------

    @staticmethod
    def _load_interface_json(filename, default):
        try:
            with open(os.path.join(paths.DATA_DIR, filename), "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return default

    @staticmethod
    def _node_sort_key(node_id):
        text = str(node_id or "")
        return (0, int(text)) if text.isdigit() else (1, text)

    @staticmethod
    def _mapping_pairs(mapping):
        """把 legacy mapping 反解为标准槽位展示信息。"""
        detected = {}
        pairs = {
            "prompt": ("prompt_node", "prompt_field"),
            "negative_prompt": ("negative_prompt_node", "negative_prompt_field"),
            "duration": ("duration_node", "duration_field"),
            "seed": ("seed_node", "seed_field"),
            "save": ("save_node", None),
        }
        for slot, (node_key, field_key) in pairs.items():
            node_id = str(mapping.get(node_key) or "").strip()
            if not node_id:
                continue
            item = {"node": node_id}
            field = str(mapping.get(field_key) or "").strip() if field_key else ""
            if field:
                item["field"] = field
            detected[slot] = item
        resolution_node = str(mapping.get("resolution_node") or "").strip()
        if resolution_node:
            item = {"node": resolution_node}
            if mapping.get("resolution_field"):
                item["field"] = str(mapping["resolution_field"])
            if mapping.get("resolution_ratio_field"):
                item["ratio_field"] = str(mapping["resolution_ratio_field"])
            detected["resolution"] = item
        dimension_node = str(mapping.get("dimension_node") or "").strip()
        if dimension_node:
            detected["size"] = {
                "node": dimension_node,
                "width_field": str(mapping.get("width_field") or "width"),
                "height_field": str(mapping.get("height_field") or "height"),
            }
        megapixels_node = str(mapping.get("megapixels_node") or "").strip()
        if megapixels_node:
            detected["megapixels"] = {
                "node": megapixels_node,
                "field": str(mapping.get("megapixels_field") or ""),
            }
        for slot, key in (("reference_images", "ref_image_nodes"),
                          ("reference_videos", "ref_video_nodes"),
                          ("reference_audios", "ref_audio_nodes")):
            nodes = [str(item) for item in (mapping.get(key) or []) if str(item)]
            if nodes:
                detected[slot] = {"nodes": nodes}
        return detected

    @classmethod
    def _workflow_nodes_payload(cls, nodes):
        payload = []
        for node_id in sorted(nodes, key=cls._node_sort_key):
            node = nodes[node_id]
            fields = []
            for name, value in node.get("inputs", {}).items():
                if isinstance(value, (str, int, float, bool)):
                    fields.append({"name": name, "kind": "literal",
                                   "value": str(value)[:160]})
                elif isinstance(value, list) and len(value) == 2:
                    fields.append({"name": name, "kind": "link",
                                   "value": "→ %s" % value[0],
                                   "linked_to": str(value[0])})
            payload.append({
                "id": node_id,
                "class_type": node.get("class_type") or "",
                "title": node.get("title") or "",
                "fields": fields,
            })
        return payload

    @staticmethod
    def _port_workflow_candidates(port, data):
        """端口可用的工作流/CLI 候选，按本地 > 云端 > CLI 排序。"""
        return adapters.build_candidates(data, port)

    def _rh_app_nodes(self, data, wf):
        """读取 RunningHub AI 应用暴露的输入节点；失败返回 (节点, 告警)。"""
        base = data.get("base") or {}
        settings = data.get("settings") or {}
        rh_base = str(settings.get("runninghub_url") or base.get("runninghub_url")
                      or "https://www.runninghub.cn").strip()
        app_id = str(wf.get("workflow_id") or "").strip()
        api_key, _source = secrets.resolve_runninghub_key(base)
        if not app_id:
            return [], "工作流缺少 RunningHub workflow_id，无法读取节点"
        if not api_key:
            return [], "未配置 RunningHub API Key，无法读取节点，请手动填写 nodeId/field"
        url = (rh_base.rstrip("/") + "/api/webapp/apiCallDemo?"
               + urlencode({"apiKey": api_key, "webappId": app_id}))
        try:
            payload = _http_json(url, 15)
        except Exception as exc:
            return [], "读取 RunningHub 应用节点失败：%s" % exc
        items = ((payload or {}).get("data") or {}).get("nodeInfoList") or []
        grouped = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            node_id = str(item.get("nodeId") or "").strip()
            if not node_id:
                continue
            node = grouped.setdefault(node_id, {
                "id": node_id,
                "class_type": str(item.get("nodeType") or "RunningHub"),
                "title": str(item.get("nodeName") or ""),
                "fields": [],
            })
            field_name = str(item.get("fieldName") or "").strip()
            if not field_name:
                continue
            node["fields"].append({
                "name": field_name,
                "kind": "literal",
                "value": str(item.get("fieldValue") or "")[:200],
                "description": str(item.get("description") or "")[:200],
            })
        nodes = [grouped[key] for key in sorted(grouped, key=self._node_sort_key)]
        if not nodes:
            return [], "RunningHub 未返回可编辑节点，请手动填写 nodeId/field"
        return nodes, ""

    @classmethod
    def _mapping_node_fields(cls, mapping):
        """当前映射里每个节点对应的可写字段，用于补全云端未暴露的节点。"""
        fields = {}

        def add(node_key, field_key, default_field=""):
            node = str(mapping.get(node_key) or "").strip()
            if not node:
                return
            field = str(mapping.get(field_key) or default_field).strip() if field_key else default_field
            if field:
                fields.setdefault(node, []).append(field)

        add("prompt_node", "prompt_field")
        add("negative_prompt_node", "negative_prompt_field")
        add("resolution_node", "resolution_field")
        add("resolution_node", "resolution_ratio_field")
        add("resolution_node", "resolution_mp_field")
        add("dimension_node", "width_field", "width")
        add("dimension_node", "height_field", "height")
        add("megapixels_node", "megapixels_field", "megapixels")
        add("duration_node", "duration_field", "length")
        add("seed_node", "seed_field", "seed")
        add("first_frame_node", None, "image")
        add("last_frame_node", None, "image")
        add("mask_node", None, "mask")
        for key, default in (("ref_image_nodes", "image"),
                             ("ref_video_nodes", "video"),
                             ("ref_audio_nodes", "audio")):
            for node in mapping.get(key) or []:
                node_id = str(node or "").strip()
                if node_id:
                    fields.setdefault(node_id, []).append(default)
        return fields

    @classmethod
    def _augment_capability_nodes(cls, capabilities, mapping):
        nodes = capabilities.get("nodes") or []
        by_id = {str(node.get("id")): node for node in nodes}
        for node_id, names in cls._mapping_node_fields(mapping).items():
            node = by_id.get(node_id)
            if node is None:
                node = {"id": node_id, "class_type": "当前映射", "title": "", "fields": []}
                nodes.append(node)
                by_id[node_id] = node
            existing = {str(field.get("name")) for field in node.get("fields") or []}
            for name in names:
                if name and name not in existing:
                    node["fields"].append({"name": name, "kind": "literal",
                                           "value": "（当前映射）"})
                    existing.add(name)
        capabilities["nodes"] = sorted(
            nodes, key=lambda node: cls._node_sort_key(node.get("id")))

    @staticmethod
    def _cli_mapping_payload(profile, port):
        """CLI 模型：标准槽位 -> --param 参数名的默认值与端口覆盖。"""
        model_mapping, port_mapping, effective = adapters.cli_mappings(profile, port)
        defaults = profile.get("defaults") or {}
        params = [
            {"slot": "prompt", "param": "prompt", "flag": "--prompt",
             "label": "提示词", "kind": "text", "fixed": True},
            {"slot": "reference_images",
             "param": effective.get("reference_images") or "ref_images",
             "flag": "--param", "label": "参考图", "kind": "media_list"},
            {"slot": "reference_videos",
             "param": effective.get("reference_videos") or "ref_videos",
             "flag": "--param", "label": "参考视频", "kind": "media_list"},
            {"slot": "reference_audios",
             "param": effective.get("reference_audios") or "ref_audios",
             "flag": "--param", "label": "参考音频", "kind": "media_list"},
            {"slot": "seed", "param": effective.get("seed") or "seed",
             "flag": "--param", "label": "种子", "kind": "number"},
            {"slot": "ratio", "param": effective.get("ratio") or "aspect_ratio",
             "flag": "--param", "label": "画面比例", "kind": "enum",
             "default": defaults.get("aspect_ratio")},
            {"slot": "resolution", "param": effective.get("resolution") or "resolution",
             "flag": "--param", "label": "分辨率", "kind": "enum",
             "values": profile.get("resolutions") or [],
             "default": defaults.get("resolution")},
            {"slot": "duration", "param": effective.get("duration") or "duration",
             "flag": "--param", "label": "时长（秒）", "kind": "number",
             "values": profile.get("durations") or [],
             "default": defaults.get("duration")},
            {"slot": "generate_type",
             "param": effective.get("generate_type") or "generate_type",
             "flag": "--param", "label": "生成类型", "kind": "enum",
             "values": profile.get("generate_types") or []},
        ]
        for name, value in (profile.get("params") or {}).items():
            params.append({"slot": "", "param": str(name), "flag": "--param",
                           "label": str(name), "kind": "extra", "default": value})
        # 端口已绑定但不在固定/扩展列表里的参数，补一张卡，保证连接可见、可清除
        seen = {item["param"] for item in params}
        for slot, param in effective.items():
            if slot == "prompt" or param in seen:
                continue
            params.append({"slot": slot, "param": param, "flag": "--param",
                           "label": "端口绑定", "kind": "extra", "default": ""})
            seen.add(param)
        return model_mapping, port_mapping, effective, params

    @staticmethod
    def _write_interface_json(filename, payload):
        absolute = os.path.join(paths.DATA_DIR, filename)
        tmp = absolute + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, absolute)

    @classmethod
    def _standard_slots_for(cls, standards, media_type):
        media = (standards.get("media") or {}).get(media_type) or {}
        return [slot for slot in media.get("slots") or []
                if str(slot.get("key") or "").strip()
                and str(slot.get("key")) != "model"]

    @classmethod
    def _updream_models_payload(cls):
        """UPdream 模型、参数与模型级标准映射（传入管理页使用）。"""
        standards = cls._load_interface_json(
            "interface_standards.json", {"version": 0, "media": {}})
        template_file = cls._load_interface_json(
            "mapping_templates.json", {"version": 0, "templates": [], "models": {}})
        standards_out = {media: {"slots": cls._standard_slots_for(standards, media)}
                         for media in ("video", "image")}
        selected_store = template_file.get("selected_models") or {}
        stored_maps = template_file.get("model_mappings") or {}
        models = []
        for key, item in (template_file.get("models") or {}).items():
            if not isinstance(item, dict):
                continue
            media = "image" if item.get("type") == "image" else "video"
            slots = standards_out[media]["slots"]
            slot_by_key = {str(slot.get("key")): slot for slot in slots}
            params = []
            for entry in item.get("params") or []:
                # 兼容两种写法：字符串（与标准槽位同名时自动取中文名）
                # 或对象 {param,label,type,required,hint,values}（厂商字段名自带元数据）
                if isinstance(entry, dict):
                    name = str(entry.get("param") or "").strip()
                    slot = slot_by_key.get(name) or {}
                    if not name:
                        continue
                    params.append({
                        "param": name,
                        "label": entry.get("label") or slot.get("label") or name,
                        "type": entry.get("type") or slot.get("type") or "text",
                        "required": bool(entry["required"]) if "required" in entry
                        else bool(slot.get("required")),
                        "hint": entry.get("hint") or slot.get("hint") or "",
                        "values": list(entry.get("values") or slot.get("values") or []),
                        "standard": entry.get("standard") or (name if name in slot_by_key else ""),
                    })
                    continue
                name = str(entry).strip()
                if not name:
                    continue
                slot = slot_by_key.get(name) or {}
                params.append({
                    "param": name,
                    "label": slot.get("label") or name,
                    "type": slot.get("type") or "text",
                    "required": bool(slot.get("required")),
                    "hint": slot.get("hint") or "",
                    "values": list(slot.get("values") or []),
                    "standard": name if name in slot_by_key else "",
                })
            param_names = [param["param"] for param in params]
            raw_map = stored_maps.get(key) if isinstance(stored_maps.get(key), dict) else {}
            if not raw_map:
                raw_map = {name: name for name in param_names if name in slot_by_key}
            mapping = {
                str(slot): str(param) for slot, param in raw_map.items()
                if str(slot) in slot_by_key and str(param) in param_names
            }
            models.append({
                "key": str(key),
                "label": item.get("label") or str(key),
                "type": media,
                "provider": str(item.get("provider") or ""),
                "params": params,
                "mapping": mapping,
            })
        selected = {}
        for media in ("video", "image"):
            valid = [m["key"] for m in models if m["type"] == media]
            pick = str(selected_store.get(media) or "")
            if pick not in valid:
                pick = valid[0] if valid else ""
            selected[media] = pick
        return {"models": models, "selected": selected, "standards": standards_out}

    def updream_models(self):
        return self._updream_models_payload()

    def save_updream_model_mapping(self, body):
        body = body or {}
        model_key = str(body.get("model") or "").strip()
        payload = self._updream_models_payload()
        model = next((item for item in payload["models"] if item["key"] == model_key), None)
        if not model:
            raise ApiError(404, "UPdream 模型不存在：%s" % model_key)
        raw_mapping = body.get("mapping")
        if not isinstance(raw_mapping, dict):
            raise ApiError(400, "mapping 必须是 JSON 对象")
        valid_slots = {str(slot.get("key")) for slot in payload["standards"][model["type"]]["slots"]}
        valid_params = {param["param"] for param in model["params"]}
        clean = {}
        for slot, param in raw_mapping.items():
            slot = str(slot).strip()
            param = str(param).strip()
            if slot and param and slot in valid_slots and param in valid_params:
                clean[slot] = param
        with _UPDREAM_MODEL_LOCK:
            template_file = self._load_interface_json(
                "mapping_templates.json", {"version": 0, "templates": [], "models": {}})
            template_file.setdefault("model_mappings", {})[model_key] = clean
            template_file.setdefault("selected_models", {})[model["type"]] = model_key
            template_file["updated_at"] = schema.now_iso()
            self._write_interface_json("mapping_templates.json", template_file)
        return {"ok": True, "model": model_key, "type": model["type"], "mapping": clean}

    def mapping_catalog(self, query):
        """端口映射设置页所需的全量上下文。"""
        port_id = str((query.get("port") or [""])[0] or "").strip()
        if not port_id:
            raise ApiError(400, "缺少 port 参数")
        data = self.store.read()
        port = next((p for p in data.get("ports") or []
                     if str(p.get("id")) == port_id), None)
        if not port:
            raise ApiError(404, "端口不存在：%s" % port_id)
        standards = self._load_interface_json(
            "interface_standards.json", {"version": 0, "media": {}})
        template_file = self._load_interface_json(
            "mapping_templates.json", {"version": 0, "templates": [], "models": {}})
        warnings = []
        if not (standards.get("media") or {}):
            warnings.append("未找到 data/interface_standards.json 或内容为空")

        media_type = "image" if port.get("type") == "image" else "video"
        standards_media = (standards.get("media") or {}).get(media_type) or {}
        standard_slots = [slot for slot in standards_media.get("slots") or []
                          if str(slot.get("key") or "").strip()]
        slot_by_key = {str(slot.get("key")): slot for slot in standard_slots}
        template_models = template_file.get("models") or {}
        selected_models = template_file.get("selected_models") or {}
        picked = adapters.select_updream_model(port, template_models, selected_models)
        updream_model_key = picked["key"]
        updream_model = picked["model"]
        media_models = [(str(key), item or {}) for key, item in template_models.items()
                        if (item or {}).get("type") == media_type]
        port_updream_binding = str(port.get("updream_model") or "").strip()
        if port_updream_binding and picked["source"] != "port":
            warnings.append("端口绑定的 UPdream 模型 %s 不存在或类型不是%s，已回退到 %s"
                            % (port_updream_binding,
                               "图片" if media_type == "image" else "视频",
                               updream_model_key or "（无可用模型）"))
        # params 既支持字符串，也支持 {param,label,type,...} 元数据对象；
        # 统一抽取参数名，避免把字典字符串当成参数名导致映射被全部过滤。
        updream_param_names = []
        param_meta = {}
        for entry in updream_model.get("params") or []:
            if isinstance(entry, dict):
                name = str(entry.get("param") or "").strip()
                if name:
                    updream_param_names.append(name)
                    param_meta[name] = entry
            else:
                name = str(entry or "").strip()
                if name:
                    updream_param_names.append(name)
        updream_params = []
        for name in updream_param_names:
            slot = slot_by_key.get(name) or {}
            meta = param_meta.get(name) or {}
            updream_params.append({
                "param": name,
                "label": meta.get("label") or slot.get("label") or name,
                "type": meta.get("type") or slot.get("type") or "text",
                "required": (bool(meta["required"]) if "required" in meta
                             else bool(slot.get("required"))),
                "hint": meta.get("hint") or slot.get("hint") or "",
                "values": list(meta.get("values") or slot.get("values") or []),
                "standard": meta.get("standard") or (name if name in slot_by_key else ""),
            })
        stored_model_maps = template_file.get("model_mappings") or {}
        stored_model_map = stored_model_maps.get(updream_model_key) \
            if isinstance(stored_model_maps.get(updream_model_key), dict) else {}
        if stored_model_map:
            updream_model_mapping = {
                slot: param for slot, param in
                schema.clean_updream_mapping(stored_model_map).items()
                if slot in slot_by_key and param in updream_param_names
            }
        else:
            updream_model_mapping = {name: name for name in updream_param_names
                                     if name in slot_by_key}
        updream_port_mapping = {
            slot: param for slot, param in
            schema.clean_updream_mapping(port.get("updream_mapping") or {}).items()
            if slot in slot_by_key and param in updream_param_names
        }
        claimed_params = set(updream_port_mapping.values())
        updream_mapping = {
            slot: param for slot, param in updream_model_mapping.items()
            if param not in claimed_params or slot in updream_port_mapping
        }
        updream_mapping.update(updream_port_mapping)

        candidates = self._port_workflow_candidates(port, data)
        requested = str((query.get("workflow") or [""])[0] or "").strip()
        chosen = adapters.select_candidate(candidates, requested)

        wf = None
        mode = "none"
        model = None
        workflow_public = None
        cli_model_mapping = {}
        cli_port_mapping = {}
        cli_mapping = {}
        capabilities = {"nodes": [], "detected": {}, "media": {},
                        "save_node": "", "auto": {}, "cli_params": [],
                        "cli_models": []}
        if chosen:
            mode = chosen["mode"]
            if chosen["kind"] == "cli":
                model = cli_models.get_model(chosen["id"]) or {}
                cli_model_mapping, cli_port_mapping, cli_mapping, cli_params = \
                    self._cli_mapping_payload(model, port)
                capabilities["cli_params"] = cli_params
                registry = cli_models.load_registry()
                current_model = str((port.get("cli_model") or {}).get("model") or "")
                capabilities["cli_models"] = [
                    {"key": item.get("key"),
                     "label": item.get("label") or item.get("key"),
                     "type": item.get("type") or "video",
                     "enabled": bool(item.get("enabled")),
                     "cli_model": item.get("cli_model") or item.get("key")}
                    for item in registry.get("models") or []
                    if (item.get("type") or "video") == (port.get("type") or "video")
                    and ((item.get("platform") or "updream") == "updream"
                         or item.get("key") == current_model)
                ]
            else:
                wf = workflow_repo.find(data, chosen["id"]) or {}
                workflow_public = {
                    "id": wf.get("id"),
                    "name": wf.get("name") or wf.get("id"),
                    "type": wf.get("type") or port.get("type") or "video",
                    "backend": wf.get("backend") or chosen["backend"],
                    "endpoint_type": wf.get("endpoint_type") or "",
                    "workflow_id": wf.get("workflow_id") or "",
                    "workflow_file": wf.get("workflow_file") or "",
                    "source": chosen["kind"],
                    "tela": bool(wf.get("tela")),
                }
                media_type = wf.get("type") or port.get("type") or "video"
                if chosen["kind"] == "local":
                    workflow_file = str(wf.get("workflow_file") or "").strip()
                    variant_files = []
                    if not workflow_file and isinstance(wf.get("variants"), dict):
                        for variant in (wf.get("variants") or {}).values():
                            rel = str((variant or {}).get("workflow_file") or "").strip()
                            if rel and rel not in variant_files:
                                variant_files.append(rel)
                    files = [workflow_file] if workflow_file else variant_files
                    if not files:
                        warnings.append("本地工作流未配置 workflow_file，无法自动识别节点")
                    else:
                        merged_nodes = {}
                        merged_auto = {}
                        merged_media = {"images": [], "videos": [], "audios": [], "roles": {}}
                        best_confidence = 0
                        save_node = ""
                        loaded_any = False
                        for rel in files:
                            absolute = paths.resolve(rel)
                            try:
                                with open(absolute, "r", encoding="utf-8") as f:
                                    raw = json.load(f)
                            except (OSError, json.JSONDecodeError) as exc:
                                warnings.append("读取工作流文件失败：%s（%s）" % (rel, exc))
                                continue
                            nodes, node_error = workflow_import.normalize_nodes(raw)
                            if node_error:
                                warnings.append(node_error.get("message") or "工作流格式无法解析")
                                continue
                            if not nodes:
                                continue
                            loaded_any = True
                            merged_nodes.update(nodes)
                            auto_mapping, confidence, extra = \
                                workflow_import.extract_slots(nodes, media_type)
                            for key, value in (auto_mapping or {}).items():
                                if value and not merged_auto.get(key):
                                    merged_auto[key] = value
                            if confidence and not best_confidence:
                                best_confidence = confidence
                            for key in ("images", "videos", "audios"):
                                for item in extra.get(key) or []:
                                    if item not in merged_media[key]:
                                        merged_media[key].append(item)
                            for key, value in (extra.get("roles") or {}).items():
                                merged_media["roles"].setdefault(key, value)
                            save_node = save_node or (extra.get("save_node") or "")
                        if loaded_any:
                            capabilities["nodes"] = self._workflow_nodes_payload(merged_nodes)
                            capabilities["auto"] = {
                                "mapping": merged_auto,
                                "confidence": best_confidence,
                            }
                            capabilities["media"] = merged_media
                            capabilities["save_node"] = save_node
                elif chosen["kind"] == "cloud":
                    if (wf.get("endpoint_type") or "") == "ai-app":
                        nodes, warning = self._rh_app_nodes(data, wf)
                        capabilities["nodes"] = nodes
                        if warning:
                            warnings.append(warning)
                    else:
                        warnings.append("该云端工作流不是 AI 应用，无法读取输入节点，请手动填写 nodeId/field")

        wf_mapping = adapters.workflow_mapping(wf)
        port_mapping = adapters.port_mapping(port)
        effective = adapters.effective_mapping(wf, port_mapping)
        if chosen and chosen["kind"] == "cli":
            extension = adapters.extension_capability(standards, {}, "cli", model or {})
        else:
            extension = adapters.extension_capability(
                standards, effective,
                backend=(workflow_public or {}).get("backend") or "")
        detected = self._mapping_pairs(effective)
        capabilities["detected"] = detected
        self._augment_capability_nodes(capabilities, effective)
        stored_ignored = schema.clean_ignored_fields(port.get("ignored_fields") or {})
        ignored_fields = list(stored_ignored.get(chosen["value"], [])) if chosen else []

        return {
            "port": {
                "id": str(port.get("id")),
                "label": port.get("label") or "",
                "type": port.get("type") or "video",
                "protocol": port.get("protocol") or "",
            },
            "workflow": workflow_public,
            "protocol_model": (schema.PORT_PROTOCOLS.get(port.get("protocol"))
                               or {}).get("model") or "",
            "updream_model": {
                "key": updream_model_key,
                "label": updream_model.get("label") or updream_model_key,
                "type": media_type,
                "source": picked["source"],
                "port_binding": port_updream_binding,
            },
            "updream_model_options": [
                {"key": key, "label": item.get("label") or key,
                 "type": str(item.get("type") or media_type)}
                for key, item in media_models
            ],
            "updream_params": updream_params,
            "updream_model_mapping": updream_model_mapping,
            "updream_port_mapping": updream_port_mapping,
            "updream_mapping": updream_mapping,
            "extension": extension,
            "mode": mode,
            "candidates": candidates,
            "selected": chosen["value"] if chosen else "",
            "standards": standards,
            "transform_plugins": schema.TRANSFORM_PLUGINS,
            "templates": template_file.get("templates") or [],
            "template_models": template_file.get("models") or {},
            "model": model,
            "capabilities": capabilities,
            "mapping": effective,
            "workflow_mapping": wf_mapping,
            "port_mapping": port_mapping,
            "cli_mapping": cli_mapping,
            "cli_model_mapping": cli_model_mapping,
            "cli_port_mapping": cli_port_mapping,
            "ignored_fields": ignored_fields,
            "warnings": warnings,
        }

    def mapping_cli_capabilities(self, query):
        """只读探测端口绑定 CLI 模型的完整能力与参数候选。"""
        port_id = str((query.get("port") or [""])[0] or "").strip()
        if not port_id:
            raise ApiError(400, "缺少 port 参数")
        data = self.store.read()
        port = next((p for p in data.get("ports") or []
                     if str(p.get("id")) == port_id), None)
        if not port:
            raise ApiError(404, "端口不存在：%s" % port_id)
        candidates = self._port_workflow_candidates(port, data)
        chosen = adapters.select_candidate(candidates, "")
        if not chosen or chosen.get("kind") != "cli":
            raise ApiError(400, "端口 %s 当前没有绑定 CLI 模型" % port_id)
        profile = cli_models.get_model(chosen["id"]) or {}
        result = cli_models.probe_model_detail(chosen["id"])
        if not result.get("ok"):
            return result
        _model_mapping, _port_mapping, effective = adapters.cli_mappings(profile, port)
        configured = set(effective.values())
        configured.update((profile.get("params") or {}).keys())
        configured.update(("prompt", "seed", "duration", "resolution",
                           "aspect_ratio", "generate_type"))
        derived = result.get("derived") or []
        for item in derived:
            item["configured"] = item.get("param") in configured
        result["missing"] = [item["param"] for item in derived
                             if not item.get("configured")]
        result["registered_params"] = sorted((profile.get("params") or {}).keys())
        result["effective_mapping"] = effective
        return result

    def save_port_mapping(self, port_id, body):
        """保存端口级映射覆盖（标准中间层 / UPdream / CLI / 右栏字段删除）；不自动重启端口。"""
        port_id = str(port_id or "").strip()
        body = body or {}
        sections = [key for key in ("mapping", "cli_mapping", "updream_mapping",
                                    "ignored_fields", "updream_model") if key in body]
        if not sections:
            raise ApiError(400, "缺少 mapping / cli_mapping / updream_mapping / "
                               "ignored_fields / updream_model")
        for key in ("mapping", "cli_mapping", "updream_mapping"):
            if key in body and not isinstance(body.get(key), dict):
                raise ApiError(400, "%s 必须是 JSON 对象" % key)
        if "ignored_fields" in body and not isinstance(body.get("ignored_fields"), dict):
            raise ApiError(400, "ignored_fields 必须是 JSON 对象（工作流标识 -> 字段列表）")
        if "updream_model" in body and not isinstance(body.get("updream_model"), str):
            raise ApiError(400, "updream_model 必须是模型 key 字符串（空字符串表示清除）")
        clean_mapping = (schema.clean_mapping_override(body.get("mapping"))
                         if "mapping" in body else None)
        clean_cli = (schema.clean_cli_mapping(body.get("cli_mapping"))
                     if "cli_mapping" in body else None)
        clean_updream = (schema.clean_updream_mapping(body.get("updream_mapping"))
                         if "updream_mapping" in body else None)
        clean_ignored = (schema.clean_ignored_fields(body.get("ignored_fields"))
                         if "ignored_fields" in body else None)
        data = self.store.read()
        port_snapshot = next((p for p in data.get("ports") or []
                              if str(p.get("id")) == port_id), None)
        if not port_snapshot:
            raise ApiError(404, "端口不存在：%s" % port_id)
        clean_updream_model = None
        if "updream_model" in body:
            clean_updream_model = str(body.get("updream_model") or "").strip()
            if clean_updream_model:
                template_file = self._load_interface_json(
                    "mapping_templates.json", {"version": 0, "templates": [], "models": {}})
                candidate = (template_file.get("models") or {}).get(clean_updream_model) or {}
                if not candidate:
                    raise ApiError(400, "UPdream 模型不存在：%s" % clean_updream_model)
                port_media = "image" if port_snapshot.get("type") == "image" else "video"
                if str(candidate.get("type") or "") != port_media:
                    raise ApiError(400, "UPdream 模型 %s 是%s模型，不能绑定到%s端口"
                                   % (clean_updream_model,
                                      "图片" if candidate.get("type") == "image" else "视频",
                                      "图片" if port_media == "image" else "视频"))

        def mutator(current):
            port = next((p for p in current.get("ports") or []
                         if str(p.get("id")) == port_id), None)
            if not port:
                raise ApiError(404, "端口不存在：%s" % port_id)
            result = {}
            if clean_mapping is not None:
                if clean_mapping:
                    port["mapping"] = clean_mapping
                else:
                    port.pop("mapping", None)
                result["mapping"] = copy.deepcopy(clean_mapping)
            if clean_cli is not None:
                if clean_cli:
                    port["cli_mapping"] = clean_cli
                else:
                    port.pop("cli_mapping", None)
                result["cli_mapping"] = copy.deepcopy(clean_cli)
            if clean_updream is not None:
                if clean_updream:
                    port["updream_mapping"] = clean_updream
                else:
                    port.pop("updream_mapping", None)
                result["updream_mapping"] = copy.deepcopy(clean_updream)
            if clean_ignored is not None:
                stored_ignored = dict(port.get("ignored_fields") or {})
                for source, values in clean_ignored.items():
                    if values:
                        stored_ignored[source] = values
                    else:
                        stored_ignored.pop(source, None)
                if stored_ignored:
                    port["ignored_fields"] = stored_ignored
                else:
                    port.pop("ignored_fields", None)
                result["ignored_fields"] = copy.deepcopy(clean_ignored)
            if clean_updream_model is not None:
                if clean_updream_model:
                    port["updream_model"] = clean_updream_model
                else:
                    port.pop("updream_model", None)
                result["updream_model"] = clean_updream_model
            port["updated_at"] = schema.now_iso()
            return result

        result = self.store.mutate(mutator)
        return {"ok": True, "restart_required": True, **result}

    def set_port_media(self, port_id, body):
        """切换端口媒体类型：同步协议，清空不兼容的工作流并调整 CLI 模型。"""
        media = str((body or {}).get("media") or "").strip()
        if media not in ("image", "video"):
            raise ApiError(400, "media 必须是 image 或 video")
        port_id = str(port_id or "").strip()
        data = self.store.read()
        if not any(str(p.get("id")) == port_id for p in data.get("ports") or []):
            raise ApiError(404, "端口不存在：%s" % port_id)
        cleared = {"workflows": [], "cli_model": "", "cli_model_new": "",
                   "updream_model": ""}
        template_file = self._load_interface_json(
            "mapping_templates.json", {"version": 0, "templates": [], "models": {}})
        template_models = template_file.get("models") or {}

        def mutator(current):
            port = next((p for p in current.get("ports") or []
                         if str(p.get("id")) == port_id), None)
            if not port:
                raise ApiError(404, "端口不存在：%s" % port_id)
            port["type"] = media
            port["protocol"] = "seedance_async" if media == "video" else "openai_images"
            defaults = port.setdefault("default_workflow", {})
            backends = port.setdefault("backends", {})
            for kind in ("local", "cloud", "cli"):
                wid = str(defaults.get(kind) or "").strip()
                if not wid:
                    continue
                wf = workflow_repo.find(current, wid)
                if wf and (wf.get("type") or "video") == media:
                    continue
                cleared["workflows"].append(wid)
                defaults[kind] = ""
                if kind in ("local", "cloud"):
                    backends[kind] = False
            cli_model = port.setdefault("cli_model", {})
            cli_model["type"] = media
            model_key = str(cli_model.get("model") or "").strip()
            if model_key:
                profile = cli_models.get_model(model_key) or {}
                if (profile.get("type") or "video") != media:
                    cleared["cli_model"] = model_key
                    pool = [item for item in cli_models.load_registry().get("models") or []
                            if (item.get("type") or "video") == media]
                    pool.sort(key=lambda item: (
                        (item.get("platform") or "updream") != "updream",
                        not item.get("enabled")))
                    cli_model["model"] = pool[0].get("key") if pool else ""
                    cleared["cli_model_new"] = cli_model["model"]
            bound_model = str(port.get("updream_model") or "").strip()
            if bound_model:
                bound_item = template_models.get(bound_model) or {}
                if str(bound_item.get("type") or "") != media:
                    port.pop("updream_model", None)
                    cleared["updream_model"] = bound_model
            port["updated_at"] = schema.now_iso()
            return {"type": media, "protocol": port["protocol"],
                    "default_workflow": copy.deepcopy(defaults),
                    "cli_model": copy.deepcopy(cli_model)}

        result = self.store.mutate(mutator)
        return {"ok": True, "restart_required": True, "cleared": cleared, **result}

    def set_port_cli_model(self, port_id, body):
        """切换端口的 CLI 模型（与端口设置里的选择一致）。"""
        model_key = str((body or {}).get("model") or "").strip()
        if not model_key:
            raise ApiError(400, "缺少模型 key")
        profile = cli_models.get_model(model_key)
        if not profile:
            raise ApiError(404, "CLI 模型不存在：%s" % model_key)
        port_id = str(port_id or "").strip()
        data = self.store.read()
        port = next((p for p in data.get("ports") or []
                     if str(p.get("id")) == port_id), None)
        if not port:
            raise ApiError(404, "端口不存在：%s" % port_id)
        if (profile.get("type") or "video") != (port.get("type") or "video"):
            raise ApiError(400, "模型类型与端口不一致")

        def mutator(current):
            target = next((p for p in current.get("ports") or []
                           if str(p.get("id")) == port_id), None)
            if not target:
                raise ApiError(404, "端口不存在：%s" % port_id)
            cli_model = target.setdefault("cli_model", {})
            cli_model["model"] = model_key
            cli_model["type"] = profile.get("type") or "video"
            target["updated_at"] = schema.now_iso()
            return {"cli_model": copy.deepcopy(cli_model)}

        result = self.store.mutate(mutator)
        return {"ok": True, "cli_model": result.get("cli_model") or {},
                "restart_required": True}

    # ---------------- 导入向导 ----------------

    def _import_payload(self, body):
        raw = (body or {}).get("workflow")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ApiError(400, "工作流 JSON 解析失败：%s" % exc)
        if not isinstance(raw, dict):
            raise ApiError(400, "缺少 workflow（ComfyUI API 格式 JSON 对象）")
        return raw

    def _import_context(self):
        data = self.store.read()
        base = data.get("base") or {}
        comfy_url = ((base.get("comfyui") or {}).get("url") or "").strip()
        return data, comfy_url, _effective_llm_config(base, data)

    def import_analyze(self, body):
        """上传后第一步：解析、分类、规则+LLM 映射、静态校验。"""
        raw = self._import_payload(body)
        _data, comfy_url, llm_cfg = self._import_context()
        use_llm = bool((body or {}).get("use_llm", True))
        llm_available = bool(llm_cfg.get("base_url") and llm_cfg.get("model"))
        if use_llm and not llm_available:
            use_llm = False
        report = workflow_import.analyze(
            raw, (body or {}).get("media_type") or "", comfy_url,
            llm_config=llm_cfg, use_llm=use_llm)
        return {"ok": True, "report": report, "llm_available": llm_available}

    def import_validate(self, body):
        """静态校验 + 可选实跑；返回问题列表与是否可发布。"""
        body = body or {}
        raw = self._import_payload(body)
        data, comfy_url, _llm = self._import_context()
        source = str(body.get("source") or "comfyui").strip()
        if source != "runninghub" and not comfy_url:
            return {"ok": True, "ready": False, "live": None, "mapping": {},
                    "media_type": "", "issues": [workflow_import.issue(
                        "E_NO_COMFY", "未配置 ComfyUI 地址",
                        {"hint_extra": "在「运行状态」填写 ComfyUI 地址并保存"})]}
        nodes, node_err = workflow_import.normalize_nodes(raw)
        if node_err:
            return {"ok": True, "ready": False, "live": None, "mapping": {},
                    "media_type": "", "issues": [node_err]}
        media_type = body.get("media_type") or ""
        if not media_type:
            media_type, _evidence = workflow_import.classify(nodes)
        if not media_type:
            err = workflow_import.issue("E_NOT_WORKFLOW", "无法判断图片/视频类型")
            return {"ok": True, "ready": False, "live": None, "mapping": {},
                    "media_type": "", "issues": [err]}
        mapping = body.get("mapping")
        confidence = {}
        if not isinstance(mapping, dict) or not mapping:
            mapping, confidence, _extras = workflow_import.extract_slots(nodes, media_type)
        missing = workflow_import.mapping_review(mapping, media_type)
        issues = []
        if missing:
            issues.append(workflow_import.issue(
                "E_MAPPING_FAILED",
                "有 %d 个必填槽位需要确认：%s" % (
                    len(missing), "、".join(m["slot"] for m in missing)),
                missing))
        live = None
        if source == "runninghub":
            if not str(body.get("runninghub_workflow_id") or "").strip():
                issues.append(workflow_import.issue(
                    "E_NO_CLOUD", "缺少 RunningHub 工作流 ID",
                    {"hint_extra": "在导入表单填写云端工作流 ID 后再校验"}))
            key_status = secrets.runninghub_key_status(data.get("base"))
            if not key_status.get("configured"):
                issues.append(workflow_import.issue(
                    "E_NO_CLOUD", "未配置 RunningHub API Key",
                    {"hint_extra": "到「运行状态 → RunningHub」填写 Key 并保存"}))
        else:
            object_info, fetch_err = workflow_import.fetch_object_info(comfy_url)
            if fetch_err:
                issues.append(fetch_err)
            else:
                issues.extend(workflow_import.validate_static(nodes, object_info))
            if body.get("live"):
                probe = workflow_import.build_live_probe(nodes)
                try:
                    timeout = int(body.get("timeout") or 300)
                except (TypeError, ValueError):
                    timeout = 300
                live = workflow_import.run_live(comfy_url, probe, timeout=max(30, timeout))
                if not live.get("ok") and live.get("error"):
                    issues.append(live["error"])
        ready = not any(i.get("code") in workflow_import.ERROR_CATALOG for i in issues)
        return {"ok": True, "ready": ready, "issues": issues, "live": live,
                "mapping": mapping, "confidence": confidence,
                "media_type": media_type, "missing": missing}

    def import_publish(self, body):
        """发布入库：保存 API 工作流文件，写入 workflows 与 registry。"""
        body = body or {}
        raw = self._import_payload(body)
        data, _comfy_url, _llm = self._import_context()
        nodes, node_err = workflow_import.normalize_nodes(raw)
        if node_err:
            raise ApiError(400, node_err.get("message"))
        media_type = body.get("media_type") or ""
        if not media_type:
            media_type, _evidence = workflow_import.classify(nodes)
        if not media_type:
            raise ApiError(400, "无法判断生成类型，请先手动选择图片/视频")
        mapping = body.get("mapping")
        if not isinstance(mapping, dict) or not mapping:
            raise ApiError(400, "缺少 mapping：请先在导入向导里完成映射")
        if not mapping.get("prompt_node"):
            raise ApiError(400, "mapping 缺少 prompt_node，无法接收 UPdream 提示词")
        wid = str(body.get("id") or "").strip() or ("imported_%s" % uuid.uuid4().hex[:8])
        if not re.match(r"^[A-Za-z0-9_-]{1,64}$", wid):
            raise ApiError(400, "工作流 id 只能包含字母、数字、下划线和短横线")
        existing = workflow_repo.find(data, wid)
        if existing and not body.get("overwrite"):
            raise ApiError(409, "工作流 id 已存在：%s；勾选覆盖或换一个 id" % wid)
        filename = workflow_import.safe_filename(wid)
        rel_path = "workflows/library/comfyui/" + filename
        absolute = os.path.join(paths.BASE_DIR, "workflows", "library", "comfyui", filename)
        os.makedirs(os.path.dirname(absolute), exist_ok=True)
        try:
            with open(absolute, "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False, indent=2)
        except OSError as exc:
            raise ApiError(500, "保存工作流文件失败：%s" % exc)

        entry = workflow_import.build_workflow_entry(
            {"media_type": media_type, "mapping": mapping},
            body.get("name") or "", wid, rel_path,
            tags=body.get("tags") or ["imported"],
            backend="runninghub" if body.get("source") == "runninghub" else "comfyui")
        if entry.get("backend") == "runninghub":
            rh_id = str(body.get("runninghub_workflow_id") or "").strip()
            if not rh_id:
                raise ApiError(400, "RunningHub 导入必须填写云端工作流 ID")
            entry["workflow_id"] = rh_id
            entry["endpoint_type"] = str(body.get("endpoint_type") or "workflow")
            entry["instance_type"] = str(body.get("instance_type") or "default")
        entry["description"] = str(body.get("description") or entry["description"])
        if body.get("max_megapixels") not in (None, ""):
            try:
                entry["max_megapixels"] = float(body["max_megapixels"])
            except (TypeError, ValueError):
                pass
        validation = {
            "static": str(body.get("static_status") or "untested"),
            "live": str(body.get("live_status") or "untested"),
            "checked_at": schema.now_iso(),
        }
        tags = list(body.get("tags") or ["imported"])

        def mutator(config):
            workflows = config.setdefault("workflows", [])
            for index, item in enumerate(workflows):
                if item.get("id") == wid:
                    workflows[index] = entry
                    break
            else:
                workflows.append(entry)
            registry = config.setdefault("registry", {})
            reg = schema.workflow_registry_entry(entry)
            reg["archived"] = False
            reg["status"] = "published"
            reg["tags"] = tags
            if entry.get("backend") == "runninghub":
                reg["source"] = "runninghub"
                reg["backends"]["local"]["enabled"] = False
                cloud = reg["backends"].setdefault("cloud", {})
                cloud["enabled"] = True
                cloud["runninghub_workflow_id"] = entry.get("workflow_id") or ""
                cloud["endpoint_type"] = entry.get("endpoint_type") or "workflow"
                cloud["instance_type"] = entry.get("instance_type") or "default"
                cloud["validation"] = validation
            else:
                reg["backends"]["local"]["validation"] = validation
            registry[wid] = reg
            return {"entry": copy.deepcopy(entry), "registry": copy.deepcopy(reg)}

        result = self.store.mutate(mutator)
        return {"ok": True, "workflow": result["entry"],
                "registry": result["registry"], "file": rel_path}

    # ---------------- CLI 模型 ----------------

    def cli_list(self):
        data = self.store.read()
        bound_keys = []
        for port in data.get("ports") or []:
            key = str((port.get("cli_model") or {}).get("model") or "").strip()
            if key and key not in bound_keys:
                bound_keys.append(key)
        return {"ok": True, "registry": cli_models.load_registry(),
                "platforms": cli_models.platform_list(),
                "auth": cli_models.auth_status(),
                "bound_keys": bound_keys}

    def cli_probe(self, body):
        body = body or {}
        result = cli_models.probe(body.get("cli") or "")
        added = []
        if result.get("ok") and body.get("merge", True):
            added, _registry = cli_models.merge_probe(result.get("models") or [])
        return {"ok": True, "probe": result, "added": added,
                "registry": cli_models.load_registry()}

    def cli_update(self, body):
        body = body or {}
        key = str(body.get("key") or "").strip()
        if not key:
            raise ApiError(400, "缺少模型 key")
        patch = {k: v for k, v in body.items() if k != "key"}
        if body.get("create"):
            try:
                model, registry = cli_models.upsert_model({"key": key, **patch})
            except ValueError as exc:
                raise ApiError(400, str(exc))
            return {"ok": True, "model": model, "registry": registry,
                    "created": True}
        model, registry = cli_models.update_model(key, patch)
        if not model:
            raise ApiError(404, "模型不存在：%s" % key)
        return {"ok": True, "model": model, "registry": registry}

    def cli_delete(self, key):
        key = str(key or "").strip()
        if not key:
            raise ApiError(400, "缺少模型 key")
        data = self.store.read()
        used_by = [str(port.get("id")) for port in data.get("ports") or []
                   if (port.get("cli_model") or {}).get("model") == key]
        if used_by:
            raise ApiError(400, "端口 %s 正在使用该 CLI 模型，请先在端口管理里解绑" % "、".join(used_by))
        model, registry = cli_models.delete_model(key)
        if not model:
            raise ApiError(404, "模型不存在：%s" % key)
        return {"ok": True, "key": key, "registry": registry}

    def cli_platform_save(self, body):
        try:
            platform = cli_models.save_platform_config(body)
        except ValueError as exc:
            raise ApiError(400, str(exc))
        return {"ok": True, "platform": platform,
                "platforms": cli_models.platform_list()}

    def cli_platform_probe(self, body):
        body = body or {}
        result = cli_models.probe_platform(body)
        candidates = result.get("candidates") or []
        platform_id = str(body.get("id") or "updream")
        added = []
        if body.get("merge") and candidates:
            added, _registry = cli_models.merge_probe(
                candidates, platform=platform_id,
                enabled=(platform_id in ("jimeng", "runninghub")))
        elif body.get("register") and candidates:
            for item in candidates:
                item = dict(item)
                item["platform"] = platform_id
                item["enabled"] = False
                defaults = dict(item.get("defaults") or {})
                defaults.setdefault("resolution", (item.get("resolutions") or ["720p"])[0])
                defaults.setdefault("duration", (item.get("durations") or [5])[0] or 5)
                defaults.setdefault("aspect_ratio", "16:9")
                item["defaults"] = defaults
                item.setdefault("params", {})
                try:
                    model, _registry = cli_models.upsert_model(item)
                    added.append(model)
                except ValueError:
                    continue
        return {"ok": True, "probe": result, "added": added,
                "registry": cli_models.load_registry(),
                "platforms": cli_models.platform_list()}

    def _save_cli_smoke(self, key, result):
        passed = bool(result.get("pass"))
        smoke = {
            "ok": passed,
            "at": schema.now_iso(),
            "method": "llm-mapping",
            "summary": str(result.get("summary") or "")[:300],
            "issues": [str(item)[:300] for item in (result.get("issues") or [])][:10],
            "confidence": result.get("confidence"),
        }
        model, _registry = cli_models.update_model(key, {"usable": passed, "smoke": smoke})
        return model

    def cli_model_smoke(self, body):
        """LLM 静态映射冒烟校验：不生成、不扣费，通过后标记为可用。"""
        key = str((body or {}).get("key") or "").strip()
        if not key:
            raise ApiError(400, "缺少模型 key")
        model = cli_models.get_model(key)
        if not model:
            raise ApiError(404, "模型不存在：%s" % key)
        live, cli_error = cli_models.smoke_metadata(key)
        if live is None:
            result = {
                "pass": False, "confidence": 0,
                "summary": cli_error or "CLI 实时元数据读取失败",
                "issues": [cli_error or "CLI 实时元数据读取失败"],
                "suggestions": [],
            }
            model = self._save_cli_smoke(key, result)
            return {"ok": True, "passed": False, "model": model, "result": result}
        data = self.store.read()
        llm = _effective_llm_config(data.get("base") or {}, data)
        if not llm.get("base_url"):
            raise ApiError(400, "未配置 LLM 地址：请先在「运行环境」里配置 LLM")
        if not llm.get("model"):
            raise ApiError(400, "未配置 LLM 模型名：请先在「运行环境」里配置 LLM")
        registry_summary, live_summary = _smoke_compact(model, live)
        client = llm_gateway.LLMClient(llm, timeout=90)
        try:
            reply = client.chat_json([
                {"role": "system", "content": SMOKE_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps({
                    "platform": model.get("platform") or "updream",
                    "registry_mapping": registry_summary,
                    "cli_live_metadata": live_summary,
                }, ensure_ascii=False)},
            ], timeout=90)
        except llm_gateway.LLMError as exc:
            raise ApiError(502, "LLM 映射校验失败：%s" % exc)
        if not isinstance(reply, dict):
            raise ApiError(502, "LLM 未返回 JSON 对象，无法判定映射")
        passed = reply.get("pass", reply.get("passed"))
        if isinstance(passed, str):
            passed = passed.strip().lower() in ("true", "yes", "pass", "1")
        else:
            passed = bool(passed)
        try:
            confidence = max(0.0, min(1.0, float(reply.get("confidence") or 0)))
        except (TypeError, ValueError):
            confidence = 0.0
        issues = reply.get("issues") or []
        if isinstance(issues, str):
            issues = [issues]
        result = {
            "pass": passed,
            "confidence": confidence,
            "summary": str(reply.get("summary") or ("映射校验通过" if passed else "映射校验未通过")),
            "issues": [str(item) for item in issues][:10],
            "suggestions": [str(item) for item in (reply.get("suggestions") or [])][:10],
        }
        model = self._save_cli_smoke(key, result)
        return {"ok": True, "passed": passed, "model": model, "result": result}

    # ---------------- 导出 / 导入（生成底座整体迁移） ----------------

    def _workflow_export_item(self, wf):
        item = {"workflow": copy.deepcopy(wf), "file": None, "files": []}
        candidates = []
        rel = wf.get("workflow_file") or ""
        if rel:
            candidates.append(("", rel))
        for variant_name, variant in (wf.get("variants") or {}).items():
            if not isinstance(variant, dict):
                continue
            for key in ("workflow_file", "workflow_file_fast"):
                vrel = variant.get(key) or ""
                if vrel:
                    candidates.append((variant_name, vrel))
        seen = set()
        for variant_name, rel_path in candidates:
            if rel_path in seen:
                continue
            seen.add(rel_path)
            absolute = paths.resolve(rel_path)
            if not os.path.isfile(absolute):
                continue
            with open(absolute, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            payload = {"path": rel_path, "name": os.path.basename(rel_path), "content": content}
            if variant_name:
                payload["variant"] = variant_name
            item["files"].append(payload)
            if not variant_name and rel_path == rel:
                item["file"] = {"name": os.path.basename(rel_path), "content": content}
        return item

    def export_workflow(self, workflow_id):
        data = self.store.read()
        wf = workflow_repo.find(data, workflow_id)
        if not wf:
            raise ApiError(404, "工作流不存在：%s" % workflow_id)
        return {"version": 1, "kind": "workflow",
                "exported_at": schema.now_iso(),
                "source": wf.get("backend") or "comfyui",
                **self._workflow_export_item(wf)}

    def export_cli(self, key):
        registry = cli_models.load_registry()
        model = next((item for item in registry.get("models") or []
                      if item.get("key") == key), None)
        if not model:
            raise ApiError(404, "CLI 模型不存在：%s" % key)
        platform = cli_models.get_platform_config(model.get("platform") or "updream") or {}
        pid = platform.get("id") or model.get("platform") or "updream"
        cli_path = str(platform.get("cli") or "")
        if not cli_path:
            if pid == "jimeng":
                cli_path = cli_models.resolve_jimeng_cli("")
            elif pid == "runninghub":
                cli_path = cli_models.resolve_rh_cli("")
            else:
                cli_path = cli_models.resolve_cli("")
        return {"version": 1, "kind": "cli-model", "exported_at": schema.now_iso(),
                "platform": platform, "model": copy.deepcopy(model),
                "command": {
                    "cli": cli_path,
                    "probe": "%s model list" % (cli_path or "<cli>"),
                    "model_arg": model.get("cli_model") or key,
                    "generate": "%s generate --model %s" % (
                        cli_path or "<cli>",
                        model.get("cli_model") or key),
                }}

    def export_bundle(self, include=""):
        data = self.store.read()
        sections = {part.strip() for part in str(include or "").split(",") if part.strip()}

        def selected(key):
            return not sections or key in sections

        def template_item(item):
            if not isinstance(item, dict):
                return item
            payload = copy.deepcopy(item)
            rel = str(payload.get("file") or "").strip()
            if rel:
                try:
                    with open(paths.resolve(rel), "r", encoding="utf-8") as fh:
                        payload["content"] = fh.read()
                except OSError:
                    pass
            return payload

        tpl = data.get("templates") or {}
        bundle = {"version": 1, "kind": "generation-base-bundle",
                  "exported_at": schema.now_iso()}
        if selected("workflows"):
            bundle["workflows"] = [self._workflow_export_item(wf)
                                   for wf in data.get("workflows") or []]
            bundle["registry"] = copy.deepcopy(data.get("registry") or [])
        if selected("ports"):
            bundle["ports"] = copy.deepcopy(data.get("ports") or [])
        if selected("templates"):
            bundle["templates"] = {
                "prompt": [template_item(item) for item in (tpl.get("prompt") or [])],
                "upscale": [template_item(item) for item in (tpl.get("upscale") or [])],
                "interp": [template_item(item) for item in (tpl.get("interp") or [])],
                "long_video": template_item(tpl.get("long_video") or {}),
            }
        if selected("cli"):
            bundle["cli"] = {
                "platforms": cli_models.load_platform_configs(),
                "models": cli_models.load_registry().get("models") or [],
            }
        # 标准中间层与 UPdream 模型模板：迁移时没带上，新机器会回落到默认契约
        if selected("standards"):
            bundle["standards"] = self._load_interface_json("interface_standards.json", {})
        if selected("updream_models"):
            bundle["updream_models"] = self._load_interface_json("mapping_templates.json", {})
        return bundle

    def _chain_workflow_id(self, port):
        """取端口当前绑定的工作流 id 与后端类型。"""
        default = (port or {}).get("default_workflow") or {}
        for backend in ("local", "cloud", "cli"):
            wid = str(default.get(backend) or "").strip()
            if wid:
                return wid, backend
        return "", ""

    def _chain_pipeline_id(self, workflow_id):
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", str(workflow_id or "")).strip("_")
        return "chain_" + (safe or "workflow") + "_v1"

    def _chain_file_name(self, workflow_id):
        safe = workflow_import.safe_filename(str(workflow_id or "")) or "workflow"
        if safe.lower().endswith(".json"):
            safe = safe[:-5]
        return safe + ".updream-chain.json"

    def _chain_next_port(self, ports):
        used = set()
        for item in ports or []:
            try:
                used.add(int(item.get("id")))
            except (TypeError, ValueError):
                continue
        candidate = max(used or [8099]) + 1
        while candidate in used or candidate == 8099:
            candidate += 1
        return str(candidate)

    def chains(self):
        """列出所有可单独分享的参数链路（端口 → 工作流 → 流水线）。"""
        data = self.store.read()
        doc = pipeline_store.load()
        rows = []
        for port in data.get("ports") or []:
            if not isinstance(port, dict):
                continue
            wid, backend = self._chain_workflow_id(port)
            wf = workflow_repo.find(data, wid) if wid else None
            if not wf:
                continue
            pipe_id = str((doc.get("bindings") or {}).get(str(port.get("id"))) or "")
            rows.append({
                "port_id": str(port.get("id") or ""),
                "port_label": port.get("label") or "",
                "type": port.get("type") or "",
                "backend": backend,
                "workflow_id": wid,
                "workflow_name": wf.get("name") or wid,
                "pipeline_id": pipe_id,
                "file_name": self._chain_file_name(wid),
            })
        return {"ok": True, "chains": rows}

    def export_chain(self, port_id):
        """导出一条完整参数链路：端口、工作流文件、映射、流水线和回传设置。"""
        data = self.store.read()
        port = next((item for item in data.get("ports") or []
                     if str(item.get("id")) == str(port_id)), None)
        if not port:
            raise ApiError(404, "端口不存在：%s" % port_id)
        wid, backend = self._chain_workflow_id(port)
        wf = workflow_repo.find(data, wid) if wid else None
        if not wf:
            raise ApiError(400, "端口 %s 未绑定工作流" % port_id)
        doc = pipeline_store.load()
        bound_id = str((doc.get("bindings") or {}).get(str(port.get("id"))) or "")
        source = next((item for item in doc.get("pipelines") or []
                       if item.get("id") == bound_id), None)
        if not source:
            source = next((item for item in doc.get("pipelines") or []
                           if item.get("id") == pipeline.PIPELINE_ID), None)
        pipeline_item = copy.deepcopy(source or {"steps": []})
        chain_pid = self._chain_pipeline_id(wid)
        pipeline_item["id"] = chain_pid
        pipeline_item["name"] = (wf.get("name") or wid) + " · 参数链路"
        if "builtin" in pipeline_item:
            pipeline_item["builtin"] = False
        wf_item = self._workflow_export_item(wf)
        registry = copy.deepcopy((data.get("registry") or {}).get(wid) or {})
        mapping = wf.get("mapping") or {}
        return {
            "version": 1,
            "kind": "updream-parameter-chain",
            "name": wf.get("name") or wid,
            "workflow_id": wid,
            "port_id": str(port.get("id")),
            "exported_at": schema.now_iso(),
            "file_name": self._chain_file_name(wid),
            "chain": {
                "port": copy.deepcopy(port),
                "workflow": wf_item,
                "pipeline": pipeline_item,
                "binding": {"port": str(port.get("id")), "pipeline": chain_pid},
            },
            "registry": {wid: registry} if registry else {},
            "return": {
                "protocol": port.get("protocol") or "",
                "save_node": mapping.get("save_node") or "",
                "postprocess": copy.deepcopy(mapping.get("postprocess") or {}),
                "pipeline_steps": [step.get("type") for step in
                                   (pipeline_item.get("steps") or [])],
            },
        }

    def _chain_conflict(self, chain, port_mode="auto"):
        """分析链路导入冲突，返回工作流/端口/流水线状态与建议端口。"""
        data = self.store.read()
        chain_data = chain.get("chain") or {}
        wf_item = chain_data.get("workflow") or {}
        wf = wf_item.get("workflow") or {}
        wid = str(chain.get("workflow_id") or wf.get("id") or "").strip()
        port_in = chain_data.get("port") or {}
        pid = str(chain.get("port_id") or port_in.get("id") or "").strip()
        ports = data.get("ports") or []
        existing = next((item for item in ports if str(item.get("id")) == pid), None)
        existing_wid = self._chain_workflow_id(existing)[0] if existing else ""
        conflict = bool(existing and existing_wid != wid)
        assigned = pid
        if conflict and port_mode not in ("overwrite", "skip"):
            assigned = self._chain_next_port(ports)
        if conflict and port_mode == "skip":
            assigned = ""
        return {
            "workflow_id": wid,
            "workflow_name": wf.get("name") or wid,
            "workflow_exists": bool(workflow_repo.find(data, wid)) if wid else False,
            "port_id": pid,
            "port_exists": bool(existing),
            "port_workflow_id": existing_wid,
            "port_conflict": conflict,
            "assigned_port": assigned,
            "pipeline_id": self._chain_pipeline_id(wid),
            "pipeline_exists": any(
                item.get("id") == self._chain_pipeline_id(wid)
                for item in (pipeline_store.load().get("pipelines") or [])),
        }

    def preview_chain(self, body):
        body = body or {}
        chain = body.get("chain") if isinstance(body.get("chain"), dict) else body
        info = self._chain_conflict(chain, str(body.get("port_mode") or "auto"))
        return {"ok": True, **info}

    def import_chain(self, body):
        """导入一条参数链路：工作流文件、映射、流水线、端口绑定一次写入。"""
        body = body or {}
        chain = body.get("chain") if isinstance(body.get("chain"), dict) else body
        if not isinstance(chain, dict):
            raise ApiError(400, "链路内容不是有效的 JSON")
        kind = str(chain.get("kind") or "")
        if kind and kind != "updream-parameter-chain":
            raise ApiError(400, "不是参数链路文件（kind=%s）" % kind)
        chain_data = chain.get("chain") or {}
        wf_item = chain_data.get("workflow")
        if not isinstance(wf_item, dict) or not isinstance(wf_item.get("workflow"), dict):
            raise ApiError(400, "链路缺少工作流内容")
        wf = wf_item["workflow"]
        wid = str(chain.get("workflow_id") or wf.get("id") or "").strip()
        if not wid:
            raise ApiError(400, "链路缺少工作流 ID")
        port_mode = str(body.get("port_mode") or "auto")
        overwrite = bool(body.get("overwrite"))
        info = self._chain_conflict(chain, port_mode)
        registry = chain.get("registry") or {}
        if isinstance(registry, dict) and "uid" in registry:
            registry = {wid: registry}
        imported = self.import_bundle({
            "bundle": {"workflows": [wf_item], "registry": registry, "ports": []},
            "overwrite": overwrite,
        }).get("imported") or {}

        port_in = copy.deepcopy(chain_data.get("port") or {})
        pid = str(port_in.get("id") or chain.get("port_id") or "").strip()
        warnings = []
        if info.get("port_conflict") and port_mode == "skip":
            warnings.append("端口 %s 已被其他链路占用，已跳过端口导入" % pid)
            return {"ok": True, "workflow_id": wid, "skipped_port": True,
                    "imported": imported, "warnings": warnings}
        if info.get("port_conflict") and port_mode not in ("overwrite", "skip"):
            pid = str(info.get("assigned_port") or self._chain_next_port(
                self.store.read().get("ports") or []))
            warnings.append("端口冲突，已自动分配到 %s" % pid)
        if not pid.isdigit():
            raise ApiError(400, "链路端口号无效：%s" % pid)
        backend = "local"
        default = port_in.get("default_workflow") or {}
        for name in ("local", "cloud", "cli"):
            if str(default.get(name) or "") == wid:
                backend = name
                break
        port_in["id"] = pid
        port_in.setdefault("default_workflow", {})[backend] = wid
        client = port_in.setdefault("updream_client", {})
        base = str(client.get("api_base") or "")
        if not base or "127.0.0.1" in base or "localhost" in base:
            client["api_base"] = "http://127.0.0.1:%s" % pid
        current = next((item for item in (self.store.read().get("ports") or [])
                        if str(item.get("id")) == pid), None)
        port_in["created_at"] = (current or {}).get("created_at") or schema.now_iso()
        port_in["updated_at"] = schema.now_iso()

        def mutator(config):
            ports = config.setdefault("ports", [])
            replaced = False
            rebuilt = []
            for item in ports:
                if str(item.get("id")) == pid:
                    rebuilt.append(port_in)
                    replaced = True
                else:
                    rebuilt.append(item)
            if not replaced:
                rebuilt.append(port_in)
            config["ports"] = rebuilt
            return {}

        self.store.mutate(mutator)
        chain_pid = self._chain_pipeline_id(wid)
        pipe = copy.deepcopy(chain_data.get("pipeline") or {"steps": []})
        pipe["id"] = chain_pid
        pipe["name"] = (wf.get("name") or wid) + " · 参数链路"
        if "builtin" in pipe:
            pipe["builtin"] = False
        if not (info.get("pipeline_exists") and not overwrite):
            result = pipeline_store.save_pipeline(pipe)
            if not result.get("ok"):
                raise ApiError(400, "流水线导入失败：%s" % "；".join(
                    result.get("errors") or ["未知错误"]))
        else:
            warnings.append("流水线 %s 已存在，按现有内容保留" % chain_pid)
        bind = pipeline_store.bind_port(pid, chain_pid)
        if not bind.get("ok"):
            raise ApiError(400, "端口绑定失败：%s" % "；".join(
                bind.get("errors") or ["未知错误"]))
        return {"ok": True, "workflow_id": wid, "port_id": pid,
                "pipeline_id": chain_pid, "imported": imported,
                "warnings": warnings, "port_renamed": pid != str(info.get("port_id"))}

    def import_bundle(self, body):
        body = body or {}
        bundle = body.get("bundle")
        if not isinstance(bundle, dict):
            raise ApiError(400, "导入内容不是有效的 JSON")
        overwrite = bool(body.get("overwrite"))
        workflows = bundle.get("workflows") or []
        registry_bundle = bundle.get("registry") or {}
        if isinstance(registry_bundle, dict):
            registry_rows = []
            for rid, row in registry_bundle.items():
                if isinstance(row, dict):
                    payload = copy.deepcopy(row)
                    payload["id"] = str(payload.get("id") or rid)
                    registry_rows.append(payload)
        elif isinstance(registry_bundle, list):
            registry_rows = registry_bundle
        else:
            registry_rows = []
        cli_bundle = bundle.get("cli") or {}
        imported = {"workflows": 0, "skipped": 0, "registry": 0, "skipped_registry": 0,
                    "cli_models": 0, "cli_platforms": 0,
                    "ports": 0, "skipped_ports": 0,
                    "templates": 0, "skipped_templates": 0,
                    "standards": 0, "skipped_standards": 0,
                    "updream_models": 0, "skipped_updream_models": 0}

        def write_interface_bundle(filename, payload, valid, key):
            """标准中间层与模型模板是单文件配置，只有显式覆盖时才写入。"""
            if not (isinstance(payload, dict) and valid(payload)):
                return
            if not overwrite:
                imported["skipped_" + key] += 1
                return
            target = os.path.join(paths.DATA_DIR, filename)
            # 内容语义相同就不动文件，避免无意义的改动与备份
            try:
                with open(target, "r", encoding="utf-8") as fh:
                    if json.load(fh) == payload:
                        imported["skipped_" + key] += 1
                        return
            except (OSError, ValueError):
                pass
            if os.path.isfile(target):
                stamp = schema.now_iso().replace("-", "").replace(":", "")[:14]
                try:
                    with open(target, "r", encoding="utf-8") as fh:
                        old = fh.read()
                    with open(target + ".bak_" + stamp, "w", encoding="utf-8") as fh:
                        fh.write(old)
                except OSError:
                    pass
            self._write_interface_json(filename, payload)
            imported[key] += 1

        write_interface_bundle(
            "interface_standards.json", bundle.get("standards"),
            lambda p: bool((p.get("media") or {}).get("video")), "standards")
        write_interface_bundle(
            "mapping_templates.json", bundle.get("updream_models"),
            lambda p: bool(p.get("models")), "updream_models")
        prepared = []
        os.makedirs(os.path.join(paths.BASE_DIR, "workflows", "library", "comfyui"),
                    exist_ok=True)
        existing_ids = {str(item.get("id")) for item in
                        (self.store.read().get("workflows") or [])}
        for item in workflows:
            wf = copy.deepcopy(item.get("workflow") or {})
            wid = str(wf.get("id") or "").strip()
            if not wid:
                imported["skipped"] += 1
                continue
            if wid in existing_ids and not overwrite:
                imported["skipped"] += 1
                continue
            file_info = item.get("file") or {}
            content = file_info.get("content")
            rel = wf.get("workflow_file") or ""
            if content:
                filename = workflow_import.safe_filename(wid) + ".json"
                rel = "workflows/library/comfyui/" + filename
                with open(os.path.join(paths.BASE_DIR, rel), "w",
                          encoding="utf-8") as f:
                    f.write(content)
            wf["workflow_file"] = rel
            original_rel = str((item.get("workflow") or {}).get("workflow_file") or "")
            for file_item in item.get("files") or []:
                if not isinstance(file_item, dict):
                    continue
                file_path = str(file_item.get("path") or "").strip().replace("\\", "/")
                content = file_item.get("content")
                if not file_path or content is None or file_path == original_rel:
                    continue
                if file_path.startswith("/") or ".." in file_path.split("/") or ":" in file_path:
                    continue
                absolute = paths.resolve(file_path)
                os.makedirs(os.path.dirname(absolute), exist_ok=True)
                with open(absolute, "w", encoding="utf-8") as f:
                    f.write(content)
            prepared.append(wf)

        def write_template_file(item):
            content = item.pop("content", None)
            rel = str(item.get("file") or "").strip().replace("\\", "/")
            if content is None or not rel:
                return
            if rel.startswith("/") or ".." in rel.split("/") or ":" in rel:
                return
            absolute = paths.resolve(rel)
            parent = os.path.dirname(absolute)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(absolute, "w", encoding="utf-8") as fh:
                fh.write(content)

        templates_bundle = bundle.get("templates") or {}
        if not isinstance(templates_bundle, dict):
            templates_bundle = {}
        prepared_templates = {}
        for kind in ("prompt", "upscale", "interp"):
            items = templates_bundle.get(kind) or []
            if isinstance(items, dict):
                items = [items]
            rows = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                payload = copy.deepcopy(item)
                write_template_file(payload)
                rows.append(payload)
            prepared_templates[kind] = rows
        long_video_item = templates_bundle.get("long_video")
        if isinstance(long_video_item, dict) and long_video_item:
            long_video_item = copy.deepcopy(long_video_item)
            write_template_file(long_video_item)
        else:
            long_video_item = None
        ports_bundle = bundle.get("ports") or []
        if not isinstance(ports_bundle, list):
            ports_bundle = []

        def mutator(config):
            entries = config.setdefault("workflows", [])
            for wf in prepared:
                exists = any(str(item.get("id")) == str(wf.get("id")) for item in entries)
                if exists and not overwrite:
                    imported["skipped"] += 1
                    continue
                entries = [item for item in entries
                           if str(item.get("id")) != str(wf.get("id"))]
                entries.append(wf)
                imported["workflows"] += 1
            config["workflows"] = entries
            registry = config.setdefault("registry", {})
            if not isinstance(registry, dict):
                registry = {}
            for row in registry_rows:
                rid = str(row.get("id") or "").strip()
                if not rid:
                    continue
                if rid in registry and not overwrite:
                    imported["skipped_registry"] += 1
                    continue
                payload = copy.deepcopy(row)
                payload.pop("id", None)
                registry[rid] = payload
                imported["registry"] += 1
            config["registry"] = registry
            ports = config.setdefault("ports", [])
            if not isinstance(ports, list):
                ports = []
            for port in ports_bundle:
                if not isinstance(port, dict):
                    continue
                pid = str(port.get("id") or "").strip()
                if not pid:
                    continue
                exists = any(str(item.get("id")) == pid for item in ports)
                if exists and not overwrite:
                    imported["skipped_ports"] += 1
                    continue
                ports = [item for item in ports if str(item.get("id")) != pid]
                ports.append(copy.deepcopy(port))
                imported["ports"] += 1
            config["ports"] = ports
            templates = config.setdefault("templates", {})
            if not isinstance(templates, dict):
                templates = {}
            for kind in ("prompt", "upscale", "interp"):
                current = templates.get(kind) or []
                if isinstance(current, dict):
                    current = [current]
                for tpl in prepared_templates.get(kind) or []:
                    tid = str(tpl.get("id") or "").strip()
                    if not tid:
                        continue
                    exists = any(str(item.get("id")) == tid for item in current)
                    if exists and not overwrite:
                        imported["skipped_templates"] += 1
                        continue
                    current = [item for item in current if str(item.get("id")) != tid]
                    current.append(tpl)
                    imported["templates"] += 1
                templates[kind] = current
            if long_video_item and long_video_item.get("id"):
                current_lv = templates.get("long_video")
                exists = (isinstance(current_lv, dict)
                          and str(current_lv.get("id")) == str(long_video_item.get("id")))
                if exists and not overwrite:
                    imported["skipped_templates"] += 1
                else:
                    templates["long_video"] = long_video_item
                    imported["templates"] += 1
            config["templates"] = templates
            return {}

        self.store.mutate(mutator)
        for platform in cli_bundle.get("platforms") or []:
            try:
                cli_models.save_platform_config(platform)
                imported["cli_platforms"] += 1
            except ValueError:
                continue
        cli_registry = cli_models.load_registry()
        existing_keys = {item.get("key") for item in cli_registry.get("models") or []}
        for item in cli_bundle.get("models") or []:
            key = item.get("key")
            if not key or (key in existing_keys and not overwrite):
                continue
            try:
                cli_models.upsert_model(item, registry=cli_registry)
                imported["cli_models"] += 1
            except ValueError:
                continue
        return {"ok": True, "imported": imported}

    # ---------------- 模型迁移 ----------------

    def migrate_scan(self, body):
        body = body or {}
        old_root = body.get("old_dir") or ""
        new_root = body.get("new_dir") or ""
        if not new_root:
            data = self.store.read()
            new_root = ((data.get("base") or {}).get("comfyui") or {}).get("dir") or ""
        old_scan = model_migrate.scan(old_root)
        new_scan = model_migrate.scan(new_root) if new_root else {
            "ok": False, "error": "未填写新 ComfyUI 目录", "categories": []}
        plan = model_migrate.build_plan(old_root, new_root,
                                        body.get("categories") or None)
        return {"ok": True, "old": old_scan, "new": new_scan, "plan": plan}

    def migrate_apply(self, body):
        body = body or {}
        categories = body.get("categories") or []
        if not categories:
            raise ApiError(400, "请至少选择一个模型目录")
        result = model_migrate.apply_plan(
            body.get("old_dir") or "", body.get("new_dir") or "",
            categories, mode=body.get("mode") or "junction",
            backup=bool(body.get("backup", True)))
        return {"ok": True, "result": result,
                "manifests": model_migrate.manifest_list()}

    def migrate_manifests(self):
        return {"ok": True, "manifests": model_migrate.manifest_list()}

    def migrate_rollback(self, body):
        batch_id = str((body or {}).get("id") or "").strip()
        if not batch_id:
            raise ApiError(400, "缺少批次 id")
        result = model_migrate.rollback(batch_id)
        result["manifests"] = model_migrate.manifest_list()
        return result

    # ---------------- 端口 ----------------

    def ports(self):
        data = self.store.read()
        summaries = workflow_repo.list_summaries(data)
        options = {
            "workflows": [{
                "id": s["id"], "name": s["name"], "type": s["type"],
                "generate_type": s["generate_type"],
                "backend": s["backend"], "archived": s["archived"],
                "variant": s.get("variant", ""), "tela": bool(s.get("tela")),
            } for s in summaries if not s["archived"]],
            "protocols": [
                {"id": key, "label": value["label"], "type": value["type"]}
                for key, value in schema.PORT_PROTOCOLS.items()
            ],
            "templates": {
                kind: [{"id": t.get("id"), "name": t.get("name", ""),
                        "media": t.get("media", "both"), "builtin": t.get("builtin", False)}
                       for t in items]
                for kind, items in (data.get("templates") or {}).items()
            },
            "cli_platforms": cli_models.platform_list(),
            "upscale_models": upscale_schema.model_list(),
        }
        return {
            "ports": [_public_port(p, data) for p in data.get("ports") or []],
            "options": options,
            "runninghub_key": secrets.runninghub_key_status(data.get("base")),
        }

    def save_port(self, body):
        data = self.store.read()
        port_id = str(body.get("id") or "").strip()
        original_id = str(body.get("original_id") or "").strip()
        if not port_id:
            raise ApiError(400, "端口号不能为空")
        try:
            port_num = int(port_id)
        except ValueError:
            raise ApiError(400, "端口号必须是数字")
        if port_num < 1024 or port_num > 65535:
            raise ApiError(400, "端口号超出范围")
        if port_id in schema.RESERVED_PORTS:
            raise ApiError(400, "端口 %s 保留给控制台" % port_id)
        lookup_id = original_id or port_id
        if lookup_id != port_id and any(str(p.get("id")) == port_id
                                        for p in data.get("ports") or []):
            raise ApiError(409, "端口 %s 已存在" % port_id)
        existing = next((p for p in data.get("ports") or []
                         if str(p.get("id")) == lookup_id), None)
        merged = copy.deepcopy(existing or {})
        merged.update({
            "id": port_id,
            "label": (body.get("label") or (existing or {}).get("label")
                      or ("端口 %s" % port_id)).strip(),
            "enabled": bool(body.get("enabled", True)),
            "type": body.get("type") or (existing or {}).get("type") or "video",
        })
        protocol = body.get("protocol") or merged.get("protocol")
        if protocol not in schema.PORT_PROTOCOLS:
            raise ApiError(400, "未知协议：%s" % protocol)
        merged["protocol"] = protocol
        expected_type = schema.PORT_PROTOCOLS[protocol]["type"]
        if merged["type"] != expected_type:
            raise ApiError(400, "协议 %s 只能用于 %s 端口" % (protocol, expected_type))

        backends = merged.get("backends") or {}
        incoming_backends = body.get("backends") or {}
        backends.update({
            "local": bool(incoming_backends.get("local", backends.get("local"))),
            "cloud": bool(incoming_backends.get("cloud", backends.get("cloud"))),
            "cli": bool(incoming_backends.get("cli", backends.get("cli"))),
            "local_concurrency": max(1, _json_int(
                incoming_backends.get("local_concurrency",
                                      backends.get("local_concurrency", 1)), 1)),
        })
        merged["backends"] = backends

        defaults = merged.get("default_workflow") or {}
        incoming_defaults = body.get("default_workflow") or {}
        defaults.update({
            "local": str(incoming_defaults.get("local", defaults.get("local")) or "").strip(),
            "cloud": str(incoming_defaults.get("cloud", defaults.get("cloud")) or "").strip(),
            "cli": str(incoming_defaults.get("cli", defaults.get("cli")) or "").strip(),
        })
        kind_labels = {"local": "本地", "cloud": "云端", "cli": "CLI"}
        for kind, expected_backend in (("local", "comfyui"), ("cloud", "runninghub"),
                                       ("cli", "updream_cli")):
            wid = defaults.get(kind)
            if wid:
                wf = workflow_repo.find(data, wid)
                if not wf:
                    raise ApiError(400, "工作流不存在：%s" % wid)
                if wf.get("type", "video") != merged["type"]:
                    # 视频端口允许绑定「功能」类工作流（超分 / 插帧等 other 类型）
                    if not (merged["type"] == "video" and wf.get("type") == "other"):
                        raise ApiError(400, "工作流 %s 的类型与端口不一致" % wid)
                if wf.get("backend") != expected_backend:
                    raise ApiError(400, "端口%s只能绑定 %s 工作流：%s"
                                   % (kind_labels[kind], expected_backend, wid))
        merged["default_workflow"] = defaults

        if "updream_model" in body:
            model_key = str(body.get("updream_model") or "").strip()
            if model_key:
                template_file = self._load_interface_json(
                    "mapping_templates.json",
                    {"version": 0, "templates": [], "models": {}})
                candidate = (template_file.get("models") or {}).get(model_key) or {}
                if not candidate:
                    raise ApiError(400, "UPdream 模型不存在：%s" % model_key)
                if str(candidate.get("type") or "") != merged["type"]:
                    raise ApiError(400, "UPdream 模型 %s 的类型与端口不一致" % model_key)
                merged["updream_model"] = model_key
            else:
                merged.pop("updream_model", None)

        templates = data.get("templates") or {}
        refs = {
            "prompt": ("enhancer", "template"),
            "upscale": ("upscale", "template"),
            "interp": ("interp", "template"),
            "long_video": ("long_video", "template"),
        }
        for kind, (section, field) in refs.items():
            ref = (merged.get(section) or {}).get(field)
            ids = {t.get("id") for t in templates.get(kind) or []}
            if ref and ref not in ids:
                raise ApiError(400, "%s 模板不存在：%s" % (kind, ref))

        for section in ("enhancer", "upscale", "interp", "long_video", "cli_model"):
            if isinstance(body.get(section), dict):
                target = merged.setdefault(section, {})
                target.update(copy.deepcopy(body[section]))
        client = merged.setdefault("updream_client", {})
        incoming_client = body.get("updream_client") or {}
        for key in ("api_base", "model_name", "endpoint_id", "notes"):
            if key in incoming_client:
                client[key] = str(incoming_client.get(key) or "")
        api_key = incoming_client.get("api_key")
        if api_key == "__CLEAR__":
            client["api_key"] = ""
        elif api_key:
            client["api_key"] = str(api_key).strip()
        client.setdefault("api_base", "http://127.0.0.1:%s" % port_id)
        if lookup_id != port_id and client.get("api_base") in (
                "", "http://127.0.0.1:%s" % lookup_id, "http://localhost:%s" % lookup_id):
            client["api_base"] = "http://127.0.0.1:%s" % port_id

        schema._normalize_port(merged, data.get("workflows") or [])
        merged["updated_at"] = schema.now_iso()

        def mutator(config):
            ports = config.setdefault("ports", [])
            replaced = False
            for index, item in enumerate(ports):
                if str(item.get("id")) == lookup_id:
                    ports[index] = merged
                    replaced = True
                    break
            if not replaced:
                merged.setdefault("created_at", schema.now_iso())
                ports.append(merged)
            settings = config.setdefault("settings", {})
            mapping = settings.setdefault("port_workflows", {})
            if lookup_id != port_id:
                old_value = mapping.pop(lookup_id, None)
                if old_value and not mapping.get(port_id):
                    mapping[port_id] = old_value
            if backends.get("cloud") and not backends.get("local") and defaults.get("cloud"):
                mapping[port_id] = defaults["cloud"]
            elif backends.get("local") and not backends.get("cloud") and defaults.get("local"):
                mapping[port_id] = defaults["local"]
            elif not backends.get("local") and not backends.get("cloud") and not backends.get("cli"):
                mapping.pop(port_id, None)
            return copy.deepcopy(merged)
        self.store.mutate(mutator)
        return {"ok": True, "port": _public_port(merged, self.store.read())}

    def save_port_workflow_settings(self, port_id, body):
        """保存端口专属工作流设置（只改 workflow_settings，不动端口其它字段）。"""
        settings = (body or {}).get("settings", body)
        if not isinstance(settings, dict):
            raise ApiError(400, "设置必须是对象")
        port_id = str(port_id)
        found = False
        current = self.store.read()
        existing = next((p for p in (current.get("ports") or []) if str(p.get("id")) == port_id), None)
        if existing is None:
            raise ApiError(404, "端口不存在：%s" % port_id)
        if not (existing.get("backends") or {}).get("local"):
            raise ApiError(400, "云端/CLI 端口没有本地工作流设置")

        def mutator(config):
            nonlocal found
            for port in config.get("ports") or []:
                if str(port.get("id")) == port_id:
                    merged = copy.deepcopy(port.get("workflow_settings") or {})
                    merged.update(copy.deepcopy(settings))
                    port["workflow_settings"] = merged
                    port["updated_at"] = schema.now_iso()
                    found = True
                    return copy.deepcopy(port)
            return None
        updated = self.store.mutate(mutator)
        if not found or updated is None:
            raise ApiError(404, "端口不存在：%s" % port_id)
        return {"ok": True, "port": _public_port(updated, self.store.read())}

    def delete_port(self, port_id):
        if str(port_id) in schema.RESERVED_PORTS:
            raise ApiError(400, "端口 %s 保留给控制台" % port_id)
        removed = self.store.delete_port(port_id)
        if not removed:
            raise ApiError(404, "端口不存在：%s" % port_id)

        def mutator(config):
            mapping = (config.get("settings") or {}).get("port_workflows") or {}
            mapping.pop(str(port_id), None)
        self.store.mutate(mutator)
        return {"ok": True, "removed": removed}

    def reorder_ports(self, ids):
        wanted = [str(item).strip() for item in (ids or []) if str(item).strip()]
        if not wanted:
            raise ApiError(400, "ids 不能为空")

        def mutator(config):
            ports = config.get("ports") or []
            by_id = {str(item.get("id")): item for item in ports}
            ordered = []
            for port_id in wanted:
                item = by_id.pop(port_id, None)
                if item is not None:
                    ordered.append(item)
            ordered.extend(by_id.values())
            config["ports"] = ordered
            return {"count": len(ordered)}
        result = self.store.mutate(mutator) or {}
        return {"ok": True, "count": result.get("count", 0),
                "ports": [str(item.get("id")) for item in self.store.list_ports()]}

    # ---------------- 底座 ----------------

    def save_base(self, section, body):
        if section not in ("comfyui", "llm", "runninghub"):
            raise ApiError(404, "未知底座：%s" % section)
        values = copy.deepcopy(body or {})
        if section in ("llm", "runninghub"):
            if values.get("api_key") == "__CLEAR__":
                values["api_key"] = ""
            elif not values.get("api_key"):
                values.pop("api_key", None)
        search = values.get("search")
        if isinstance(search, dict):
            if search.get("api_key") == "__CLEAR__":
                search["api_key"] = ""
            elif not search.get("api_key"):
                search.pop("api_key", None)

        allowed = {
            "comfyui": ("url", "dir", "wait", "host", "port"),
            "llm": ("endpoint_id", "engine", "base_url", "api_key", "model", "temperature", "max_tokens",
                    "timeout", "search"),
            "runninghub": ("base_url", "api_key", "api_key_env", "keys_file", "keys_name"),
        }[section]
        values = {k: v for k, v in values.items() if k in allowed}
        if section == "comfyui" and values.get("dir"):
            values["dir"] = paths.store(str(values["dir"]).strip())

        endpoint_row = None
        if section == "llm" and values.get("endpoint_id"):
            endpoint_row = _find_llm_endpoint(self.store.read(), values["endpoint_id"])
            if not endpoint_row:
                raise ApiError(404, "LLM 端点不存在：%s" % values["endpoint_id"])
            if (endpoint_row.get("kind") or "openai") == "comfyui":
                raise ApiError(400, "执行底座 LLM 不支持 ComfyUI 端点")

        def mutator(config):
            if section == "llm" and endpoint_row:
                values["base_url"] = str(endpoint_row.get("base_url") or "")
                values["api_key"] = ""
                values.pop("engine", None)
            target = config.setdefault("base", {}).setdefault(section, {})
            for key, value in values.items():
                if isinstance(value, dict) and isinstance(target.get(key), dict):
                    target[key].update(value)
                else:
                    target[key] = value
            settings = config.setdefault("settings", {})
            if section == "comfyui":
                if "url" in values:
                    settings["comfyui_url"] = values["url"]
                if "dir" in values:
                    settings["comfyui_dir"] = values["dir"]
                if "wait" in values:
                    settings["comfyui_wait"] = _json_int(values["wait"], 900)
                if "host" in values:
                    settings["comfyui_host"] = values["host"]
                if "port" in values:
                    settings["comfyui_port"] = _json_int(values["port"], 8188)
            elif section == "runninghub":
                if "base_url" in values:
                    settings["runninghub_url"] = values["base_url"]
            return _public_base(config.get("base"))
        base = self.store.mutate(mutator)
        seeded = None
        if section == "runninghub":
            # 密钥保存后立即补齐内置云端工作流，无需再手动导入
            try:
                seeded = cloud_seed.ensure_builtins(self.store)
            except Exception:
                seeded = None
        return {"ok": True, "base": base, "cloud_seed": seeded}

    # ---------------- 目录选择 ----------------

    @staticmethod
    def _windows_drives():
        drives = []
        for code in range(ord("A"), ord("Z") + 1):
            root = chr(code) + ":\\"
            if os.path.isdir(root):
                drives.append({"name": root, "path": root,
                               "launcher": os.path.isfile(os.path.join(root, "run_nvidia_gpu.bat"))})
        return drives

    def fs_dirs(self, path):
        """列出本机目录，供 ComfyUI 安装目录选择器使用。"""
        raw = str(path or "").strip().strip('"').strip("'")
        if not raw:
            if os.name == "nt":
                return {"current": "", "parent": "", "launcher": False,
                        "entries": self._windows_drives()}
            raw = "/"
        if re.match(r"^[A-Za-z]:$", raw):
            raw += "\\"
        current = paths.resolve(raw)
        if not os.path.isdir(current):
            raise ApiError(400, "目录不存在：%s" % current)
        launcher = os.path.isfile(os.path.join(current, "run_nvidia_gpu.bat"))
        trimmed = current.rstrip("\\/")
        if os.name == "nt" and len(trimmed) <= 2:
            parent = ""
        else:
            parent = os.path.dirname(trimmed)
        try:
            names = os.listdir(current)
        except OSError as exc:
            raise ApiError(400, "无法读取目录：%s" % exc)
        entries = []
        for name in names:
            if name.startswith("."):
                continue
            full = os.path.join(current, name)
            try:
                if not os.path.isdir(full):
                    continue
            except OSError:
                continue
            entries.append({
                "name": name,
                "path": full,
                "launcher": os.path.isfile(os.path.join(full, "run_nvidia_gpu.bat")),
            })
        entries.sort(key=lambda item: (not item["launcher"], item["name"].lower()))
        return {"current": current, "parent": parent, "launcher": launcher, "entries": entries}

    def comfyui_validate_dir(self, body):
        """校验 ComfyUI 安装目录：必须包含 run_nvidia_gpu.bat。"""
        raw = str((body or {}).get("path") or "").strip().strip('"').strip("'") \
            or "ComfyUI_windows_portable"
        target = paths.resolve(raw)
        launcher_file = os.path.join(target, "run_nvidia_gpu.bat")
        main_file = os.path.join(target, "ComfyUI", "main.py")
        exists = os.path.isdir(target)
        launcher = os.path.isfile(launcher_file)
        main_py = os.path.isfile(main_file)
        checks = [
            {"name": "目录存在", "ok": exists, "detail": target},
            {"name": "run_nvidia_gpu.bat", "ok": launcher,
             "detail": launcher_file if launcher else "未找到启动文件"},
        ]
        if main_py:
            checks.append({"name": "ComfyUI/main.py", "ok": True, "detail": main_file})
        ok = exists and launcher
        return {
            "ok": ok,
            "path": raw,
            "absolute": target,
            "launcher": launcher,
            "main_py": main_py,
            "checks": checks,
            "error": "" if ok else ("目录不存在" if not exists else "缺少 run_nvidia_gpu.bat"),
        }

    # ---------------- 模板 ----------------

    def templates(self):
        data = self.store.read()
        out = {}
        for kind, items in (data.get("templates") or {}).items():
            rows = []
            for tpl in items:
                row = copy.deepcopy(tpl)
                if row.get("file"):
                    absolute = paths.resolve(row["file"])
                    row["file_exists"] = os.path.exists(absolute)
                    row["file_size"] = os.path.getsize(absolute) \
                        if os.path.exists(absolute) else 0
                rows.append(row)
            out[kind] = rows
        return {"templates": out}

    def _template(self, kind, template_id):
        data = self.store.read()
        for tpl in (data.get("templates") or {}).get(kind) or []:
            if tpl.get("id") == template_id:
                return tpl
        raise ApiError(404, "模板不存在：%s/%s" % (kind, template_id))

    def template_content(self, kind, template_id):
        tpl = self._template(kind, template_id)
        if tpl.get("file"):
            absolute = paths.resolve(tpl["file"])
            try:
                with open(absolute, "r", encoding="utf-8") as f:
                    content = f.read()
            except OSError as exc:
                raise ApiError(400, "模板文件读取失败：%s" % exc)
            return {"kind": kind, "id": template_id, "type": "file",
                    "file": tpl["file"], "content": content}
        return {"kind": kind, "id": template_id, "type": "json",
                "content": tpl.get("params") or {}, "local": tpl.get("local"),
                "cloud": tpl.get("cloud")}

    def save_template_content(self, kind, template_id, body):
        tpl = self._template(kind, template_id)
        content = body.get("content")
        if tpl.get("file"):
            if not isinstance(content, str):
                raise ApiError(400, "content 必须是字符串")
            absolute = paths.resolve(tpl["file"])
            base_dir = os.path.abspath(paths.BASE_DIR)
            if not os.path.abspath(absolute).startswith(base_dir):
                raise ApiError(400, "模板路径越界")
            if len(content.encode("utf-8")) > 2 * 1024 * 1024:
                raise ApiError(400, "模板内容超过 2MB")
            backup_dir = os.path.join(paths.DATA_DIR, "template_backups", kind)
            os.makedirs(backup_dir, exist_ok=True)
            if os.path.exists(absolute):
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                shutil.copy2(absolute, os.path.join(
                    backup_dir, "%s_%s.md" % (template_id, stamp)))
            os.makedirs(os.path.dirname(absolute), exist_ok=True)
            tmp = absolute + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(content)
            os.replace(tmp, absolute)
            return {"ok": True, "kind": kind, "id": template_id,
                    "length": len(content), "file": tpl["file"]}
        if not isinstance(content, dict):
            raise ApiError(400, "JSON 模板的 content 必须是对象")
        self.store.update_template(kind, template_id, {"params": content})
        return {"ok": True, "kind": kind, "id": template_id}

    def save_template(self, kind, template_id, body):
        if kind not in ("prompt", "upscale", "interp", "long_video"):
            raise ApiError(404, "未知模板类型：%s" % kind)
        patch = copy.deepcopy(body or {})
        if "llm_endpoint" in patch and kind in ("prompt", "long_video"):
            endpoint_id = str(patch.get("llm_endpoint") or "").strip()
            patch["llm_endpoint"] = endpoint_id
            if endpoint_id:
                row = _find_llm_endpoint(self.store.read(), endpoint_id)
                if not row:
                    raise ApiError(400, "LLM 端点不存在：%s" % endpoint_id)
                if kind == "long_video" and (row.get("kind") or "openai") == "comfyui":
                    raise ApiError(400, "长视频模板不支持 ComfyUI 本地 LLM，请选择 OpenAI 兼容服务")
        if kind in ("prompt", "long_video"):
            if "llm_model" in patch:
                patch["llm_model"] = str(patch.get("llm_model") or "").strip()

            def optional_number(field, low, high, integer=False):
                if field not in patch:
                    return
                raw = patch.get(field)
                if raw is None or raw == "":
                    patch[field] = None
                    return
                try:
                    value = float(raw)
                except (TypeError, ValueError):
                    raise ApiError(400, "%s 必须是数字" % field)
                if value < low or value > high:
                    raise ApiError(400, "%s 超出范围（%s-%s）" % (field, low, high))
                patch[field] = int(value) if integer else round(value, 2)

            optional_number("llm_temperature", 0, 2)
            optional_number("llm_max_tokens", 1, 200000, integer=True)
            optional_number("llm_timeout", 1, 600, integer=True)
            if "llm_unload_after" in patch:
                patch["llm_unload_after"] = bool(patch.get("llm_unload_after"))
        tpl = self.store.update_template(kind, template_id, patch)
        return {"ok": True, "template": tpl}

    def create_template(self, kind, body):
        if kind not in ("prompt", "upscale", "interp", "long_video"):
            raise ApiError(404, "未知模板类型：%s" % kind)
        template_id = (body.get("id") or "").strip()
        if not template_id or not all(c.isalnum() or c in "_-" for c in template_id):
            raise ApiError(400, "模板 id 只能包含字母、数字、下划线和短横线")
        data = self.store.read()
        existing = (data.get("templates") or {}).get(kind) or []
        if any(t.get("id") == template_id for t in existing):
            raise ApiError(400, "模板已存在：%s" % template_id)
        if kind in ("prompt", "long_video"):
            source = (body.get("source_file") or "").strip()
            if source and not os.path.exists(paths.resolve(source)):
                raise ApiError(400, "源文件不存在：%s" % source)
            target_rel = os.path.join("data", "templates", kind, template_id + ".md")
            target_abs = paths.resolve(target_rel)
            os.makedirs(os.path.dirname(target_abs), exist_ok=True)
            if source:
                shutil.copy2(paths.resolve(source), target_abs)
            else:
                with open(target_abs, "w", encoding="utf-8") as f:
                    f.write("")
            body = dict(body)
            body["file"] = target_rel.replace("\\", "/")
        tpl = self.store.update_template(kind, template_id, body)
        return {"ok": True, "template": tpl}

    def delete_template(self, kind, template_id, force=False):
        tpl = self._template(kind, template_id)
        if tpl.get("builtin"):
            raise ApiError(400, "内置模板不可删除，可改名或改内容")
        data = self.store.read()
        field = {"prompt": "enhancer", "upscale": "upscale", "interp": "interp",
                 "long_video": "long_video"}.get(kind)
        users = []
        for port in data.get("ports") or []:
            section = port.get(field) or {}
            if section.get("template") == template_id:
                users.append(port)
        if users and not force:
            raise ApiError(400, "端口 %s 正在使用该模板；可先切换端口模板，或确认后强制删除并回退到默认模板"
                           % "、".join(str(p.get("id")) for p in users))
        if users:
            items = [t for t in (data.get("templates") or {}).get(kind) or []
                     if t.get("builtin") and t.get("id") != template_id]
            media = tpl.get("media") or ""
            fallback = next((t for t in items if t.get("media") in (media, "both")), None)
            if not fallback and items:
                fallback = items[0]
            fallback_id = (fallback or {}).get("id") or ""
            detached = []

            def mutator(cfg):
                for port in cfg.get("ports") or []:
                    section = port.get(field) or {}
                    if section.get("template") == template_id:
                        section["template"] = fallback_id
                        detached.append(str(port.get("id")))
                templates = cfg.get("templates") or {}
                templates[kind] = [t for t in templates.get(kind) or []
                                   if t.get("id") != template_id]
                return detached

            self.store.mutate(mutator)
            return {"ok": True, "detached_ports": detached, "fallback": fallback_id}
        self.store.delete_template(kind, template_id)
        return {"ok": True}

    # ---------------- 即时测试 ----------------

    def test_comfyui(self, body):
        data = self.store.read()
        configured = (data.get("base") or {}).get("comfyui") or {}
        url = (body.get("url") or configured.get("url") or "").strip()
        if not url:
            raise ApiError(400, "请填写 ComfyUI 地址")
        return comfy_client.probe(url, timeout=float(body.get("timeout") or 4))

    def test_llm(self, body):
        data = self.store.read()
        base = data.get("base") or {}
        config = _effective_llm_config(base, data)
        endpoint_id = str((body or {}).get("endpoint_id") or "").strip()
        if endpoint_id:
            row = _find_llm_endpoint(data, endpoint_id)
            if row and (row.get("kind") or "openai") != "comfyui":
                config["endpoint_id"] = endpoint_id
                config["base_url"] = str(row.get("base_url") or "").strip()
                config["api_key"] = _endpoint_api_key(row, base)
                config["engine"] = "runninghub" if endpoint_id == "runninghub" else "lmstudio"
        engine = str((body or {}).get("engine") or config.get("engine") or "").strip().lower()
        if engine == "runninghub" and not endpoint_id:
            config["base_url"] = RUNNINGHUB_LLM_URL
            key, _source = secrets.resolve_runninghub_key(base)
            if key:
                config["api_key"] = key
        if body.get("base_url"):
            config["base_url"] = body["base_url"]
        if body.get("model"):
            config["model"] = body["model"]
        api_key = body.get("api_key")
        if api_key == "__CLEAR__":
            config["api_key"] = ""
        elif api_key:
            config["api_key"] = api_key
        if not config.get("base_url"):
            raise ApiError(400, "请填写 LLM 地址")
        timeout = float(body.get("timeout") or 8)
        result = llm_gateway.test(config, timeout=timeout)
        return self._with_enhancer_chat_probe(result, config, timeout)

    def _probe_enhancer_chat(self, cfg, timeout):
        return _probe_llm_chat(cfg, timeout)

    def _with_enhancer_chat_probe(self, result, cfg, timeout):
        if not result.get("ok") or result.get("mode") == "comfyui":
            return result
        passed, error = self._probe_enhancer_chat(cfg, timeout)
        if not passed:
            result["ok"] = False
            result["error"] = "对话请求失败：%s" % error
        return result

    def test_enhancer(self, body):
        """提示词优化 LLM 连通性：/models 之外再做一次真实对话测试。"""
        body = body or {}
        engine = str(body.get("engine") or "lmstudio").strip().lower()
        data = self.store.read()
        base = data.get("base") or {}
        settings = data.get("settings") or {}
        timeout = float(body.get("timeout") or 10)
        endpoint_id = str(body.get("endpoint_id") or "").strip()
        if endpoint_id:
            row = _find_llm_endpoint(data, endpoint_id)
            if not row:
                raise ApiError(404, "LLM 端点不存在：%s" % endpoint_id)
            lm_cfg = body.get("lmstudio") or {}
            model = str(body.get("model") or lm_cfg.get("model") or "").strip()
            result = self._test_endpoint_row(row, base, model=model, timeout=timeout)
            if str(row.get("kind") or "openai") != "comfyui":
                base_url = str(row.get("base_url") or "")
                if not model and "llm.runninghub.cn" in base_url:
                    model = DEFAULT_ENHANCER_MODEL
                cfg = {"base_url": base_url,
                       "api_key": _endpoint_api_key(row, base) or "lm-studio",
                       "model": model}
                result = self._with_enhancer_chat_probe(result, cfg, timeout)
            return result
        if engine == "comfyui":
            url = str(((base.get("comfyui") or {}).get("url") or "")).rstrip("/")
            if not url:
                return {"ok": False, "mode": "comfyui", "error": "未配置 ComfyUI 地址", "models": []}
            started = time.time()
            try:
                _http_json(url + "/system_stats", timeout)
                return {"ok": True, "mode": "comfyui", "models": [],
                        "latency_ms": int((time.time() - started) * 1000), "error": ""}
            except Exception as exc:
                return {"ok": False, "mode": "comfyui", "error": str(exc), "models": []}
        if engine == "runninghub":
            model = str(body.get("cloud_model") or
                        ((settings.get("prompt_enhancer_cloud") or {}).get("model")) or
                        DEFAULT_ENHANCER_MODEL)
            key, _source = secrets.resolve_runninghub_key(base)
            if not key:
                return {"ok": False, "mode": "runninghub", "models": [],
                        "error": "未配置 RunningHub Key：在运行状态页填写 RunningHub Key，或设置环境变量"}
            cfg = {"base_url": RUNNINGHUB_LLM_URL, "api_key": key,
                   "model": model, "timeout": timeout}
            return self._with_enhancer_chat_probe(
                llm_gateway.test(cfg, timeout=timeout), cfg, timeout)
        lm = body.get("lmstudio") or {}
        cfg = {
            "base_url": str(lm.get("base_url") or "").strip(),
            "api_key": str(lm.get("api_key") or "").strip() or "lm-studio",
            "model": str(lm.get("model") or "").strip(),
            "timeout": timeout,
        }
        if not cfg["base_url"]:
            return {"ok": False, "mode": "lmstudio", "error": "请填写 LM Studio 服务地址", "models": []}
        return self._with_enhancer_chat_probe(
            llm_gateway.test(cfg, timeout=timeout), cfg, timeout)

    def probe_port(self, body):
        port_id = str(body.get("id") or "").strip()
        if not port_id:
            raise ApiError(400, "缺少端口号")
        return _probe_port(port_id, float(body.get("timeout") or 3.0))

    # ---------------- LLM（执行底座 / 提示词优化，分开配置） ----------------

    # ---------------- LLM 端点（OpenAI 兼容，两处 LLM 共用） ----------------

    def llm_endpoints(self):
        data = self.store.read()
        base = data.get("base") or {}
        rows = [_endpoint_public(row, base)
                for row in _llm_endpoint_rows(data.get("settings") or {})]
        return {"ok": True, "endpoints": rows}

    def _test_endpoint_row(self, row, base, model="", timeout=12):
        if (row.get("kind") or "openai") == "comfyui":
            comfy_url = str(((base or {}).get("comfyui") or {}).get("url") or "").rstrip("/")
            if not comfy_url:
                return {"ok": False, "mode": "comfyui", "models": [], "error": "未配置 ComfyUI 地址"}
            started = time.time()
            try:
                _http_json(comfy_url + "/system_stats", timeout)
                return {"ok": True, "mode": "comfyui", "models": [],
                        "latency_ms": int((time.time() - started) * 1000), "error": ""}
            except Exception as exc:
                return {"ok": False, "mode": "comfyui", "error": str(exc), "models": []}
        cfg = {
            "base_url": str(row.get("base_url") or "").strip(),
            "api_key": _endpoint_api_key(row, base) or "lm-studio",
            "model": str(model or "").strip(),
            "timeout": timeout,
        }
        if not cfg["base_url"]:
            return {"ok": False, "mode": "openai", "error": "请填写 Base URL", "models": []}
        return llm_gateway.test(cfg, timeout=timeout)

    def save_llm_endpoint(self, body):
        body = body or {}
        data = self.store.read()
        base = data.get("base") or {}
        endpoint_id = str(body.get("id") or "").strip()
        name = str(body.get("name") or "").strip()
        base_url = str(body.get("base_url") or "").strip()
        kind = str(body.get("kind") or "openai").strip().lower()
        if kind not in ("openai", "comfyui"):
            raise ApiError(400, "未知端点类型：%s" % kind)
        api_key = body.get("api_key")
        existing = _find_llm_endpoint(data, endpoint_id) if endpoint_id else None
        if not endpoint_id:
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            if not slug:
                slug = "ep-" + uuid.uuid4().hex[:8]
            used = {str(r.get("id")) for r in _llm_endpoint_rows(data.get("settings") or {})}
            endpoint_id = slug
            index = 2
            while endpoint_id in used:
                endpoint_id = "%s-%d" % (slug, index)
                index += 1
        if not name:
            name = endpoint_id
        if kind != "comfyui" and not base_url:
            raise ApiError(400, "请填写 Base URL")
        candidate = {
            "id": endpoint_id,
            "name": name,
            "base_url": base_url,
            "kind": kind,
            "api_key": (api_key if isinstance(api_key, str) and api_key and api_key != "__CLEAR__"
                        else str((existing or {}).get("api_key") or "")),
        }
        test_result = None
        if body.get("verify"):
            test_result = self._test_endpoint_row(
                candidate, base, model=body.get("model") or "",
                timeout=float(body.get("timeout") or 12))
            if not test_result.get("ok"):
                return {"ok": False, "error": test_result.get("error") or "连接测试失败",
                        "test": test_result}

        def mutator(config):
            settings = config.setdefault("settings", {})
            rows = settings.setdefault("llm_endpoints", [])
            target = None
            for item in rows:
                if isinstance(item, dict) and str(item.get("id")) == endpoint_id:
                    target = item
                    break
            if target is None:
                target = {"id": endpoint_id}
                rows.append(target)
            target["name"] = name
            target["kind"] = kind
            if kind != "comfyui":
                target["base_url"] = base_url
            if api_key == "__CLEAR__":
                target["api_key"] = ""
            elif isinstance(api_key, str) and api_key.strip():
                target["api_key"] = api_key.strip()
            if endpoint_id == "runninghub":
                rh = config.setdefault("base", {}).setdefault("runninghub", {})
                if api_key == "__CLEAR__":
                    rh["api_key"] = ""
                elif isinstance(api_key, str) and api_key.strip():
                    rh["api_key"] = api_key.strip()

        self.store.mutate(mutator)
        data = self.store.read()
        base = data.get("base") or {}
        rows = [_endpoint_public(row, base)
                for row in _llm_endpoint_rows(data.get("settings") or {})]
        return {"ok": True, "id": endpoint_id, "test": test_result, "endpoints": rows}

    def delete_llm_endpoint(self, endpoint_id):
        endpoint_id = str(endpoint_id or "").strip()
        if not endpoint_id:
            raise ApiError(400, "缺少端点 ID")
        data = self.store.read()
        row = _find_llm_endpoint(data, endpoint_id)
        if row is None:
            raise ApiError(404, "端点不存在：%s" % endpoint_id)
        if row.get("builtin"):
            raise ApiError(400, "内置端点不可删除：%s" % endpoint_id)
        base = data.get("base") or {}
        if str((base.get("llm") or {}).get("endpoint_id") or "") == endpoint_id:
            raise ApiError(400, "该端点正在作为运行环境 LLM 使用，请先切换到其他服务")

        def mutator(config):
            settings = config.setdefault("settings", {})
            rows = settings.get("llm_endpoints") or []
            settings["llm_endpoints"] = [
                item for item in rows
                if not (isinstance(item, dict) and str(item.get("id")) == endpoint_id)]

        self.store.mutate(mutator)
        data = self.store.read()
        rows = [_endpoint_public(item, data.get("base") or {})
                for item in _llm_endpoint_rows(data.get("settings") or {})]
        return {"ok": True, "id": endpoint_id, "endpoints": rows}

    def _enhancer_public(self):
        data = self.store.read()
        settings = data.get("settings") or {}
        lm = dict(settings.get("prompt_enhancer_lmstudio") or {})
        cloud = dict(settings.get("prompt_enhancer_cloud") or {})
        engine = str(settings.get("prompt_enhancer_engine") or "runninghub")
        endpoint_id = str(lm.get("endpoint_id") or "")
        if not endpoint_id:
            if engine == "comfyui":
                endpoint_id = "comfyui"
            elif "llm.runninghub.cn" in str(lm.get("base_url") or ""):
                endpoint_id = "runninghub"
            else:
                endpoint_id = "lmstudio"
        return {
            "engine": engine,
            "endpoint_id": endpoint_id,
            "cloud_model": cloud.get("model") or DEFAULT_ENHANCER_MODEL,
            "lmstudio": {
                "base_url": lm.get("base_url") or "http://127.0.0.1:1234/v1",
                "model": lm.get("model") or "",
                "temperature": lm.get("temperature"),
                "max_tokens": lm.get("max_tokens"),
                "timeout": lm.get("timeout"),
                "unload_after": bool(lm.get("unload_after", True)),
                "load_before": bool(lm.get("load_before", True)),
                "api_key_set": bool(lm.get("api_key")),
                "api_key_masked": secrets.mask_secret(lm.get("api_key") or ""),
            },
            "engines": ENHANCER_ENGINES,
            "models": ENHANCER_MODELS,
        }

    def llm_info(self):
        base = self.store.read().get("base") or {}
        return {"ok": True, "base_llm": _public_base(base).get("llm") or {},
                "enhancer": self._enhancer_public()}

    def llm_models(self, body):
        """查询 OpenAI 兼容 /v1/models，用于执行底座与提示词优化的模型下拉。"""
        body = body or {}
        data = self.store.read()
        endpoint_id = str(body.get("endpoint_id") or "").strip()
        if endpoint_id:
            row = _find_llm_endpoint(data, endpoint_id)
            if not row:
                raise ApiError(404, "LLM 端点不存在：%s" % endpoint_id)
            if (row.get("kind") or "openai") == "comfyui":
                return {"ok": False, "models": [], "error": "ComfyUI 本地引擎没有模型列表"}
            base_url = str(row.get("base_url") or "").strip().rstrip("/")
            api_key = _endpoint_api_key(row, data.get("base") or {})
        else:
            base_url = str(body.get("base_url") or "").strip().rstrip("/")
            api_key = str(body.get("api_key") or "").strip()
            if not api_key and body.get("use_base_llm"):
                api_key = str(((data.get("base") or {}).get("llm") or {}).get("api_key") or "")
        if not base_url:
            raise ApiError(400, "缺少 base_url")
        url = base_url + "/models"
        request = urllib.request.Request(url)
        if api_key:
            request.add_header("Authorization", "Bearer " + api_key)
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                payload = json.loads(response.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as exc:
            return {"ok": False, "models": [],
                    "error": "LLM 返回 HTTP %s，请检查地址、模型与 Key" % exc.code}
        except (urllib.error.URLError, ValueError, OSError):
            return {"ok": False, "models": [],
                    "error": "无法连接 LLM（%s），请检查地址与网络" % base_url}
        rows = payload.get("data") if isinstance(payload, dict) else None
        models = []
        for item in rows or []:
            if isinstance(item, dict) and item.get("id"):
                models.append(str(item["id"]))
            elif isinstance(item, str):
                models.append(item)
        return {"ok": True, "models": sorted(set(models))}

    def save_enhancer(self, body):
        body = body or {}
        data = self.store.read()
        endpoint_id = str(body.get("endpoint_id") or "").strip()
        row = _find_llm_endpoint(data, endpoint_id) if endpoint_id else None
        if endpoint_id and not row:
            raise ApiError(404, "LLM 端点不存在：%s" % endpoint_id)
        lm = body.get("lmstudio") or {}
        if endpoint_id:
            engine = "comfyui" if (row.get("kind") or "openai") == "comfyui" else "lmstudio"
        else:
            engine = str(body.get("engine") or "lmstudio").strip().lower()
            if engine not in ("runninghub", "lmstudio", "comfyui"):
                raise ApiError(400, "未知提示词优化引擎：%s" % engine)
        cloud_model = str(body.get("cloud_model") or "").strip()
        if cloud_model and cloud_model not in [m["id"] for m in ENHANCER_MODELS]:
            raise ApiError(400, "不支持的云端提示词优化模型：%s" % cloud_model)

        def mutator(config):
            settings = config.setdefault("settings", {})
            settings["prompt_enhancer_engine"] = engine
            local = settings.setdefault("prompt_enhancer_local", {})
            local["llm"] = engine
            if cloud_model:
                cloud = settings.setdefault("prompt_enhancer_cloud", {})
                cloud["model"] = cloud_model
            target = settings.setdefault("prompt_enhancer_lmstudio", {})
            if endpoint_id:
                target["endpoint_id"] = endpoint_id
            if row and (row.get("kind") or "openai") == "openai":
                target["base_url"] = str(row.get("base_url") or "").strip()
                target["api_key"] = _endpoint_api_key(row, config.get("base") or {}) or "lm-studio"
            else:
                for key in ("base_url", "model"):
                    if key in lm:
                        target[key] = str(lm.get(key) or "").strip()
            if "model" in lm:
                target["model"] = str(lm.get("model") or "").strip()
            for key in ("temperature", "max_tokens", "timeout"):
                if key not in lm:
                    continue
                value = lm.get(key)
                if value is None or str(value).strip() == "":
                    target[key] = None
                    continue
                try:
                    target[key] = float(value) if key == "temperature" else int(value)
                except (TypeError, ValueError):
                    pass
            for key in ("unload_after", "load_before"):
                if key in lm:
                    target[key] = bool(lm[key])
            api_key = lm.get("api_key")
            if not endpoint_id:
                if api_key == "__CLEAR__":
                    target["api_key"] = ""
                elif api_key:
                    target["api_key"] = str(api_key).strip()
                target.setdefault("api_key", "lm-studio")
            return {"engine": engine}

        self.store.mutate(mutator)
        return {"ok": True, "enhancer": self._enhancer_public()}

    # ---------------- 流水线编排 ----------------

    def pipelines(self):
        result = pipeline_store.payload()
        standards = self._load_interface_json(
            "interface_standards.json", {"version": 0, "media": {}})
        result["standard_slots"] = {
            media: self._standard_slots_for(standards, media)
            for media in ("video", "image")
        }
        result["transform_plugins"] = list(schema.TRANSFORM_PLUGINS)
        result["runtime"] = self._pipeline_runtime()
        return result

    def _pipeline_runtime(self):
        """读取 settings.pipeline_gray，归一为界面使用的运行时配置。"""
        raw = (self.store.read().get("settings") or {}).get("pipeline_gray") or {}
        if not isinstance(raw, dict):
            raw = {}
        mode = str(raw.get("mode") or "shadow")
        if not raw.get("enabled"):
            mode = "off"
        if mode not in ("off", "shadow", "active"):
            mode = "off"
        backends = [b for b in (raw.get("backends") or ["cloud"])
                    if str(b) in ("cloud", "local")]
        return {
            "mode": mode,
            "backends": backends or ["cloud"],
            "ports": [str(port) for port in (raw.get("ports") or [])],
            "max_logs": int(raw.get("max_logs") or 20),
        }

    def save_pipeline_runtime(self, body):
        """保存运行时接入模式：关闭 / 影子对照 / 正式执行 + 后端与端口白名单。"""
        body = body or {}
        mode = str(body.get("mode") or "off")
        if mode not in ("off", "shadow", "active"):
            raise ApiError(400, "未知运行模式：%s" % mode)
        backends = [str(item) for item in (body.get("backends") or [])
                    if str(item) in ("cloud", "local")]
        if not backends:
            backends = ["cloud"]
        ports = []
        for item in body.get("ports") or []:
            text = str(item).strip()
            if not text:
                continue
            if not text.isdigit():
                raise ApiError(400, "端口号必须是数字：%s" % text)
            if text not in ports:
                ports.append(text)

        def mutator(config):
            settings = config.setdefault("settings", {})
            previous = settings.get("pipeline_gray") or {}
            settings["pipeline_gray"] = {
                "enabled": mode != "off",
                "mode": mode,
                "backends": backends,
                "ports": ports,
                "max_logs": int(previous.get("max_logs") or 20),
            }
            return {"mode": mode}

        self.store.mutate(mutator)
        return {"ok": True, "runtime": self._pipeline_runtime()}

    def save_pipeline(self, body):
        result = pipeline_store.save_pipeline(body or {})
        if not result.get("ok"):
            raise ApiError(400, "；".join(result.get("errors") or ["保存失败"]))
        return result

    def delete_pipeline(self, body):
        result = pipeline_store.delete_pipeline((body or {}).get("id"))
        if not result.get("ok"):
            raise ApiError(400, "；".join(result.get("errors") or ["删除失败"]))
        return result

    def bind_pipeline(self, body):
        body = body or {}
        result = pipeline_store.bind_port(body.get("port"), body.get("pipeline"))
        if not result.get("ok"):
            raise ApiError(400, "；".join(result.get("errors") or ["绑定失败"]))
        return result

    def dry_run_pipeline(self, body):
        """流水线试跑：只执行纯计算步骤，联网步骤标记为跳过。"""
        body = body or {}
        raw_steps = body.get("steps")
        if not isinstance(raw_steps, list):
            raise ApiError(400, "缺少 steps")
        sample = body.get("sample") or {}
        port_id = str(sample.get("port") or "")
        backend = str(sample.get("backend") or "cloud")
        data = self.store.read()
        port = next((item for item in data.get("ports") or []
                     if str(item.get("id")) == port_id), None)
        wf_id = str(sample.get("workflow_id") or "")
        if not wf_id and port:
            wf_id = str(((port.get("default_workflow") or {}).get(backend)) or "")
        wf = workflow_repo.find(data, wf_id) if wf_id else None
        if wf is None and (data.get("workflows") or []):
            wf = data["workflows"][0]
        mapping = (wf or {}).get("mapping") or {}
        policy = (data.get("settings") or {}).get("output_policy") or {}

        template = None
        wf_file = (wf or {}).get("workflow_file")
        if wf_file:
            path = wf_file if os.path.isabs(wf_file) else os.path.join(paths.BASE_DIR, wf_file)
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    template = json.load(fh)
            except (OSError, ValueError):
                template = None

        ctx = pipeline.new_context(port_id=port_id or "dry-run",
                                   backend=backend, workflow=wf or {})
        sample_body = sample.get("body")
        if not isinstance(sample_body, dict):
            # 没有显式请求体时，用样例参数拼一个等价请求体，
            # 避免 ingest.request 用默认画幅/时长覆盖样例值。
            sample_body = {}
            if sample.get("prompt"):
                sample_body["content"] = [{"type": "text",
                                           "text": str(sample["prompt"])}]
            for key in ("ratio", "duration", "resolution", "megapixels"):
                if sample.get(key) not in (None, ""):
                    sample_body[key] = sample[key]
        ctx["request"]["body"] = sample_body
        if sample.get("prompt"):
            text = str(sample["prompt"])
            ctx["input"]["prompt_raw"] = text
            ctx["prompt"]["final"] = text
        for key in ("ratio", "duration", "resolution", "megapixels"):
            if sample.get(key) not in (None, ""):
                ctx["request"][key] = sample[key]
        ctx["media"] = {"images": [], "videos": [], "audios": []}

        trace = []
        started = time.time()
        for index, step in enumerate(raw_steps[:40]):
            if not isinstance(step, dict):
                continue
            type_name = str(step.get("type") or "")
            entry = pipeline.get(type_name)
            item = {"index": index, "id": str(step.get("id") or type_name),
                    "type": type_name}
            if entry is None:
                item.update({"status": "error", "error": "步骤类型未注册"})
                trace.append(item)
                continue
            enabled = step.get("enabled", True)
            if enabled is False or str(enabled).lower() == "false":
                item.update({"status": "skipped", "reason": "已停用"})
                trace.append(item)
                continue
            if entry.get("network"):
                item.update({"status": "skipped", "reason": "需要联网，试跑跳过"})
                trace.append(item)
                continue
            if not pipeline.matches(ctx, step.get("when")):
                item.update({"status": "skipped", "reason": "when 条件不满足"})
                trace.append(item)
                continue
            params = dict(step.get("params") or {})
            params.setdefault("policy", policy)
            params.setdefault("dry_run", True)
            if type_name in ("emit.cloud_nodes", "emit.comfy_workflow"):
                params.setdefault("wf", wf or {})
                params.setdefault("mapping", mapping)
            if type_name == "emit.comfy_workflow" and template is not None:
                params.setdefault("template", template)
            begin = time.time()
            try:
                entry["handler"](ctx, params)
                item.update({"status": "ok",
                             "ms": round((time.time() - begin) * 1000, 2)})
            except Exception as exc:  # 试跑要把异常原样报给界面
                item.update({"status": "error",
                             "error": "%s: %s" % (type(exc).__name__, exc),
                             "ms": round((time.time() - begin) * 1000, 2)})
            trace.append(item)

        def preview(value, depth=0):
            if depth > 2:
                return "…"
            if isinstance(value, dict):
                return {str(key): preview(val, depth + 1)
                        for key, val in list(value.items())[:20]}
            if isinstance(value, list):
                return [preview(val, depth + 1) for val in value[:6]]
            if isinstance(value, str) and len(value) > 240:
                return value[:240] + "…"
            return value

        node_list = ((ctx.get("backend_payload") or {}).get("node_info_list") or [])
        workflow_payload = ((ctx.get("backend_payload") or {}).get("workflow") or {})
        prompt_final = str((ctx.get("prompt") or {}).get("final") or "")
        return {
            "ok": True,
            "trace": trace,
            "elapsed_ms": round((time.time() - started) * 1000, 2),
            "workflow": {"id": (wf or {}).get("id") or "", "backend": backend},
            "stats": {"node_count": len(node_list),
                      "workflow_nodes": len(workflow_payload),
                      "prompt_chars": len(prompt_final)},
            "context": {key: preview(ctx.get(key)) for key in
                        ("request", "input", "prompt", "routing", "media",
                         "artifact", "meta")},
        }

    # ---------------- 设置（超分 / 插帧参数） ----------------

    def settings_get(self):
        data = self.store.read()
        settings = data.get("settings") or {}
        policy = settings.get("output_policy") or {}
        cloud = settings.get("cloud_upscale") or {}
        return {
            "ok": True,
            "models": upscale_schema.model_list(),
            "current": settings.get("local_upscale") or policy.get("upscale") or "rtx",
            "params": settings.get("local_upscale_params") or policy.get("upscale_params") or {},
            "cloud": {
                "instance_type": cloud.get("instance_type") or "default",
                "endpoint_type": cloud.get("endpoint_type") or "workflow",
                "workflow_ids": cloud.get("workflow_ids") or dict(upscale_schema.CLOUD_DEFAULTS),
            },
            "interp": {
                "templates": [t for t in (data.get("templates") or {}).get("interp") or []],
                "enabled": bool((settings.get("output_policy") or {}).get("interp_enabled")),
            },
        }

    def save_upscale(self, body):
        body = body or {}
        model_id = str(body.get("model") or "").strip()
        if model_id not in upscale_schema.MODEL_MAP:
            raise ApiError(400, "未知超分模型：%s" % model_id)
        params = upscale_schema.sanitize(model_id, body.get("params") or {})
        cloud_ids = body.get("cloud_workflow_ids")
        instance_type = str(body.get("instance_type") or "default")
        select_current = body.get("select_current", True)

        def mutator(config):
            settings = config.setdefault("settings", {})
            policy = settings.setdefault("output_policy", {})
            if select_current:
                policy["upscale"] = model_id
            all_params = policy.get("upscale_params") or {}
            all_params[model_id] = params
            policy["upscale_params"] = all_params
            if select_current:
                settings["local_upscale"] = model_id
            local_params = settings.get("local_upscale_params") or {}
            local_params[model_id] = params
            settings["local_upscale_params"] = local_params
            if isinstance(cloud_ids, dict):
                cloud = settings.setdefault("cloud_upscale", {})
                merged = dict(cloud.get("workflow_ids") or {})
                for key, value in cloud_ids.items():
                    if str(key) in upscale_schema.CLOUD_DEFAULTS:
                        merged[str(key)] = str(value or "").strip()
                cloud["workflow_ids"] = merged
                cloud["instance_type"] = instance_type or cloud.get("instance_type") or "default"
            return {"model": model_id, "params": params}

        result = self.store.mutate(mutator)
        return {"ok": True, **result, "settings": self.settings_get()}

    # ---------------- 算力共享（P2P，无中心） ----------------

    def _p2p_peer(self, node_id):
        node = p2p_share.current()
        peers = node.live_peers() if node else []
        peer = next((p for p in peers if p.get("node_id") == node_id), None)
        if not peer:
            raise ApiError(404, "节点不在线：%s" % node_id)
        return peer

    def p2p_status(self):
        return p2p_share.status()

    def p2p_save(self, body):
        body = body or {}
        patch = {key: body[key] for key in (
            "enabled", "display_name", "listen_port", "discovery_port",
            "announce_interval", "peer_timeout", "max_queue",
            "share_compute", "share_project", "default_seconds",
            "default_ratio", "default_resolution",
            "registry_url", "registry_key", "public_port",
            "mqtt_enabled", "mqtt_broker", "mqtt_port", "mqtt_room",
            "transfer_mode", "relay_url", "tunnel_enabled", "tunnel_binary") if key in body}
        cfg = p2p_share.save_config(patch)
        try:
            p2p_share.restart(cfg)
        except RuntimeError as exc:
            raise ApiError(400, str(exc))
        return p2p_share.status()

    def p2p_quick_start(self):
        """一键启用：共享 + MQTT + 公网隧道，全部用推荐默认值。"""
        cfg = p2p_share.save_config({
            "enabled": True,
            "share_compute": True,
            "share_project": True,
            "mqtt_enabled": True,
            "tunnel_enabled": True,
            "transfer_mode": "direct",
        })
        try:
            p2p_share.restart(cfg)
        except RuntimeError as exc:
            raise ApiError(400, str(exc))
        return p2p_share.status()

    def p2p_quick_stop(self):
        cfg = p2p_share.save_config({
            "enabled": False,
            "mqtt_enabled": False,
            "tunnel_enabled": False,
        })
        try:
            p2p_share.restart(cfg)
        except RuntimeError as exc:
            raise ApiError(400, str(exc))
        return p2p_share.status()

    def p2p_refresh(self):
        node = p2p_share.current()
        if node:
            node.broadcast()
            try:
                node.registry_sync()
            except Exception:
                pass
            try:
                node.mqtt_publish_now()
            except Exception:
                pass
        return {"ok": True, "peers": node.live_peers() if node else []}

    def _p2p_assets(self, body):
        assets = []
        total = 0
        for item in (body.get("assets") or [])[:9]:
            if not isinstance(item, dict):
                continue
            raw = str(item.get("data") or "")
            if raw.startswith("data:") and "," in raw:
                raw = raw.split(",", 1)[1]
            try:
                data = base64.b64decode(raw, validate=True)
            except Exception as exc:  # noqa: BLE001 前端传来的编码不可信
                raise ApiError(400, "素材编码无效：%s" % exc)
            total += len(data)
            if total > 20 * 1024 * 1024:
                raise ApiError(413, "素材总大小超过 20MB")
            assets.append({"name": str(item.get("name") or "asset.png")[:80], "data": data})
        return assets

    def p2p_submit(self, body):
        body = body or {}
        target = str(body.get("target") or "local")
        assets = self._p2p_assets(body)
        payload = {key: body.get(key) for key in
                   ("prompt", "ratio", "duration", "resolution", "seed")}
        payload["from"] = "console"
        node = p2p_share.current()
        if target == "local":
            if not node:
                raise ApiError(400, "本机尚未加入算力共享网络")
            if assets:
                payload["assets"] = assets
            try:
                job = node.submit(payload)
            except ValueError as exc:
                raise ApiError(400, str(exc))
            return {"ok": True, "target": "local", "mode": "local",
                    "job": {"id": job["id"], "status": job["status"]}}
        peer = self._p2p_peer(target)
        if not peer.get("share_compute"):
            raise ApiError(400, "该节点未开启算力共享")
        mode = str((node.config if node else {}).get("transfer_mode") or "auto")
        has_direct = bool(peer.get("url") or peer.get("ip"))
        use_relay = mode == "relay" or not has_direct
        if use_relay and mode == "direct":
            raise ApiError(400, "直连模式需要对方公网可达，请改用自动或中转")
        if use_relay:
            if not node:
                raise ApiError(400, "本机尚未加入算力共享网络")
            try:
                job = node.submit_relay(target, payload, assets)
            except ValueError as exc:
                raise ApiError(400, str(exc))
            return {"ok": True, "target": target, "mode": "relay",
                    "job": {"id": job["id"], "status": job["status"]}}
        if assets:
            payload["assets"] = [{"name": item["name"],
                                  "data": base64.b64encode(item["data"]).decode("ascii")}
                                 for item in assets]
        try:
            result = p2p_share.submit_to_peer(peer, payload)
        except RuntimeError as exc:
            raise ApiError(502, str(exc))
        return {"ok": True, "target": target, "mode": "direct", "job": result.get("job"),
                "node": result.get("node")}

    def p2p_job(self, query):
        job_id = (query.get("id") or [""])[0]
        target = (query.get("node") or [""])[0]
        if target and target != "local":
            try:
                peer = self._p2p_peer(target)
            except ApiError as exc:
                return {"ok": True, "online": False, "error": exc.message}
            try:
                data = p2p_share.fetch_peer(peer, "/p2p/jobs/%s" % quote(job_id))
            except RuntimeError as exc:
                return {"ok": True, "online": False, "error": str(exc)}
            return {"ok": True, "online": True, **data}
        node = p2p_share.current()
        if not node:
            return {"ok": True, "online": False}
        jobs = node.snapshot()["jobs"]
        if job_id:
            job = next((item for item in jobs if item["id"] == job_id), None)
            return {"ok": True, "online": True, "job": job}
        return {"ok": True, "online": True, "jobs": jobs}

    def p2p_project(self, query):
        target = (query.get("node") or [""])[0]
        if target and target != "local":
            peer = self._p2p_peer(target)
            try:
                data = p2p_share.fetch_peer(peer, "/p2p/project")
            except RuntimeError as exc:
                raise ApiError(502, str(exc))
            return {"ok": True, "local": False, **data}
        return {"ok": True, "local": True, "node": {"node_id": "", "name": "本机"},
                "workflow": p2p_share.workflow_info(),
                "files": ([p2p_share.workflow_info()]
                          if p2p_share.workflow_info().get("available") else [])}

    def p2p_file(self, query):
        target = (query.get("node") or [""])[0]
        rel = (query.get("path") or [""])[0]
        if target and target != "local":
            peer = self._p2p_peer(target)
            try:
                return "application/json; charset=utf-8", p2p_share.fetch_peer_bytes(
                    peer, "/p2p/file?path=" + quote(rel))
            except RuntimeError as exc:
                raise ApiError(502, str(exc))
        allowed = p2p_share._shared_files()
        if rel not in allowed:
            raise ApiError(403, "该文件不在共享白名单")
        absolute = paths.resolve(rel)
        if not os.path.isfile(absolute):
            raise ApiError(404, "文件不存在：%s" % rel)
        with open(absolute, "rb") as f:
            return "application/json; charset=utf-8", f.read()

    def p2p_view(self, query):
        filename = (query.get("filename") or [""])[0]
        if not filename:
            raise ApiError(400, "缺少 filename")
        subfolder = (query.get("subfolder") or [""])[0]
        folder_type = (query.get("type") or ["output"])[0]
        data = self.store.read()
        base = data.get("base") or {}
        url = str((base.get("comfyui") or {}).get("url") or "").strip() \
            or "http://127.0.0.1:8188"
        try:
            body = comfy_client.ComfyClient(url, timeout=60).view(
                filename, subfolder, folder_type)
        except Exception as exc:  # noqa: BLE001 ComfyUI 取文件失败直接回传
            raise ApiError(502, str(exc))
        if isinstance(body, str):
            body = body.encode("utf-8")
        mime = "application/octet-stream"
        lower = filename.lower()
        for suffix, kind in ((".mp4", "video/mp4"), (".webm", "video/webm"),
                             (".png", "image/png"), (".jpg", "image/jpeg"),
                             (".jpeg", "image/jpeg"), (".webp", "image/webp"),
                             (".gif", "image/gif")):
            if lower.endswith(suffix):
                mime = kind
                break
        width = thumbs.normalize_width((query.get("w") or [""])[0])
        if width and mime.startswith("image/"):
            thumb = thumbs.from_bytes(
                body, "%s|%s|%s" % (filename, subfolder, folder_type), width)
            if thumb:
                return "image/jpeg", thumb
        return mime, body

    def p2p_asset(self, query):
        job_id = (query.get("job") or [""])[0]
        name = (query.get("name") or [""])[0]
        absolute = p2p_share.asset_path(job_id, name)
        if not absolute:
            raise ApiError(404, "素材不存在")
        mime = "application/octet-stream"
        lower = name.lower()
        for suffix, kind in ((".mp4", "video/mp4"), (".webm", "video/webm"),
                             (".png", "image/png"), (".jpg", "image/jpeg"),
                             (".jpeg", "image/jpeg"), (".webp", "image/webp"),
                             (".gif", "image/gif")):
            if lower.endswith(suffix):
                mime = kind
                break
        width = thumbs.normalize_width((query.get("w") or [""])[0])
        if width and mime.startswith("image/"):
            thumb = thumbs.from_file(absolute, width)
            if thumb:
                return "image/jpeg", thumb
        with open(absolute, "rb") as f:
            body = f.read()
        return mime, body

    # ---------------- 任务队列（所有入口的输入 / 输出） ----------------

    def _task_port_map(self):
        """workflow id / 名称 → 端口号，用于给 Tela 成片拼本地播放地址。"""
        data = self.store.read()
        port_map = {}
        for port in data.get("ports") or []:
            port_id = str(port.get("id") or "")
            if not port_id:
                continue
            wf_id = str(port.get("workflow_id") or "")
            if wf_id:
                port_map[wf_id] = port_id
            for wf in data.get("workflows") or []:
                if str(wf.get("id")) == wf_id and wf.get("name"):
                    port_map[str(wf["name"])] = port_id
        return port_map

    def tasks_list(self, query):
        data = self.store.read()
        base = data.get("base") or {}
        comfy_url = str((base.get("comfyui") or {}).get("url") or "").strip() \
            or "http://127.0.0.1:8188"
        limit = (query.get("limit") or ["100"])[0]
        return task_feed.collect(comfy_url, self._task_port_map(), limit)

    def tasks_asset(self, query):
        source = str((query.get("source") or [""])[0])
        task_id = str((query.get("task") or [""])[0])
        name = os.path.basename(str((query.get("name") or [""])[0]))
        if source != "tela" or not re.fullmatch(r"tela[0-9a-fA-F]+", task_id) or not name:
            raise ApiError(400, "素材参数无效")
        folder = os.path.join(paths.LONG_VIDEO_DIR, task_id, "refs")
        absolute = os.path.join(folder, name)
        if os.path.dirname(os.path.abspath(absolute)) != os.path.abspath(folder) \
                or not os.path.isfile(absolute):
            raise ApiError(404, "素材不存在")
        mime = "application/octet-stream"
        lower = name.lower()
        for suffix, kind in ((".png", "image/png"), (".jpg", "image/jpeg"),
                             (".jpeg", "image/jpeg"), (".webp", "image/webp"),
                             (".gif", "image/gif")):
            if lower.endswith(suffix):
                mime = kind
                break
        width = thumbs.normalize_width((query.get("w") or [""])[0])
        if width and mime.startswith("image/"):
            thumb = thumbs.from_file(absolute, width)
            if thumb:
                return "image/jpeg", thumb
        with open(absolute, "rb") as f:
            body = f.read()
        return mime, body

    # ---------------- 进程管理（诊断页） ----------------

    def process_port(self, port_id, action):
        data = self.store.read()
        port = next((p for p in data.get("ports") or []
                     if str(p.get("id")) == str(port_id)), None)
        if not port:
            raise ApiError(404, "端口不存在：%s" % port_id)
        if str(port_id) in schema.RESERVED_PORTS:
            raise ApiError(400, "控制台端口不允许在此重启")
        if action == "stop":
            return port_process.stop_port(port_id)
        if action == "start":
            return port_process.start_port(port_id)
        if action == "restart":
            return port_process.restart_port(port_id)
        raise ApiError(400, "未知操作：%s" % action)

    def process_comfyui(self, action):
        data = self.store.read()
        comfy = (data.get("base") or {}).get("comfyui") or {}
        if action == "stop":
            return port_process.stop_comfyui(comfy)
        if action == "start":
            return port_process.start_comfyui(comfy)
        if action == "restart":
            return port_process.restart_comfyui(comfy)
        raise ApiError(400, "未知操作：%s" % action)

    def process_stop_all(self):
        data = self.store.read()
        port_ids = [str(p.get("id")) for p in (data.get("ports") or [])
                    if str(p.get("id")) not in schema.RESERVED_PORTS]
        results = []
        stopped = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            futures = {pid: pool.submit(port_process.stop_port, pid) for pid in port_ids}
            for pid, future in futures.items():
                try:
                    result = future.result()
                    stopped += 1 if result.get("stopped") else 0
                    results.append({"id": pid, **result})
                except Exception as exc:
                    results.append({"id": pid, "ok": False, "message": str(exc)})
        comfy = (data.get("base") or {}).get("comfyui") or {}
        try:
            result = port_process.stop_comfyui(comfy)
            stopped += 1 if result.get("stopped") else 0
            results.append({"id": "comfyui", **result})
        except Exception as exc:
            results.append({"id": "comfyui", "ok": False, "message": str(exc)})

        # 最后关闭 8010 控制台自身：延迟执行，先让本次响应返回前端
        console_shutdown = False
        if callable(self.request_shutdown):
            try:
                self.request_shutdown()
                console_shutdown = True
                results.append({"id": "console", "ok": True, "stopped": True,
                                "message": "8010 控制台正在关闭"})
            except Exception as exc:
                results.append({"id": "console", "ok": False, "message": str(exc)})

        message = "已停止 %d 个业务服务" % stopped
        if console_shutdown:
            message += "，8010 控制台正在关闭"
        return {"ok": True, "stopped": stopped, "console_shutdown": console_shutdown,
                "results": results, "message": message}

    def process_restart_all(self):
        data = self.store.read()
        port_ids = [str(p.get("id")) for p in (data.get("ports") or [])
                    if str(p.get("id")) not in schema.RESERVED_PORTS]
        results = []
        restarted = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            futures = {pid: pool.submit(port_process.restart_port, pid) for pid in port_ids}
            for pid, future in futures.items():
                try:
                    result = future.result()
                    restarted += 1 if result.get("ok") else 0
                    results.append({"id": pid, **result})
                except Exception as exc:
                    results.append({"id": pid, "ok": False, "message": str(exc)})
        comfy = (data.get("base") or {}).get("comfyui") or {}
        try:
            result = port_process.restart_comfyui(comfy)
            restarted += 1 if result.get("ok") else 0
            results.append({"id": "comfyui", **result})
        except Exception as exc:
            results.append({"id": "comfyui", "ok": False, "message": str(exc)})
        return {"ok": True, "restarted": restarted, "results": results,
                "message": "已重启 %d 个端口/ComfyUI 进程" % restarted}

    # ---------------- 诊断 ----------------

    def port_status(self):
        data = self.store.read()
        port_rows = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = {str(p.get("id")): pool.submit(_probe_port, p.get("id"), 1.2)
                       for p in data.get("ports") or [] if p.get("enabled", True)}
            for pid, future in futures.items():
                try:
                    value = future.result()
                except Exception as exc:
                    value = {"online": False, "error": str(exc), "status": None}
                port_rows.append({"id": pid, **value})
        listeners = port_process.listeners_snapshot()
        for row in port_rows:
            try:
                pid = listeners.get(int(row["id"]))
            except (TypeError, ValueError):
                pid = None
            row["pid"] = pid
            row["occupied"] = bool(pid)
        return {"generated_at": schema.now_iso(),
                "ports": sorted(port_rows, key=lambda r: r["id"])}

    @staticmethod
    def _is_tela_port(port):
        """判断端口是否是 Tela 本机引擎端口。"""
        model = str(((port or {}).get("cli_model") or {}).get("model") or "")
        return model.startswith("tela_")

    @staticmethod
    def _tela_proxy_log_text(port_id, limit):
        """Tela 历史日志：读 port-<id>.tela.log，并补全局代理日志尾部。"""
        limit = max(1, int(limit))
        chunks = []
        hist_path = os.path.join(port_process.LOG_DIR, "port-%s.tela.log" % port_id)
        if os.path.exists(hist_path):
            try:
                chunks.append(port_process.read_log_tail(
                    hist_path, max(limit * 2, 400)))
            except Exception:
                pass
        try:
            tail = port_process.read_log_tail(
                port_process.PROXY_LOG, min(max(limit * 10, 4000), 12000))
            port_tag = "[Port] %s" % port_id
            chunks.append("\n".join(
                line for line in tail.splitlines()
                if "[Tela]" in line or port_tag in line))
        except Exception:
            pass
        return "\n".join(chunk for chunk in chunks if chunk)

    @staticmethod
    def _merge_tela_log(port_text, proxy_text, limit):
        """端口日志与全局 Tela 事件合并去重，保证手动/控制台启动都能看到完整日志。"""
        seen = set()
        rows = []
        for chunk in (port_text or "", proxy_text or ""):
            for line in chunk.splitlines():
                key = re.sub(r"^\[\d{2}:\d{2}:\d{2}\]\s*", "", line).strip()
                if not key or key in seen:
                    continue
                seen.add(key)
                rows.append(line)
        return "\n".join(rows[-int(limit):])

    def console_index(self):
        data = self.store.read()
        base = data.get("base") or {}
        rows = [{
            "key": "comfy", "name": "ComfyUI", "kind": "comfy",
            "port": port_process._comfy_port(base),
            "path": port_process.COMFY_LOG,
        }]
        for port in data.get("ports") or []:
            pid = str(port.get("id"))
            rows.append({
                "key": pid,
                "name": (port.get("label") or "").strip() or ("端口 " + pid),
                "kind": "port", "port": pid,
                "path": os.path.join(port_process.LOG_DIR, "port-%s.log" % pid),
                "tela": self._is_tela_port(port),
            })
        rows.append({
            "key": "proxy", "name": "代理调试日志（全部端口混合）", "kind": "proxy",
            "port": None, "path": port_process.PROXY_LOG,
        })
        for row in rows:
            row.update(port_process.log_meta(row["path"]))
            if row.pop("tela", False) and not row["exists"]:
                text = self._tela_proxy_log_text(row["port"], 400)
                if text:
                    row["exists"] = True
                    row["size"] = len(text.encode("utf-8"))
                    row["updated_at"] = port_process.log_meta(
                        port_process.PROXY_LOG)["updated_at"]
                    row["fallback"] = True
        return {"targets": rows}

    def console_log(self, target, lines=300):
        data = self.store.read()
        base = data.get("base") or {}
        target = str(target or "comfy")
        if target == "comfy":
            path = port_process.COMFY_LOG
            name = "ComfyUI"
        elif target == "proxy":
            path = port_process.PROXY_LOG
            name = "代理调试日志（全部端口混合）"
        else:
            ports = {str(port.get("id")): port for port in data.get("ports") or []}
            port = ports.get(target)
            if not port:
                raise ValueError("未知控制台：%s" % target)
            path = os.path.join(port_process.LOG_DIR, "port-%s.log" % target)
            name = (port.get("label") or "").strip() or ("端口 " + target)
        meta = port_process.log_meta(path)
        if target not in ("comfy", "proxy") and self._is_tela_port(ports.get(target) or {}):
            port_text = (port_process.read_log_tail(path, max(200, int(lines)))
                         if meta["exists"] else "")
            tela_text = self._tela_proxy_log_text(target, lines)
            text = self._merge_tela_log(tela_text, port_text, lines)
            if text:
                proxy_meta = port_process.log_meta(port_process.PROXY_LOG)
                return {
                    "ok": True, "target": target, "name": name, "path": path,
                    "exists": True, "size": len(text.encode("utf-8")),
                    "updated_at": meta["updated_at"] or proxy_meta["updated_at"],
                    "text": text, "merged": True,
                }
        return {
            "ok": True, "target": target, "name": name, "path": path,
            "exists": meta["exists"], "size": meta["size"],
            "updated_at": meta["updated_at"],
            "text": port_process.read_log_tail(path, lines),
        }

    def diagnostics(self):
        data = self.store.read()
        base = data.get("base") or {}
        comfy = comfy_client.probe((base.get("comfyui") or {}).get("url", ""), 3.0)
        comfy_start = port_process.comfy_start_state(base.get("comfyui") or {})
        comfy["starting"] = bool(comfy_start.get("starting")) and not comfy.get("ok")
        comfy["starting_elapsed_s"] = (
            comfy_start.get("elapsed_s") if comfy["starting"] else 0)
        if comfy["starting"] and comfy_start.get("pid"):
            comfy["starting_pid"] = comfy_start.get("pid")
        llm = _quick_llm(base, data)
        rh = secrets.runninghub_key_status(base)
        port_rows = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = {str(p.get("id")): pool.submit(_probe_port, p.get("id"), 1.2)
                       for p in data.get("ports") or [] if p.get("enabled", True)}
            for pid, future in futures.items():
                try:
                    value = future.result()
                except Exception as exc:
                    value = {"online": False, "error": str(exc), "status": None}
                port_rows.append({"id": pid, **value})
        listeners = port_process.listeners_snapshot()
        for row in port_rows:
            try:
                pid = listeners.get(int(row["id"]))
            except (TypeError, ValueError):
                pid = None
            row["pid"] = pid
            row["occupied"] = bool(pid)
        comfy_port = port_process._comfy_port((base.get("comfyui") or {}))
        comfy_pid = listeners.get(comfy_port)
        comfy_dir = paths.resolve((base.get("comfyui") or {}).get("dir") or "")
        cli_status = _updream_cli_status(data.get("settings") or {})
        return {
            "generated_at": schema.now_iso(),
            "comfyui": comfy,
            "comfyui_process": {"pid": comfy_pid, "port": comfy_port,
                                "occupied": bool(comfy_pid),
                                "starting": bool(comfy.get("starting"))},
            "llm": llm,
            "runninghub": rh,
            "ports": sorted(port_rows, key=lambda r: r["id"]),
            "config": {
                "version": data.get("version", 1),
                "path": self.store.path,
                "backup_exists": os.path.exists(self.store.backup_path),
                "backup_path": self.store.backup_path,
                "issues": schema.validate_config(data),
            },
            "comfyui_dir": {
                "configured": bool(comfy_dir),
                "path": paths.relative(comfy_dir),
                "exists": bool(comfy_dir) and os.path.isdir(comfy_dir),
                "models_dir": bool(comfy_dir) and os.path.isdir(
                    os.path.join(comfy_dir, "ComfyUI", "models")),
            },
            "cli": cli_status,
        }

    def _diag_snapshot(self):
        """诊断助手的轻量快照：不做 LLM 连通性测试，避免重复等待。"""
        data = self.store.read()
        base = data.get("base") or {}
        comfy_base = base.get("comfyui") or {}
        comfy = comfy_client.probe(comfy_base.get("url", ""), 3.0)
        comfy_start = port_process.comfy_start_state(comfy_base)
        comfy["starting"] = bool(comfy_start.get("starting")) and not comfy.get("ok")
        comfy["starting_elapsed_s"] = (
            comfy_start.get("elapsed_s") if comfy["starting"] else 0)
        enabled = [p for p in data.get("ports") or [] if p.get("enabled", True)]
        port_rows = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = {str(p.get("id")): pool.submit(_probe_port, p.get("id"), 1.0)
                       for p in enabled}
            for pid, future in futures.items():
                try:
                    value = future.result()
                except Exception as exc:
                    value = {"online": False, "error": str(exc), "status": None}
                port_rows.append({"id": pid, **value})
        listeners = port_process.listeners_snapshot()
        ports = []
        for row in sorted(port_rows, key=lambda r: r["id"]):
            try:
                pid = listeners.get(int(row["id"]))
            except (TypeError, ValueError):
                pid = None
            status = row.get("status") or {}
            ports.append({
                "id": row["id"],
                "online": bool(row.get("online")),
                "pid": pid,
                "occupied": bool(pid),
                "active_workflow": status.get("active_workflow") or "",
                "backend": status.get("backend") or "",
                "error": row.get("error") or "",
            })
        comfy_port = port_process._comfy_port(comfy_base)
        comfy_pid = listeners.get(comfy_port)
        llm = _effective_llm_config(base, data)
        comfy_dir = paths.resolve(comfy_base.get("dir") or "")
        cli_status = _updream_cli_status(data.get("settings") or {})
        snapshot = {
            "generated_at": schema.now_iso(),
            "comfyui": {
                "ok": bool(comfy.get("ok")),
                "url": comfy.get("url") or comfy_base.get("url") or "",
                "version": comfy.get("version") or "",
                "queue_running": comfy.get("queue_running"),
                "queue_pending": comfy.get("queue_pending"),
                "latency_ms": comfy.get("latency_ms"),
                "error": comfy.get("error") or "",
                "starting": bool(comfy.get("starting")),
                "starting_elapsed_s": comfy.get("starting_elapsed_s") or 0,
            },
            "comfyui_process": {"pid": comfy_pid, "port": comfy_port,
                                "occupied": bool(comfy_pid),
                                "starting": bool(comfy.get("starting"))},
            "llm": {
                "engine": llm.get("engine"),
                "base_url": llm.get("base_url") or "",
                "model": llm.get("model") or "",
                "configured": bool(llm.get("base_url") and llm.get("model")),
            },
            "runninghub": secrets.runninghub_key_status(base),
            "ports": ports,
            "comfyui_dir": {
                "path": paths.relative(comfy_dir),
                "exists": bool(comfy_dir) and os.path.isdir(comfy_dir),
                "models_dir": bool(comfy_dir) and os.path.isdir(
                    os.path.join(comfy_dir, "ComfyUI", "models")),
            },
            "cli": cli_status,
            "config_issues": schema.validate_config(data),
        }
        return snapshot, data, base, llm

    def diag_chat(self, body):
        """对话式诊断：附带健康快照与最近日志（脱敏），由用户确认后再执行修复动作。"""
        body = body or {}
        messages = []
        for item in (body.get("messages") or [])[-8:]:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "").strip()
            content = str(item.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content[:4000]})
        while messages and messages[0]["role"] != "user":
            messages.pop(0)
        if not messages:
            raise ApiError(400, "请输入问题后再发送")
        snapshot, data, base, llm = self._diag_snapshot()
        if not llm.get("base_url"):
            raise ApiError(400, "未配置运行环境 LLM：请先在「运行状态」里选择端点并填写地址")
        if not llm.get("model"):
            raise ApiError(400, "未配置 LLM 模型名：请在「运行状态」里填写模型")
        include_logs = body.get("include_logs", True) is not False
        secret_values = _diag_secret_values(base, data)
        logs = {"files": [], "text": ""}
        if include_logs:
            logs = _diag_recent_logs()
            logs["text"] = _diag_redact(logs["text"], secret_values)
        system_parts = [
            DIAG_SYSTEM_PROMPT,
            "\n【健康快照】\n" + _diag_redact(
                json.dumps(snapshot, ensure_ascii=False, indent=2), secret_values),
        ]
        if logs["text"]:
            system_parts.append("\n【最近日志】\n" + logs["text"])
        else:
            system_parts.append("\n【最近日志】当前没有读取到日志文件。")
        client = llm_gateway.LLMClient(llm, timeout=120)
        try:
            reply = client.chat(
                [{"role": "system", "content": "\n".join(system_parts)}] + messages,
                temperature=0.3, max_tokens=1500, timeout=120)
        except llm_gateway.LLMError as exc:
            raise ApiError(502, str(exc))
        return {
            "ok": True,
            "reply": (reply or "").strip(),
            "logs_included": bool(logs["text"]),
            "log_files": logs["files"],
            "generated_at": schema.now_iso(),
        }

    # ---------------- Tela 本机引擎（参数链路 → 生成） ----------------

    TELA_DEFAULTS = {
        "enabled": True,
        "checkpoint": "minimax-h3-ref2va-int4.safetensors",
        "lora": "none",
        "quant": {"dit": "w4a8", "vae-video-dec": "int8", "text": "w4a8"},
        "size_mode": "auto",
        "size": "736x1024",
        "megapixels": 0.92,
        "max_megapixels": 2.2,
        "resolution_megapixels": {"480p": 0.4, "720p": 0.92, "1080p": 2.07},
        "fps": 24,
        "min_frames": 39,
        "max_frames": 361,
        "align_frames": True,
        "min_refs": 0,
        "max_refs": 0,
        "ref_size": "0.92mp",
        "steps": 6,
        "audio": "generate",
        "vram_budget": "16gb",
        "window_frames": 49,
        "window_overlap": 8,
        "window_rope": "global",
        "window_blend": "auto",
        "pix_fmt": "yuv420p",
        "seed": 0,
        "timeout": 3600,
    }

    TELA_QUANT_CHOICES = {
        "dit": ["bf16", "int8", "w4a4", "w4a8", "nvfp4", "nvfp4a8"],
        "vae-video-dec": ["int8", "int8:bf16", "int4"],
        "text": ["auto", "int8", "int4", "w4a8", "nvfp4", "nvfp4a8"],
    }

    TELA_PARAM_DOCS = [
        {"key": "refs", "title": "参考图数量",
         "desc": "请求 content 里的 image_url 数量。Ref2VA 建议至少 1 张，多张会按顺序传给 --ref；"
                 "超过「最大参考图数」自动截断，低于「最小参考图数」直接拒绝。"},
        {"key": "duration", "title": "时长",
         "desc": "单位秒，按 fps 换算帧数（duration×fps+1）；开启帧数对齐后按 H3 的 17n+5 取整，"
                 "最短 39 帧≈1.63 秒，再受最小/最大帧数限制。"},
        {"key": "resolution", "title": "分辨率",
         "desc": "请求里的 resolution（quality 兜底）→ 分辨率档位；480p/720p/1080p 映射为目标百万像素，"
                 "再按画幅换算宽高。请求没传时依次用 megapixels、默认像素数。"},
        {"key": "ratio", "title": "画幅比例",
         "desc": "16:9 / 9:16 / 1:1 / 4:3 / 3:4 / 3:2 / 2:3 / 21:9 等；"
                 "宽高按比例与目标像素数计算，并取 32 的倍数。"},
        {"key": "size_mode", "title": "尺寸模式",
         "desc": "auto：按画幅 + 分辨率自动算尺寸（推荐）；fixed：使用固定尺寸（按画幅方向自动旋转）。"},
        {"key": "megapixels", "title": "默认像素数",
         "desc": "请求没有 resolution/megapixels 时使用；0.92MP 约等于 H3 原生 720p。"},
        {"key": "steps", "title": "采样步数",
         "desc": "4 步最快，6 步平衡，8 步人脸更稳；INT4 权重默认 6 步。"},
        {"key": "lora", "title": "LoRA",
         "desc": "格式 name:strength:fold（如 pika_h3_flex_ref2va_v1_bf16.safetensors:1.0:branch）；"
                 "none 表示不启用。"},
        {"key": "quant", "title": "量化档位",
         "desc": "dit / vae-video-dec / text 分别指定；INT4 主模型建议 dit=w4a8、text=w4a8、"
                 "vae-video-dec=int8。"},
        {"key": "audio", "title": "音频",
         "desc": "generate 生成音频，none 静音，forced 强制音频；也可填自定义音频路径。"},
        {"key": "vram_budget", "title": "显存预算",
         "desc": "auto / 6gb / 8gb / 12gb / 16gb / 24gb；16GB 显卡建议 16gb。"},
        {"key": "window", "title": "长片分窗渲染",
         "desc": "窗口帧数 > 0 时把长片拆成多个窗口采样（如 124 帧 → 49+49+49，重叠 8 帧），"
                 "大幅降低注意力开销与显存峰值，是长时长任务提速的关键；0 表示关闭分窗。"
                 "窗口融合 auto 自动，rope global 保持跨窗位置连续。"},
        {"key": "pix_fmt", "title": "像素格式",
         "desc": "yuv420p 兼容性最好；yuv444p 保留更多色彩细节，但文件更大、部分播放器不支持。"},
        {"key": "ref_size", "title": "参考图缩放",
         "desc": "每张参考图送入模型前的像素数，如 0.92mp；留空表示不缩放。"},
        {"key": "ref_limits", "title": "参考图上下限",
         "desc": "最小/最大参考图数；0 表示不限制。用于防止上游一次传太多图拖慢渲染。"},
        {"key": "fps", "title": "帧率",
         "desc": "时长换算帧数与成片帧率；H3 原生 24fps。"},
        {"key": "frames", "title": "帧数与对齐",
         "desc": "最小/最大帧数；开启「17n+5 对齐」后命令帧数与成片一致（1 秒≈39 帧、5 秒≈124 帧）。"
                 "最大帧数决定单段最长时长。"},
        {"key": "seed", "title": "随机种子",
         "desc": "0 表示随机；请求 seed 优先于这里。固定种子便于复现。"},
        {"key": "timeout", "title": "任务超时",
         "desc": "单次 Tela 渲染超时秒数，超时后自动终止并标记失败。"},
    ]

    @staticmethod
    def _tela_num(value, default, low, high, cast=float):
        try:
            number = cast(value)
        except (TypeError, ValueError):
            number = cast(default)
        return max(low, min(high, number))

    @staticmethod
    def _tela_abs(path_value, base_dir):
        text = str(path_value or "").strip()
        if not text:
            return ""
        return text if os.path.isabs(text) else os.path.join(base_dir, text)

    def _tela_workflow_for_port(self, data, port):
        defaults = (port or {}).get("default_workflow") or {}
        workflow_id = str(defaults.get("cli") or "").strip()
        wf = workflow_repo.find(data, workflow_id) if workflow_id else None
        if wf is None:
            wf = next((item for item in data.get("workflows") or []
                       if isinstance(item, dict) and isinstance(item.get("tela"), dict)), None)
        return wf

    def _tela_merged(self, raw):
        cfg = copy.deepcopy(raw or {})
        for key, value in self.TELA_DEFAULTS.items():
            if key == "resolution_megapixels":
                merged = dict(value)
                if isinstance(cfg.get(key), dict):
                    merged.update({str(k): v for k, v in cfg[key].items()})
                cfg[key] = merged
            elif key not in cfg or cfg.get(key) in (None, ""):
                cfg[key] = copy.deepcopy(value)
        return cfg

    def _tela_meta(self, cfg):
        base_dir = paths.BASE_DIR
        models_dir = self._tela_abs(cfg.get("models"), base_dir)
        exe = self._tela_abs(cfg.get("exe"), base_dir)

        def scan(sub):
            folder = os.path.join(models_dir, sub)
            try:
                names = [name for name in os.listdir(folder)
                         if os.path.isfile(os.path.join(folder, name))
                         and name.lower().endswith((".safetensors", ".ckpt", ".pt"))]
            except OSError:
                names = []
            return sorted(names)

        fps = self._tela_num(cfg.get("fps"), 24, 8, 60)
        max_frames = int(self._tela_num(cfg.get("max_frames"), 361, 5, 721, int))
        min_frames = int(self._tela_num(cfg.get("min_frames"), 5, 5, max_frames, int))
        align = cfg.get("align_frames", True) is not False
        if align:
            max_frames = max(5, max_frames - ((max_frames - 5) % 17))
            min_frames = max(min_frames, 39)
        return {
            "exe": exe,
            "exe_exists": bool(exe) and os.path.isfile(exe),
            "models": models_dir,
            "models_exists": bool(models_dir) and os.path.isdir(models_dir),
            "checkpoints": scan("diffusion_models"),
            "loras": scan("loras"),
            "ratios": ["16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3", "21:9"],
            "resolutions": [
                {"value": "480p", "label": "480p（快速）"},
                {"value": "720p", "label": "720p（原生 0.92MP）"},
                {"value": "1080p", "label": "1080p（高分辨率）"},
            ],
            "quant_choices": self.TELA_QUANT_CHOICES,
            "audio_choices": ["generate", "none", "forced"],
            "vram_choices": ["auto", "6gb", "8gb", "12gb", "16gb", "24gb"],
            "window_rope_choices": ["global", "local"],
            "window_blend_choices": ["auto", "average", "pin", "warmup"],
            "pix_fmt_choices": ["yuv420p", "yuv444p"],
            "max_seconds": round(max(0, max_frames) / fps, 2),
            "min_seconds": round(max(0, min_frames) / fps, 2),
            "frame_align": {"enabled": align, "step": 17, "offset": 5},
            "param_docs": self.TELA_PARAM_DOCS,
        }

    def tela_config(self, query):
        port_id = str((query.get("port") or [""])[0] or "").strip()
        if not port_id:
            raise ApiError(400, "缺少 port 参数")
        data = self.store.read()
        port = next((item for item in data.get("ports") or []
                     if str(item.get("id")) == port_id), None)
        if not port:
            raise ApiError(404, "端口不存在：%s" % port_id)
        wf = self._tela_workflow_for_port(data, port)
        if not wf:
            raise ApiError(404, "端口 %s 没有绑定 Tela 工作流" % port_id)
        cfg = self._tela_merged(wf.get("tela"))
        return {
            "ok": True,
            "port": {"id": str(port.get("id")), "label": port.get("label") or ""},
            "workflow": {"id": wf.get("id"), "name": wf.get("name") or wf.get("id")},
            "tela": cfg,
            "meta": self._tela_meta(cfg),
        }

    def save_tela_config(self, body):
        body = body or {}
        port_id = str(body.get("port") or "").strip()
        incoming = body.get("tela")
        if not port_id:
            raise ApiError(400, "缺少 port 参数")
        if not isinstance(incoming, dict):
            raise ApiError(400, "tela 必须是 JSON 对象")
        data = self.store.read()
        port = next((item for item in data.get("ports") or []
                     if str(item.get("id")) == port_id), None)
        if not port:
            raise ApiError(404, "端口不存在：%s" % port_id)
        wf = self._tela_workflow_for_port(data, port)
        if not wf:
            raise ApiError(404, "端口 %s 没有绑定 Tela 工作流" % port_id)
        workflow_id = wf.get("id")
        base_dir = paths.BASE_DIR

        size_mode = str(incoming.get("size_mode") or "auto").strip().lower()
        if size_mode not in ("auto", "fixed"):
            size_mode = "auto"
        size_text = str(incoming.get("size") or "736x1024").strip()
        if not re.match(r"^(\d+\s*[x×]\s*\d+|\d+(?:\.\d+)?\s*mp)$", size_text, re.I):
            size_text = "736x1024"
        ref_size = str(incoming.get("ref_size") if incoming.get("ref_size") is not None
                       else "0.92mp").strip()
        if ref_size and not re.match(r"^(\d+\s*[x×]\s*\d+|\d+(?:\.\d+)?\s*mp)$",
                                     ref_size, re.I):
            ref_size = "0.92mp"
        quant = incoming.get("quant") if isinstance(incoming.get("quant"), dict) else {}
        clean_quant = {}
        for part, choices in self.TELA_QUANT_CHOICES.items():
            value = str(quant.get(part) or "").strip()
            clean_quant[part] = value if value in choices else choices[0]
        resolution_mp = incoming.get("resolution_megapixels")
        resolution_mp = resolution_mp if isinstance(resolution_mp, dict) else {}
        clean_mp = {}
        for key in ("480p", "720p", "1080p"):
            clean_mp[key] = round(self._tela_num(
                resolution_mp.get(key), self.TELA_DEFAULTS["resolution_megapixels"][key],
                0.1, 4.0), 3)
        min_refs = int(self._tela_num(incoming.get("min_refs"), 0, 0, 8, int))
        max_refs = int(self._tela_num(incoming.get("max_refs"), 0, 0, 8, int))
        if max_refs and min_refs > max_refs:
            min_refs = max_refs
        min_frames = int(self._tela_num(incoming.get("min_frames"), 5, 5, 721, int))
        max_frames = int(self._tela_num(incoming.get("max_frames"), 361, 5, 721, int))
        if max_frames < min_frames:
            max_frames = min_frames
        window_frames = int(self._tela_num(
            incoming.get("window_frames"), 49, 0, 361, int))
        window_overlap = int(self._tela_num(
            incoming.get("window_overlap"), 8, 0, 120, int))
        if window_frames and window_overlap >= window_frames:
            window_overlap = max(0, window_frames - 1)
        window_rope = str(incoming.get("window_rope") or "global").strip().lower()
        if window_rope not in ("global", "local"):
            window_rope = "global"
        window_blend = str(incoming.get("window_blend") or "auto").strip().lower()
        if window_blend not in ("auto", "average", "pin", "warmup"):
            window_blend = "auto"
        pix_fmt = str(incoming.get("pix_fmt") or "yuv420p").strip().lower()
        if pix_fmt not in ("yuv420p", "yuv444p"):
            pix_fmt = "yuv420p"
        clean = {
            "enabled": bool(incoming.get("enabled", True)),
            "exe": paths.store(str(incoming.get("exe") or "").strip())
            or (wf.get("tela") or {}).get("exe", ""),
            "models": paths.store(str(incoming.get("models") or "").strip())
            or (wf.get("tela") or {}).get("models", ""),
            "checkpoint": str(incoming.get("checkpoint") or "").strip()
            or self.TELA_DEFAULTS["checkpoint"],
            "lora": str(incoming.get("lora") or "none").strip(),
            "steps": int(self._tela_num(incoming.get("steps"), 6, 1, 50, int)),
            "quant": clean_quant,
            "size_mode": size_mode,
            "size": size_text,
            "megapixels": round(self._tela_num(incoming.get("megapixels"), 0.92, 0.1, 4.0), 3),
            "max_megapixels": round(self._tela_num(
                incoming.get("max_megapixels"), 2.2, 0.2, 4.0), 3),
            "resolution_megapixels": clean_mp,
            "fps": int(self._tela_num(incoming.get("fps"), 24, 8, 60, int)),
            "min_frames": min_frames,
            "max_frames": max_frames,
            "align_frames": bool(incoming.get("align_frames", True)),
            "min_refs": min_refs,
            "max_refs": max_refs,
            "ref_size": ref_size,
            "audio": str(incoming.get("audio") or "generate").strip() or "generate",
            "vram_budget": str(incoming.get("vram_budget") or "16gb").strip() or "16gb",
            "window_frames": window_frames,
            "window_overlap": window_overlap,
            "window_rope": window_rope,
            "window_blend": window_blend,
            "pix_fmt": pix_fmt,
            "seed": int(self._tela_num(incoming.get("seed"), 0, 0, 2 ** 50, int)),
            "timeout": int(self._tela_num(incoming.get("timeout"), 3600, 30, 14400, int)),
        }
        # 保留配置里已有的未知字段，避免升级后丢信息
        for key, value in (wf.get("tela") or {}).items():
            clean.setdefault(key, value)

        def mutator(current):
            target = workflow_repo.find(current, workflow_id)
            if not target:
                raise ApiError(404, "工作流不存在：%s" % workflow_id)
            target["tela"] = copy.deepcopy(clean)
            return copy.deepcopy(clean)

        saved = self.store.mutate(mutator)
        return {"ok": True, "tela": saved, "meta": self._tela_meta(saved),
                "workflow": {"id": workflow_id, "name": wf.get("name") or workflow_id}}

    # ---------------- Tela 任务队列（从代理日志解析，不打断正在运行的任务） ----------------

    TELA_LOG_STAGE_LABELS = {
        "queued": "排队等待 GPU",
        "preparing": "准备参考图",
        "loading": "加载模型",
        "encoding": "编码提示词/参考图",
        "sampling": "采样生成",
        "rendering": "采样生成",
        "decoding": "解码视频/音频",
        "finalizing": "封装成片",
        "done": "已完成",
        "failed": "失败",
    }

    @staticmethod
    def _tela_log_timestamp(hour, minute, second):
        moment = datetime.now().replace(
            hour=int(hour), minute=int(minute), second=int(second), microsecond=0)
        stamp = moment.timestamp()
        if stamp > time.time() + 3600:
            stamp -= 86400
        return stamp

    def _tela_proxy_status(self, port_id, task_id):
        """读取代理内存中的 Tela 任务状态；代理未启动或任务过期时返回 None。"""
        port_id = str(port_id or "").strip()
        if not port_id.isdigit():
            return None
        url = "http://127.0.0.1:%s/contents/generations/tasks/%s" % (
            port_id, quote(task_id, safe=""))
        try:
            payload = _http_json(url, 1.2)
        except Exception:
            return None
        return payload if isinstance(payload, dict) else None

    def tela_jobs(self, query):
        port_id = str((query.get("port") or [""])[0] or "").strip()
        if not port_id:
            raise ApiError(400, "缺少 port 参数")
        data = self.store.read()
        port = next((item for item in data.get("ports") or []
                     if str(item.get("id")) == port_id), None)
        if not port:
            raise ApiError(404, "端口不存在：%s" % port_id)
        wf = self._tela_workflow_for_port(data, port)
        if not wf or not isinstance(wf.get("tela"), dict):
            raise ApiError(404, "端口 %s 不是 Tela 端口" % port_id)
        log_path = os.path.join(paths.LOG_DIR, "runninghub_proxy.log")
        try:
            with open(log_path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 4 * 1024 * 1024))
                text = fh.read().decode("utf-8", "replace")
        except OSError as exc:
            raise ApiError(500, "读取 Tela 日志失败：%s" % exc)

        jobs = {}
        poll_first = {}
        last_seen = {}
        line_re = re.compile(
            r"^\[(\d{2}):(\d{2}):(\d{2})\]\s+\[Tela\]\s+"
            r"(tela[0-9a-fA-F]+)\s*\|\s*(.*)$")
        for line in text.splitlines():
            if "/contents/generations/tasks/" in line:
                hit = re.search(r"/contents/generations/tasks/(tela[0-9a-fA-F]+)", line)
                if hit:
                    prefix = re.match(r"^\[(\d{2}):(\d{2}):(\d{2})\]", line)
                    stamp = (self._tela_log_timestamp(*prefix.groups())
                             if prefix else time.time())
                    task_id = hit.group(1)
                    poll_first.setdefault(task_id, stamp)
                    last_seen[task_id] = max(last_seen.get(task_id, 0), stamp)
                continue
            if "[Tela]" not in line:
                continue
            match = line_re.match(line)
            if not match:
                continue
            stamp = self._tela_log_timestamp(*match.group(1, 2, 3))
            task_id = match.group(4)
            last_seen[task_id] = max(last_seen.get(task_id, 0), stamp)
            rest = match.group(5).strip()
            job = jobs.get(task_id)
            if rest.startswith("已受理"):
                if job and job.get("status") == "running":
                    continue
                parts = [part.strip() for part in rest.split("|")]
                duration = 0.0
                if len(parts) > 1:
                    try:
                        duration = float(parts[1].rstrip("s"))
                    except ValueError:
                        duration = 0.0
                ratio = parts[2] if len(parts) > 2 else ""
                resolution = (parts[3].replace("分辨率", "").strip()
                              if len(parts) > 3 else "")
                refs = 0
                if len(parts) > 4:
                    hit = re.search(r"(\d+)", parts[4])
                    refs = int(hit.group(1)) if hit else 0
                jobs[task_id] = {
                    "id": task_id, "status": "running", "stage": "queued",
                    "progress": 0, "accepted_ts": stamp, "started_ts": 0,
                    "finished_ts": 0, "duration": duration, "ratio": ratio,
                    "resolution": resolution, "refs": refs, "size": "",
                    "frames": 0, "result_url": "", "error": "",
                }
                continue
            if job is None:
                job = {
                    "id": task_id, "status": "running",
                    "stage": "loading" if rest.startswith("启动渲染") else "queued",
                    "progress": 10 if rest.startswith("启动渲染") else 0,
                    "accepted_ts": poll_first.get(task_id) or stamp,
                    "started_ts": 0, "finished_ts": 0,
                    "duration": 0, "ratio": "", "resolution": "", "refs": 0,
                    "size": "", "frames": 0, "result_url": "", "error": "",
                    "has_output": False,
                }
                jobs[task_id] = job
            if rest.startswith("启动渲染"):
                parts = [part.strip() for part in rest.split("|")]
                if len(parts) > 1:
                    hit = re.match(r"(\d+)\s*x\s*(\d+)", parts[1])
                    if hit:
                        job["size"] = "%sx%s" % (hit.group(1), hit.group(2))
                if len(parts) > 2:
                    hit = re.search(r"(\d+)", parts[2])
                    if hit:
                        job["frames"] = int(hit.group(1))
                job["started_ts"] = stamp
                job["stage"] = "loading"
                job["progress"] = 25
                continue
            if rest.startswith("命令:"):
                cmd = rest.split(":", 1)[1]
                hit = re.search(r"--size\s+(\d+x\d+)", cmd)
                if hit:
                    job["size"] = hit.group(1)
                hit = re.search(r"--frames\s+(\d+)", cmd)
                if hit:
                    job["frames"] = int(hit.group(1))
                refs = len(re.findall(r"--ref\s+\S+", cmd))
                if refs:
                    job["refs"] = refs
                continue
            if rest.startswith("完成"):
                job["status"] = "succeeded"
                job["stage"] = "done"
                job["progress"] = 100
                job["finished_ts"] = stamp
                hit = re.search(r"完成\s*->\s*(\S+)", rest)
                if hit:
                    job["result_url"] = hit.group(1)
                continue
            if rest.startswith("异常"):
                job["status"] = "failed"
                job["stage"] = "failed"
                job["progress"] = 100
                job["finished_ts"] = stamp
                job["error"] = rest.split("异常:", 1)[-1].strip()[:300]
                continue
            if job.get("status") != "running":
                continue
            job["has_output"] = True
            if not job.get("started_ts"):
                job["started_ts"] = stamp
            low = rest.lower()
            stage = ""
            progress = 0
            hit = re.search(r"window=(\d+)/(\d+)\s+step=(\d+)/(\d+)", low)
            if hit:
                win_index, win_count, step_index, step_count = (
                    int(hit.group(1)), int(hit.group(2)),
                    int(hit.group(3)), int(hit.group(4)))
                total_steps = max(1, win_count * step_count)
                done_steps = max(0, (win_index - 1) * step_count + step_index)
                job["stage"] = "sampling"
                job["progress"] = max(int(job.get("progress") or 0),
                                      55 + int(30.0 * done_steps / total_steps))
                continue
            if low.startswith("model ") or ("w4a4 self-contained" in low
                                            or "dit_load" in low or "lora_branch" in low):
                stage, progress = "loading", 18
            elif "ready in" in low:
                stage, progress = "encoding", 30
            elif "cache prompt=" in low:
                stage, progress = "sampling", 55
            elif "codecs evicted" in low or "dit_stream" in low:
                stage, progress = "sampling", 60
            elif "video_vae loaded" in low or "decode video_vae" in low:
                stage, progress = "decoding", 88
            elif low.startswith("stages ") or "render · render" in low:
                stage, progress = "finalizing", 95
            elif "clip i=" in low:
                stage, progress = "finalizing", 98
            elif "text_encoder" in low or "prefix=" in low:
                stage, progress = "encoding", 34
            if stage:
                job["stage"] = stage
                job["progress"] = max(int(job.get("progress") or 0), progress)

        now = time.time()
        # 日志里没有"已受理"行（log_info 只写控制台），首次轮询时间最接近真实提交时间
        for task_id, job in jobs.items():
            seen = poll_first.get(task_id)
            if seen and (not job["accepted_ts"] or seen < job["accepted_ts"]):
                job["accepted_ts"] = seen

        # 候选任务：日志中最近出现的任务，最多 12 个，避免向代理发太多请求
        candidates = [task_id for task_id, _ in
                      sorted(last_seen.items(), key=lambda item: item[1], reverse=True)][:12]
        candidates = [task_id for task_id in candidates if task_id in jobs]
        # 代理内存中的任务状态是权威来源：可准确区分运行、排队、完成与失败
        statuses = {}
        if candidates and str(port_id).isdigit():
            with concurrent.futures.ThreadPoolExecutor(
                    max_workers=min(6, len(candidates))) as pool:
                futures = {pool.submit(self._tela_proxy_status, port_id, task_id): task_id
                           for task_id in candidates}
                try:
                    for future in concurrent.futures.as_completed(futures, timeout=5):
                        task_id = futures[future]
                        try:
                            statuses[task_id] = future.result()
                        except Exception:
                            statuses[task_id] = None
                except concurrent.futures.TimeoutError:
                    pass
        proxy_ok = any(bool(item) for item in statuses.values())
        known_ids = set()
        result_dir = os.path.join(paths.LONG_VIDEO_DIR, "results")
        for task_id, job in jobs.items():
            remote = statuses.get(task_id)
            if not isinstance(remote, dict):
                continue
            status = str(remote.get("status") or "").strip().lower()
            progress = remote.get("progress")
            progress = progress if isinstance(progress, dict) else {}
            try:
                total = int(progress.get("total") or 0)
            except (TypeError, ValueError):
                total = 0
            if total > 0:
                job["frames"] = total
            if status == "succeeded":
                known_ids.add(task_id)
                job["status"] = "succeeded"
                job["stage"] = "done"
                job["progress"] = 100
                content = remote.get("content")
                content = content if isinstance(content, dict) else {}
                job["result_url"] = (
                    str(content.get("video_url") or "")
                    or "http://127.0.0.1:%s/files/longvideo/%s.mp4" % (port_id, task_id))
                if not job["finished_ts"]:
                    try:
                        job["finished_ts"] = os.path.getmtime(
                            os.path.join(result_dir, task_id + ".mp4"))
                    except OSError:
                        job["finished_ts"] = now
            elif status == "failed":
                error = remote.get("error")
                message = str(error.get("message") or "") if isinstance(error, dict) else ""
                if "不存在或已过期" in message:
                    continue
                known_ids.add(task_id)
                job["status"] = "failed"
                job["stage"] = "failed"
                job["progress"] = 100
                job["error"] = (message or job.get("error") or "Tela 渲染失败")[:300]
                if not job["finished_ts"]:
                    job["finished_ts"] = now
            elif status in ("running", "queued"):
                known_ids.add(task_id)

        # 过滤历史残留：只保留代理仍跟踪的运行任务，以及最近 30 分钟完成的记录
        kept = {}
        for task_id, job in jobs.items():
            if job["status"] == "running":
                if proxy_ok and task_id not in known_ids:
                    continue
                if not proxy_ok and now - (job["accepted_ts"] or now) > 3600:
                    continue
                kept[task_id] = job
            else:
                end = job["finished_ts"] or job["accepted_ts"] or 0
                if now - end <= 30 * 60:
                    kept[task_id] = job
        jobs = kept

        # 有 Tela CLI 输出的任务才真正占用 GPU，其余运行任务都是排队
        running = [job for job in jobs.values() if job["status"] == "running"]
        processing = [job for job in running if job.get("has_output")]
        active = None
        if processing:
            active = max(processing, key=lambda job: (job["progress"] or 0,
                                                      -(job["accepted_ts"] or 0)))
        elif running:
            active = min(running, key=lambda job: job["accepted_ts"] or 0)
        queued = [job for job in running if job is not active]
        queued.sort(key=lambda job: job["accepted_ts"] or 0)
        for index, job in enumerate(queued, 1):
            job["queue_pos"] = index
            job["stage"] = "queued"
            job["progress"] = 0
            job["started_ts"] = 0
        if active:
            active["queue_pos"] = 0
            if active["stage"] == "queued":
                active["stage"] = "preparing"
            active["progress"] = max(int(active.get("progress") or 0), 8)

        fps = 24
        try:
            fps = int((wf.get("tela") or {}).get("fps") or 24) or 24
        except (TypeError, ValueError):
            fps = 24
        for job in jobs.values():
            if job["frames"] and not job["duration"]:
                job["duration"] = round(job["frames"] / float(fps), 1)
            if (job["status"] == "running" and job["accepted_ts"]
                    and now - job["accepted_ts"] > 6 * 3600):
                job["status"] = "failed"
                job["stage"] = "failed"
                job["progress"] = 100
                job["error"] = "任务超过 6 小时未完成，可能已中断"
                job["finished_ts"] = now
                job["queue_pos"] = 0
            if job["status"] == "running":
                base = ((job["started_ts"] or job["accepted_ts"])
                        if job is active else job["accepted_ts"])
                job["elapsed_s"] = round(max(0.0, now - base), 1) if base else 0
            else:
                base = job["started_ts"] or job["accepted_ts"]
                end = job["finished_ts"] or now
                job["elapsed_s"] = round(max(0.0, end - base), 1) if base else 0
            job["wait_s"] = 0
        finished = [job for job in jobs.values() if job["status"] != "running"]
        finished.sort(key=lambda job: job["finished_ts"] or job["accepted_ts"] or 0,
                      reverse=True)
        active_ok = active if active and active["status"] == "running" else None
        ordered = ([active_ok] if active_ok else []) + queued + finished[:8]
        return {
            "ok": True, "source": "proxy" if proxy_ok else "log", "port": port_id,
            "updated_at": now,
            "active": active_ok["id"] if active_ok else "",
            "running_count": len([job for job in jobs.values()
                                  if job["status"] == "running"]),
            "queue_count": len(queued),
            "jobs": ordered,
        }
