"""运行时决策：按 8010 端口配置选择后端与工作流。

执行器每次提交只调用 resolve()，根据返回值决定走本地 ComfyUI、云端
RunningHub 还是 UPdream CLI，不再直接读取散落的 settings。

约定：
- 端口不存在（旧配置未迁移）→ {"fallback": True}，执行器沿用旧逻辑；
- 端口存在但没有可用后端 → {"ok": False, "error": {...}}，直接拒绝并给出修复提示；
- 本地/云端都勾选 → 本地可达且队列空闲走本地，否则走云端；
  云端配置不全时回到本地排队，避免把任务丢给不可用的后端。
"""

import json

from . import comfy_client, paths, secrets

LOCAL = "local"
CLOUD = "cloud"
CLI = "cli"

PLACEHOLDER_PREFIX = "REPLACE_WITH_"
MEDIA_LABELS = {"video": "视频", "image": "图片"}
BACKEND_LABELS = {"local": "本地 ComfyUI", "cloud": "云端 RunningHub", "cli": "UPdream CLI"}


def load_config():
    try:
        with open(paths.WORKFLOWS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def find_port(data, port_id):
    if port_id is None:
        return None
    for port in (data or {}).get("ports") or []:
        if str(port.get("id")) == str(port_id):
            return port
    return None


def find_workflow(data, workflow_id):
    if not workflow_id:
        return None
    for wf in (data or {}).get("workflows") or []:
        if wf.get("id") == workflow_id:
            return wf
    return None


def _placeholder(value):
    return not value or str(value).startswith(PLACEHOLDER_PREFIX)


def runninghub_key(data=None):
    """返回 (key, 来源)：显式配置 / 环境变量 / keys.json。"""
    data = data if isinstance(data, dict) else load_config()
    return secrets.resolve_runninghub_key(data.get("base") or {})


def _error(code, message, hint=""):
    return {
        "ok": False,
        "fallback": False,
        "error": {"code": code, "message": message, "hint": hint},
    }


def _ok(kind, candidate, reason, common, probe=None):
    result = {
        "ok": True,
        "fallback": False,
        "backend": kind,
        "backend_label": BACKEND_LABELS.get(kind, kind),
        "workflow_id": candidate.get("id") or "",
        "workflow_name": (candidate.get("workflow") or {}).get("name") or "",
        "reason": reason,
        "candidates": {
            key: {k: v for k, v in (val or {}).items() if k != "workflow"}
            for key, val in (common.get("candidates") or {}).items()
        },
    }
    result.update({k: v for k, v in common.items() if k != "candidates"})
    if probe is not None:
        result["local_probe"] = probe
    return result


def _local_candidate(port, data, media_type):
    wid = (port.get("default_workflow") or {}).get(LOCAL) or ""
    wf = find_workflow(data, wid)
    base = {"kind": LOCAL, "id": wid, "ready": False, "reason": ""}
    if not wf:
        base["reason"] = "本地默认工作流未选择或不存在"
        return base
    if wf.get("type", "video") != media_type:
        base["reason"] = "绑定的工作流类型不是%s" % MEDIA_LABELS.get(media_type, media_type)
        return base
    if wf.get("backend") != "comfyui":
        base["reason"] = "绑定的工作流不是 ComfyUI 来源"
        return base
    base.update({"ready": True, "workflow": wf})
    return base


def _cloud_candidate(port, data, media_type, header_key=""):
    wid = (port.get("default_workflow") or {}).get(CLOUD) or ""
    wf = find_workflow(data, wid)
    key, source = runninghub_key(data)
    key_ready = bool(header_key or key)
    base = {"kind": CLOUD, "id": wid, "ready": False, "reason": "",
            "key_ready": key_ready, "key_source": source or ("请求头" if header_key else "")}
    if not wf:
        base["reason"] = "云端默认工作流未选择或不存在"
        return base
    if wf.get("type", "video") != media_type:
        base["reason"] = "绑定的工作流类型不是%s" % MEDIA_LABELS.get(media_type, media_type)
        return base
    if wf.get("backend") != "runninghub":
        base["reason"] = "绑定的工作流不是 RunningHub 来源"
        return base
    if _placeholder(wf.get("workflow_id")) and wf.get("endpoint_type") != "magi2":
        base["reason"] = "云端 workflow_id 还是占位符"
        return base
    base.update({"ready": True, "workflow": wf})
    return base


def _cli_candidate(port, data, media_type):
    cfg = port.get("cli_model") or {}
    model = str(cfg.get("model") or "").strip()
    workflows = [w for w in (data or {}).get("workflows") or []
                 if w.get("backend") == "updream_cli"
                 and w.get("type", "video") == media_type]
    base = {"kind": CLI, "id": "", "ready": False, "reason": "", "model": model}
    if not workflows:
        base["reason"] = "没有可用的 CLI %s工作流" % MEDIA_LABELS.get(media_type, media_type)
        return base
    bound = (port.get("default_workflow") or {}).get(CLI) or ""
    wf = next((w for w in workflows if w.get("id") == bound), None)
    if wf is None and model:
        wf = next((w for w in workflows
                   if model in (w.get("variant"), w.get("id"))), None)
    if wf is None:
        wf = workflows[0]
    if not model:
        model = wf.get("variant") or wf.get("id") or ""
    base.update({"id": wf.get("id"), "ready": True, "workflow": wf, "model": model})
    return base


def probe_local(base, timeout=2.0, concurrency=1):
    """探测本地 ComfyUI：可达性与队列占用；队列达到并发上限视为忙。"""
    url = ((base or {}).get("comfyui") or {}).get("url") or ""
    if not url:
        return {"ok": False, "busy": True, "error": "未配置 ComfyUI 地址",
                "running": 0, "pending": 0, "concurrency": concurrency}
    info = comfy_client.probe(url, timeout=timeout)
    running = info.get("queue_running")
    pending = info.get("queue_pending")
    occupied = (running or 0) + (pending or 0)
    try:
        limit = max(1, int(concurrency or 1))
    except (TypeError, ValueError):
        limit = 1
    return {
        "ok": bool(info.get("ok")),
        "busy": occupied >= limit,
        "running": running,
        "pending": pending,
        "concurrency": limit,
        "version": info.get("version") or "",
        "error": info.get("error") or "",
    }


def _candidates(port, data, media_type, header_key):
    return {
        LOCAL: _local_candidate(port, data, media_type),
        CLOUD: _cloud_candidate(port, data, media_type, header_key),
        CLI: _cli_candidate(port, data, media_type),
    }


def _enabled_backends(port):
    backends = port.get("backends") or {}
    return [kind for kind in (LOCAL, CLOUD, CLI) if backends.get(kind)]


def resolve(port_id, media_type, header_key="", data=None, probe=True, timeout=2.0):
    """解析一次提交应走的后端与工作流。

    media_type: "video" / "image"
    header_key: UPdream 请求头里的 RunningHub Key（云端可用性判断）
    """
    data = data if isinstance(data, dict) else load_config()
    port = find_port(data, port_id)
    if not port:
        return {"ok": False, "fallback": True, "reason": "no_port",
                "port_id": str(port_id or "")}
    if not port.get("enabled", True):
        return _error("E_PORT_DISABLED", "端口 %s 已在控制台停用" % port_id,
                      "打开 http://127.0.0.1:8010/ 启用该端口，或检查启动脚本的端口号")
    port_type = port.get("type") or media_type
    if port_type != media_type:
        return _error(
            "E_PORT_TYPE",
            "端口 %s 是%s端口，收到%s请求" % (
                port_id, MEDIA_LABELS.get(port_type, port_type),
                MEDIA_LABELS.get(media_type, media_type)),
            "在控制台端口页修改端口类型，或把请求发到正确协议的端口")

    enabled = _enabled_backends(port)
    if not enabled:
        return _error("E_PORT_BACKEND", "端口 %s 未勾选任何执行后端" % port_id,
                      "在控制台端口页勾选本地 / 云端 / CLI，并选择默认工作流")

    candidates = _candidates(port, data, media_type, header_key)
    common = {
        "port_id": str(port_id),
        "port_label": port.get("label") or "",
        "media_type": media_type,
        "candidates": candidates,
    }
    base = data.get("base") or {}
    backends = port.get("backends") or {}

    # 单后端：直接使用绑定工作流，保持旧行为（本地不可达时由执行器等待/报错）
    if len(enabled) == 1:
        kind = enabled[0]
        cand = candidates[kind]
        if not cand.get("ready"):
            return _error(
                "E_PORT_WF",
                "端口 %s 绑定的%s不可用：%s" % (
                    port_id, BACKEND_LABELS.get(kind, kind), cand.get("reason") or ""),
                "在控制台端口页重新选择默认工作流或补齐云端配置")
        return _ok(kind, cand, "only_" + kind, common)

    local, cloud, cli = candidates[LOCAL], candidates[CLOUD], candidates[CLI]
    local_probe = None
    if LOCAL in enabled and local.get("ready"):
        if probe:
            local_probe = probe_local(
                base, timeout, backends.get("local_concurrency", 1))
        else:
            local_probe = {"ok": True, "busy": False}
        if local_probe.get("ok") and not local_probe.get("busy"):
            return _ok(LOCAL, local, "local_idle", common, local_probe)

    cloud_usable = (CLOUD in enabled and cloud.get("ready")
                    and cloud.get("key_ready"))
    if cloud_usable:
        if local_probe is None:
            reason = "local_missing"
        elif local_probe.get("ok"):
            reason = "local_busy"
        else:
            reason = "local_unreachable"
        return _ok(CLOUD, cloud, reason, common, local_probe)

    if CLI in enabled and cli.get("ready"):
        return _ok(CLI, cli, "cli_fallback", common, local_probe)

    # 云端配置不完整：回到本地排队，避免任务直接失败
    if LOCAL in enabled and local.get("ready") and local_probe and local_probe.get("ok"):
        return _ok(LOCAL, local, "cloud_unavailable", common, local_probe)

    # 只勾云端但缺 Key：交给提交层返回 401，保持旧协议
    if CLOUD in enabled and cloud.get("ready"):
        return _ok(CLOUD, cloud, "cloud_key_missing", common, local_probe)

    return _error(
        "E_NO_BACKEND",
        "端口 %s 没有可用后端：%s" % (
            port_id,
            "；".join(filter(None, [local.get("reason"), cloud.get("reason"),
                                    cli.get("reason")])) or "未绑定工作流"),
        "检查 ComfyUI 是否启动、RunningHub Key 与云端 workflow_id 是否配置")


def static_preference(port_id, data=None, media_type=None):
    """状态页/启动日志用的静态首选：本地 → 云端 → CLI，不探测、不校验 Key。"""
    data = data if isinstance(data, dict) else load_config()
    port = find_port(data, port_id)
    if not port or not port.get("enabled", True):
        return None, None
    media_type = media_type or port.get("type") or "video"
    candidates = _candidates(port, data, media_type, "")
    for kind in _enabled_backends(port):
        cand = candidates.get(kind) or {}
        if cand.get("ready"):
            return cand.get("id"), kind
    return None, None


def port_policy(port_id, data=None):
    """端口级策略（增强/超分/插帧/长视频），供执行器按端口覆盖全局设置。"""
    data = data if isinstance(data, dict) else load_config()
    port = find_port(data, port_id)
    if not port:
        return None
    return {
        "id": str(port.get("id")),
        "label": port.get("label") or "",
        "type": port.get("type") or "video",
        "backends": dict(port.get("backends") or {}),
        "enhancer": dict(port.get("enhancer") or {}),
        "upscale": dict(port.get("upscale") or {}),
        "interp": dict(port.get("interp") or {}),
        "long_video": dict(port.get("long_video") or {}),
        "cli_model": dict(port.get("cli_model") or {}),
    }
