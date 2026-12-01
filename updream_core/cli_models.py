"""UPdream CLI 模型注册表：图片/视频模型、草稿档与参数适配。

`updream model list` 能动态拿到模型元数据；这里保存控制台里可勾选的模型、
默认参数与草稿档。执行器只按端口绑定的 key 取 profile，不直接硬编码模型。
"""

import json
import os
import re
import shlex
import subprocess

from . import paths, schema

CLI_MODELS_FILE = os.path.join(paths.DATA_DIR, "cli_models.json")

# CLI 平台：UPdream 已接入；其余先预留位置，后续按统一命令行协议接入
PLATFORMS = [
    {"id": "updream", "name": "UPdream", "cli": "updream", "available": True,
     "note": "已安装：updream model list / generate video"},
    {"id": "jimeng", "name": "即梦", "cli": "", "available": True,
     "note": "本地安装即梦 CLI（dreamina-canvas）后自动探测 model ls 并映射模型"},
    {"id": "runninghub", "name": "RunningHub", "cli": "", "available": True,
     "note": "本地安装 rh CLI 后自动探测全部模型；云端工作流仍走 RunningHub 工作流库"},
]
PLATFORM_MAP = {item["id"]: item for item in PLATFORMS}

DEFAULT_MODELS = [
    {
        "key": "wan-3.0",
        "type": "video",
        "label": "Wan 3.0",
        "cli_model": "wan-3.0",
        "enabled": True,
        "draft": False,
        "resolution_format": "upper",
        "defaults": {"resolution": "720P", "duration": 5, "aspect_ratio": "adaptive"},
        "params": {"prompt_extend": True, "mode": "standard"},
        "generate_types": ["t2v", "i2v", "firstlast", "ref2v", "video_edit"],
        "resolutions": ["480P", "720P", "1080P"],
        "durations": list(range(2, 31)),
        "supports_audio": False,
        "notes": "已接入：本地 wan-3.0 单段/长视频与 RunningHub 超分链路。",
    },
    {
        "key": "sed2-5",
        "type": "video",
        "label": "Seedance 2.5",
        "cli_model": "sed2-5",
        "enabled": True,
        "draft": False,
        "resolution_format": "lower",
        "defaults": {"resolution": "720p", "duration": 5, "aspect_ratio": "adaptive"},
        "params": {"audio": True},
        "generate_types": ["t2v", "i2v", "ref2v", "video_edit", "clip2v"],
        "resolutions": ["480p", "720p", "1080p", "4k"],
        "durations": list(range(4, 31)),
        "supports_audio": True,
        "notes": "标准档；参考图/视频/音频走 generate video --param。",
    },
    {
        "key": "sed2-5-draft",
        "type": "video",
        "label": "Seedance 2.5 草稿",
        "cli_model": "sed2-5",
        "enabled": True,
        "draft": True,
        "resolution_format": "lower",
        "defaults": {"resolution": "480p", "duration": 4, "aspect_ratio": "adaptive"},
        "params": {"audio": False, "output_format": "mp4"},
        "slot_map": {"images": "ref_images", "videos": "ref_videos",
                     "audios": "ref_audios", "seed": "seed", "ratio": "aspect_ratio",
                     "resolution": "resolution", "duration": "duration",
                     "generate_type": "generate_type"},
        "generate_types": ["t2v", "i2v", "ref2v"],
        "resolutions": ["480p"],
        "durations": [4, 5, 6, 7, 8, 9, 10],
        "supports_audio": False,
        "notes": "草稿档：固定 480p / 4s，仅用于快速验证构图与提示词；正式出片请切标准档。",
    },
    {
        "key": "sed2-5-flash",
        "type": "video",
        "label": "Seedance 2.5 Flash",
        "cli_model": "sed2-5-flash",
        "enabled": False,
        "draft": False,
        "resolution_format": "lower",
        "defaults": {"resolution": "720p", "duration": 5, "aspect_ratio": "adaptive"},
        "params": {},
        "generate_types": ["t2v", "i2v", "ref2v", "video_edit", "clip2v"],
        "resolutions": ["480p", "720p"],
        "durations": list(range(4, 31)),
        "supports_audio": True,
        "notes": "快速档；默认关闭，确认计费后再启用。",
    },
    {
        "key": "sed2",
        "type": "video",
        "label": "Seedance 2.0",
        "cli_model": "sed2",
        "enabled": False,
        "draft": False,
        "resolution_format": "lower",
        "defaults": {"resolution": "720p", "duration": 5, "aspect_ratio": "adaptive"},
        "params": {},
        "generate_types": ["t2v", "i2v", "ref2v", "video_edit"],
        "resolutions": ["480p", "720p", "1080p", "4k"],
        "durations": list(range(4, 31)),
        "supports_audio": True,
        "notes": "待评估：与 2.5 共用 generate video，可先按标准档接入。",
    },
    {
        "key": "kling-v4",
        "type": "video",
        "label": "Kling 4.0",
        "cli_model": "kling-v4",
        "enabled": False,
        "draft": False,
        "resolution_format": "lower",
        "defaults": {"resolution": "720p", "duration": 5, "aspect_ratio": "16:9"},
        "params": {},
        "generate_types": ["t2v", "i2v", "firstlast", "multiframe", "ref2v", "video_edit"],
        "resolutions": ["720p", "1080p"],
        "durations": [],
        "supports_audio": False,
        "notes": "待评估：含 multiframe 等特殊操作，需单独适配素材槽。",
    },
    {
        "key": "minimax-h3-max",
        "type": "video",
        "label": "MiniMax H3 Max",
        "cli_model": "minimax-h3-max",
        "enabled": False,
        "draft": False,
        "resolution_format": "lower",
        "defaults": {"resolution": "768p", "duration": 5, "aspect_ratio": "16:9"},
        "params": {},
        "generate_types": ["t2v", "i2v"],
        "resolutions": ["480P", "768P"],
        "durations": [],
        "supports_audio": False,
        "notes": "待评估：可走统一 t2v/i2v，参数需按 model get 校对。",
    },
    {
        "key": "qwen-image-3.0",
        "type": "image",
        "label": "Qwen Image 3.0",
        "cli_model": "qwen-image-3.0",
        "enabled": False,
        "draft": False,
        "resolution_format": "lower",
        "defaults": {"resolution": "1K", "aspect_ratio": "1:1"},
        "params": {},
        "generate_types": [],
        "resolutions": ["1K", "2K"],
        "durations": [],
        "supports_audio": False,
        "notes": "需先实现 updream generate image 后端；当前仅登记。",
    },
    {
        "key": "seedream-5.5",
        "type": "image",
        "label": "Seedream 5.5",
        "cli_model": "seedream-5.5",
        "enabled": False,
        "draft": False,
        "resolution_format": "lower",
        "defaults": {"resolution": "1K", "aspect_ratio": "1:1"},
        "params": {},
        "generate_types": [],
        "resolutions": ["1K", "1.5K", "2K"],
        "durations": [],
        "supports_audio": False,
        "notes": "需先实现 updream generate image 后端；当前仅登记。",
    },
    {
        "key": "minimax-h3-image",
        "type": "image",
        "label": "MiniMax H3 Image",
        "cli_model": "minimax-h3-image",
        "enabled": False,
        "draft": False,
        "resolution_format": "lower",
        "defaults": {"resolution": "1K", "aspect_ratio": "1:1"},
        "params": {},
        "generate_types": [],
        "resolutions": ["1K", "2K", "4K"],
        "durations": [],
        "supports_audio": False,
        "notes": "需先实现 updream generate image 后端；当前仅登记。",
    },
]


def _model_defaults():
    rows = []
    for item in DEFAULT_MODELS:
        row = dict(item)
        row.setdefault("platform", "updream")
        rows.append(row)
    return rows


def load_registry():
    """读取控制台注册表；文件不存在时返回内置默认（不自动落盘）。"""
    try:
        with open(CLI_MODELS_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, json.JSONDecodeError):
        saved = None
    if not isinstance(saved, dict):
        return {"version": 1, "updated_at": "", "models": _model_defaults(),
                "path": CLI_MODELS_FILE}
    models = []
    for item in saved.get("models") or []:
        if not isinstance(item, dict) or not item.get("key"):
            continue
        item.setdefault("platform", "updream")
        models.append(item)
    return {
        "version": saved.get("version") or 1,
        "updated_at": saved.get("updated_at") or "",
        "models": models,
        "path": CLI_MODELS_FILE,
    }


def save_registry(models):
    paths.ensure_data_dirs()
    payload = {
        "version": 1,
        "updated_at": schema.now_iso(),
        "models": models,
    }
    tmp = CLI_MODELS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CLI_MODELS_FILE)
    return payload


def get_model(key, registry=None):
    registry = registry or load_registry()
    for item in registry.get("models") or []:
        if item.get("key") == key:
            return dict(item)
    return None


def enabled_models(media_type="", registry=None):
    registry = registry or load_registry()
    return [item for item in registry.get("models") or []
            if item.get("enabled") and (not media_type or item.get("type") == media_type)]


def update_model(key, patch, registry=None):
    registry = registry or load_registry()
    models = registry.get("models") or []
    for index, item in enumerate(models):
        if item.get("key") != key:
            continue
        merged = dict(item)
        for field in ("label", "enabled", "draft", "cli_model", "notes",
                      "resolution_format", "generate_types", "resolutions",
                      "durations", "supports_audio", "platform", "usable",
                      "slot_map"):
            if field in patch:
                merged[field] = patch[field]
        for field in ("defaults", "params", "smoke"):
            if isinstance(patch.get(field), dict):
                base = dict(merged.get(field) or {})
                base.update(patch[field])
                merged[field] = base
        models[index] = merged
        saved = save_registry(models)
        return merged, saved
    return None, registry


def delete_model(key):
    registry = load_registry()
    models = registry.get("models") or []
    kept = [item for item in models if item.get("key") != key]
    if len(kept) == len(models):
        return None, registry
    saved = save_registry(kept)
    return key, saved


def upsert_model(payload, registry=None):
    """CLI 导入：按 key 新建或更新一条模型记录。"""
    registry = registry or load_registry()
    payload = dict(payload or {})
    key = str(payload.get("key") or "").strip()
    if not key:
        raise ValueError("缺少模型 key")
    platform = str(payload.get("platform") or "updream").strip()
    if platform not in PLATFORM_MAP:
        raise ValueError("未知 CLI 平台：%s" % platform)
    models = registry.get("models") or []
    existing = next((item for item in models if item.get("key") == key), None)
    base = dict(existing or {
        "key": key,
        "platform": platform,
        "type": payload.get("type") or "video",
        "label": payload.get("label") or key,
        "cli_model": payload.get("cli_model") or key,
        "enabled": False,
        "draft": False,
        "resolution_format": "lower",
        "defaults": {"resolution": "720p", "duration": 5, "aspect_ratio": "adaptive"},
        "params": {},
        "generate_types": [],
        "resolutions": [],
        "durations": [],
        "supports_audio": False,
        "notes": "",
        "usable": False,
        "smoke": {},
        "slot_map": {},
    })
    for field in ("type", "label", "cli_model", "enabled", "draft", "notes",
                  "resolution_format", "generate_types", "resolutions",
                  "durations", "supports_audio", "platform", "usable", "slot_map"):
        if field in payload:
            base[field] = payload[field]
    for field in ("defaults", "params", "smoke"):
        if isinstance(payload.get(field), dict):
            merged = dict(base.get(field) or {})
            merged.update(payload[field])
            base[field] = merged
    if existing:
        models = [base if item.get("key") == key else item for item in models]
    else:
        models.append(base)
    saved = save_registry(models)
    return base, saved


def platform_list():
    """平台清单：附每个平台下的模型数量（含预留平台 0）。"""
    registry = load_registry()
    counts = {}
    for item in registry.get("models") or []:
        pid = item.get("platform") or "updream"
        counts[pid] = counts.get(pid, 0) + 1
    rows = []
    for item in load_platform_configs():
        row = {k: v for k, v in item.items() if k != "api_key"}
        row["api_key_set"] = bool(item.get("api_key"))
        row["api_key_masked"] = ("****" + item["api_key"][-4:]) if item.get("api_key") else ""
        row["model_count"] = counts.get(item["id"], 0)
        if item["id"] == "jimeng":
            detected = resolve_jimeng_cli(str(item.get("cli") or ""))
            row["installed"] = bool(detected)
            row["cli"] = detected or ""
            if detected:
                row["available"] = True
                if "预留" in str(row.get("note") or ""):
                    row["note"] = "本地已安装即梦 CLI：自动探测 model ls 并映射模型"
        elif item["id"] == "runninghub":
            detected = resolve_rh_cli(str(item.get("cli") or ""))
            row["installed"] = bool(detected)
            row["cli"] = detected or ""
            if detected:
                row["available"] = True
                if "预留" in str(row.get("note") or ""):
                    row["note"] = "本地已安装 rh CLI：自动探测全部模型并映射"
        elif item["id"] == "updream":
            detected = resolve_cli(str(item.get("cli") or ""))
            row["installed"] = bool(detected)
            row["cli"] = detected or ""
        else:
            row["installed"] = bool(row.get("cli"))
        rows.append(row)
    return rows


PLATFORMS_FILE = os.path.join(paths.DATA_DIR, "cli_platforms.json")


def load_platform_configs():
    """平台配置：内置平台 + data/cli_platforms.json 中保存的 CLI/Key/帮助文本。"""
    rows = [dict(item) for item in PLATFORMS]
    by_id = {item["id"]: item for item in rows}
    try:
        with open(PLATFORMS_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    for item in (saved.get("platforms") if isinstance(saved, dict) else []) or []:
        pid = item.get("id")
        if not pid or pid == "libtv":
            continue
        if pid in by_id:
            by_id[pid].update(item)
        else:
            base = {"id": pid, "name": item.get("name") or pid, "cli": "",
                    "available": True, "note": "自定义 CLI 平台"}
            base.update(item)
            rows.append(base)
            by_id[pid] = base
    return rows


def get_platform_config(platform_id):
    for item in load_platform_configs():
        if item.get("id") == platform_id:
            return item
    return None


def save_platform_config(payload):
    payload = dict(payload or {})
    pid = str(payload.get("id") or "").strip()
    if not pid:
        raise ValueError("缺少平台 id")
    current = get_platform_config(pid) or {"id": pid, "name": pid, "cli": "",
                                           "available": True, "note": "自定义 CLI 平台"}
    for key in ("name", "cli", "help_text", "note"):
        if key in payload:
            current[key] = str(payload.get(key) or "").strip()
    if payload.get("api_key") == "__CLEAR__":
        current["api_key"] = ""
    elif payload.get("api_key"):
        current["api_key"] = str(payload["api_key"]).strip()
    if payload.get("available") is not None:
        current["available"] = bool(payload["available"])
    elif current.get("cli"):
        current["available"] = True
    try:
        with open(PLATFORMS_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = {}
    rows = [item for item in (saved.get("platforms") or [])
            if isinstance(item, dict) and item.get("id") != pid]
    rows.append(current)
    saved = {"version": 1, "updated_at": schema.now_iso(), "platforms": rows}
    os.makedirs(paths.DATA_DIR, exist_ok=True)
    tmp = PLATFORMS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(saved, f, ensure_ascii=False, indent=2)
    os.replace(tmp, PLATFORMS_FILE)
    return {k: v for k, v in current.items() if k != "api_key"}


def _parse_help_models(text, media_type="video"):
    """从 CLI --help 文本里尽力提取模型候选。"""
    tokens = []
    for pattern in (r"--model[\s=]+([A-Za-z0-9._/:+-]{2,64})",
                    r"-m[\s,=]+([A-Za-z0-9._/:+-]{2,64})",
                    r"(?:models?|choices?)[:：]\s*([A-Za-z0-9._/:+-]{2,64}(?:[,\s]+[A-Za-z0-9._/:+-]{2,64})*)"):
        for match in re.findall(pattern, text or "", re.I):
            for token in re.split(r"[,\s]+", match):
                token = token.strip().strip("'\"")
                if token and not token.startswith("-") and token.lower() not in (
                        "model", "models", "value", "name", "string", "path"):
                    tokens.append(token)
    seen = []
    for token in tokens:
        if token not in seen:
            seen.append(token)
    return [{"key": token, "cli_model": token, "label": token, "type": media_type,
             "generate_types": [], "resolutions": [], "durations": [],
             "supports_audio": False, "notes": "由 CLI 帮助文本解析出的候选模型"}
            for token in seen[:80]]


def probe_platform(payload):
    """按用户填写的 CLI 命令/帮助文本探测候选模型。

    UPdream 走 model list 结构化探测；其他平台先运行 --help，再解析模型候选。
    """
    payload = payload or {}
    pid = str(payload.get("id") or "").strip()
    platform = get_platform_config(pid) or {}
    cli = str(payload.get("cli") or platform.get("cli") or "").strip()
    help_text = str(payload.get("help_text") or platform.get("help_text") or "")
    media_type = str(payload.get("type") or "video")
    identity = " ".join([pid, str(platform.get("name") or ""), cli]).lower()
    if pid == "jimeng" or "即梦" in identity or "dreamina" in identity:
        result = probe_jimeng(cli)
        result["help"] = help_text
        return result
    if pid == "runninghub" or "runninghub" in identity or "rh-cli" in identity:
        result = probe_runninghub_cli(cli)
        result["help"] = help_text
        return result
    if "updream" in identity:
        result = probe(cli)
        return {"ok": result.get("ok"), "error": result.get("error", ""),
                "cli": result.get("cli") or cli, "help": help_text,
                "candidates": result.get("models") or [], "parser": "updream"}
    if not help_text and cli:
        try:
            proc = subprocess.run(shlex.split(cli, posix=False) + ["--help"],
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=20)
            help_text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            return {"ok": False, "error": "CLI 帮助获取失败：%s" % exc, "cli": cli,
                    "help": "", "candidates": [], "parser": "help"}
    candidates = _parse_help_models(help_text, media_type)
    return {"ok": bool(candidates), "error": "" if candidates else "未能从帮助文本解析出模型",
            "cli": cli, "help": help_text[:12000], "candidates": candidates,
            "parser": "help"}


def _extract_json(text):
    start = (text or "").find("{")
    end = (text or "").rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except ValueError:
        return None


def resolve_cli(path=""):
    if path:
        resolved = paths.resolve(path)
        if os.path.isfile(resolved):
            return resolved
    # updream CLI 属于可选增强，未显式配置时允许自动探测
    default = os.path.expandvars(r"%USERPROFILE%\bin\updream.exe")
    if os.path.isfile(default):
        return default
    import shutil
    return shutil.which("updream") or ""


# ---------------- 即梦 CLI（dreamina-canvas） ----------------

JIMENG_CLI = "dreamina-canvas"


def resolve_jimeng_cli(path=""):
    """定位本地即梦 CLI：显式路径 > 环境变量 > %USERPROFILE%\\bin > PATH。"""
    if path:
        resolved = paths.resolve(path)
        if os.path.isfile(resolved):
            return os.path.abspath(resolved)
    env = os.path.expandvars(os.environ.get("DREAMINA_CANVAS_CLI") or "")
    if env and os.path.isfile(env):
        return env
    default = os.path.expandvars(r"%USERPROFILE%\bin\dreamina-canvas.exe")
    if os.path.isfile(default):
        return default
    import shutil
    return shutil.which(JIMENG_CLI) or ""


def _jimeng_run(cli, args, timeout=90):
    """调用即梦 CLI 并按 schemaVersion 2 解析 JSON 回执。"""
    try:
        proc = subprocess.run([cli] + list(args), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "即梦 CLI 调用失败：%s" % exc
    data = _extract_json(proc.stdout) or _extract_json(proc.stderr)
    if not isinstance(data, dict):
        detail = (proc.stdout or proc.stderr or "").strip()[:300]
        return None, detail or "即梦 CLI 输出无法解析"
    if data.get("ok") is False:
        error = data.get("error") or {}
        return None, error.get("message") or "即梦 CLI 返回失败"
    return data, ""


def _jimeng_auth(cli):
    data, error = _jimeng_run(cli, ["auth", "status", "--format", "json"], timeout=30)
    if data is None:
        return {"ok": False, "error": error}
    payload = data.get("data") or {}
    return {"ok": bool(payload.get("loggedIn")), "error": "",
            "expires_at": payload.get("expiresAt") or ""}


def _jimeng_flag(mode, name):
    for flag in (mode or {}).get("flags") or []:
        if isinstance(flag, dict) and flag.get("flag") == name:
            return flag
    return {}


def _jimeng_durations(flag):
    if not flag:
        return []
    try:
        low = int(flag.get("min"))
        high = int(flag.get("max") or low)
        step = int(flag.get("step") or 1)
        return list(range(low, high + 1, max(1, step)))
    except (TypeError, ValueError):
        return []


JIMENG_MODE_TYPES = {
    "t2i": "t2i", "i2i": "i2i",
    "t2v": "t2v", "i2v": "i2v",
    "first_last_frame": "firstlast", "firstlast": "firstlast",
    "m2v": "ref2v", "ref2v": "ref2v",
    "video_edit": "video_edit", "clip2v": "clip2v",
}


def _jimeng_candidate(item, media_type):
    """把即梦 model ls 的条目转换成 CLI 注册表候选模型。"""
    model = str(item.get("model") or "").strip()
    if not model:
        return None
    modes = [m for m in item.get("modes") or [] if isinstance(m, dict)]
    mode_names = [str(m.get("name") or "").strip() for m in modes if m.get("name")]
    primary = next((m for m in modes if str(m.get("name") or "").lower()
                    in ("t2i", "t2v")), modes[0] if modes else {})
    generate_types = []
    for name in mode_names:
        mapped = JIMENG_MODE_TYPES.get(name.lower(), name)
        if mapped and mapped not in generate_types:
            generate_types.append(mapped)
    resolutions = []
    for mode in [primary] + modes:
        for value in _jimeng_flag(mode, "--resolution").get("values") or []:
            if value not in resolutions:
                resolutions.append(value)
    ratios = _jimeng_flag(primary, "--ratio").get("values") or []
    defaults = {
        "resolution": _jimeng_flag(primary, "--resolution").get("defaultValue")
        or (resolutions[0] if resolutions else ""),
        "aspect_ratio": _jimeng_flag(primary, "--ratio").get("defaultValue")
        or (ratios[0] if ratios else ("16:9" if media_type == "video" else "1:1")),
    }
    duration_flag = _jimeng_flag(primary, "--duration")
    durations = _jimeng_durations(duration_flag)
    defaults["duration"] = duration_flag.get("defaultValue") \
        or (durations[0] if durations else (5 if media_type == "video" else 0))
    ref_limits = {"image": 0, "video": 0, "audio": 0}
    for mode in modes:
        for ref in (mode.get("references") or {}).get("types") or []:
            kind = str((ref or {}).get("mediaType") or "")
            if kind not in ref_limits:
                continue
            try:
                limit = int((ref or {}).get("max") or 0)
            except (TypeError, ValueError):
                limit = 0
            ref_limits[kind] = max(ref_limits[kind], limit)
    notes = ["即梦 CLI 探测"]
    if mode_names:
        notes.append("模式 " + " / ".join(mode_names))
    vip_modes = [str(m.get("name")) for m in modes if m.get("vipRequired")]
    if vip_modes:
        notes.append("会员模式 " + " / ".join(vip_modes))
    if ref_limits["image"]:
        notes.append("参考图最多 %d 张" % ref_limits["image"])
    return {
        "key": "jimeng:%s" % model,
        "cli_model": model,
        "type": media_type,
        "label": item.get("displayName") or model,
        "generate_types": generate_types,
        "resolutions": resolutions,
        "durations": durations,
        "supports_audio": bool(ref_limits["audio"]),
        "max_reference_images": ref_limits["image"],
        "max_reference_audios": ref_limits["audio"],
        "max_reference_videos": ref_limits["video"],
        "defaults": defaults,
        "notes": "；".join(notes),
    }


def probe_jimeng(cli_path="", timeout=90):
    """只读探测本地即梦 CLI：登录态 + model ls 图片/视频模型。"""
    cli = resolve_jimeng_cli(cli_path)
    base = {"installed": bool(cli), "cli": cli, "candidates": [],
            "parser": "jimeng", "help": "", "auth": {"ok": False, "error": ""}}
    if not cli:
        base["error"] = ("未检测到本地即梦 CLI（dreamina-canvas）。请先安装，"
                         "并确认终端可执行 dreamina-canvas --help")
        return base
    auth = _jimeng_auth(cli)
    base["auth"] = auth
    if not auth.get("ok"):
        base["error"] = "即梦 CLI 未登录，请先执行 dreamina-canvas auth login"
        return base
    candidates, errors = [], []
    for media_type in ("image", "video"):
        data, error = _jimeng_run(
            cli, ["model", "ls", "--type", media_type, "--format", "json"], timeout=timeout)
        if data is None:
            errors.append("%s：%s" % (media_type, error))
            continue
        for item in (data.get("data") or {}).get("items") or []:
            if not isinstance(item, dict):
                continue
            if str(item.get("type") or media_type) != media_type:
                continue
            entry = _jimeng_candidate(item, media_type)
            if entry:
                candidates.append(entry)
    base["candidates"] = candidates
    base["ok"] = bool(candidates)
    base["error"] = "" if candidates else ("；".join(errors) or "即梦 CLI 未返回可用模型")
    return base


# ---------------- RunningHub CLI（rh） ----------------

RH_CLI = "rh"

# rh model list 的 task 到 UP-ComfyUI 生成模式的映射
RH_TASK_TYPES = {
    "text-to-image": "t2i", "image-to-image": "i2i",
    "image-upscale": "i2i", "image-other": "i2i",
    "image-to-world": "i2i", "multi-image-to-world": "i2i",
    "text-to-video": "t2v", "image-to-video": "i2v",
    "start-end-to-video": "firstlast", "reference-to-video": "ref2v",
    "multimodal-video": "ref2v", "motion-control": "ref2v",
    "video-edit": "video_edit", "video-extend": "video_edit",
    "lip-sync-video": "ref2v", "video-to-world": "i2v",
    "video-transition": "ref2v", "video-effects": "ref2v",
    "video-subtitle-erase": "video_edit", "video-upscale": "video_edit",
    "video-fps-increase": "video_edit", "video-other": "i2v",
}
RH_TASK_LABELS = {
    "text-to-image": "文生图", "image-to-image": "图生图",
    "image-upscale": "图片放大", "image-other": "图片处理",
    "image-to-world": "图片转世界", "multi-image-to-world": "多图转世界",
    "text-to-video": "文生视频", "image-to-video": "图生视频",
    "start-end-to-video": "首尾帧", "reference-to-video": "参考生视频",
    "multimodal-video": "多模态", "motion-control": "动作控制",
    "video-edit": "视频编辑", "video-extend": "视频延长",
    "lip-sync-video": "对口型", "video-to-world": "视频转世界",
    "video-transition": "视频转场", "video-effects": "视频特效",
    "video-subtitle-erase": "字幕擦除", "video-upscale": "视频放大",
    "video-fps-increase": "视频补帧", "video-other": "视频处理",
}
RH_SKIP_TASKS = {"upload-character"}


def resolve_rh_cli(path=""):
    """定位本地 RunningHub CLI：显式路径 > PATH > 常见 Python Scripts 目录。"""
    if path:
        resolved = paths.resolve(path)
        if os.path.isfile(resolved):
            return os.path.abspath(resolved)
    import glob
    import shutil
    found = shutil.which(RH_CLI)
    if found:
        return found
    pattern = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Python\Python*\Scripts\rh.exe")
    matches = sorted(glob.glob(pattern), reverse=True)
    return matches[0] if matches else ""


def _rh_run(cli, args, timeout=120):
    """调用 rh CLI；加宽 COLUMNS 避免 Rich 折行破坏 JSON。"""
    env = dict(os.environ)
    env["COLUMNS"] = "10000"
    try:
        proc = subprocess.run([cli] + list(args), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "RunningHub CLI 调用失败：%s" % exc
    data = _extract_json(proc.stdout) or _extract_json(proc.stderr)
    if not isinstance(data, dict):
        detail = (proc.stdout or proc.stderr or "").strip()[:300]
        return None, detail or "rh CLI 输出无法解析"
    if data.get("ok") is False or data.get("status") == "error":
        return None, str(data.get("error") or data.get("message") or "rh CLI 返回失败")[:300]
    return data, ""


def _rh_auth(cli):
    data, error = _rh_run(cli, ["--json", "check"], timeout=60)
    if data is None:
        return {"ok": False, "error": error, "balance": "", "currency": "", "source": ""}
    return {
        "ok": data.get("status") == "ready",
        "error": "" if data.get("status") == "ready" else "rh check 未返回 ready",
        "balance": data.get("balance") or "",
        "currency": data.get("currency") or "",
        "source": data.get("key_source") or "",
    }


def _rh_candidate(endpoint, media_type, meta):
    meta = meta or {}
    params = {str(p.get("key")): p for p in meta.get("params") or []
              if isinstance(p, dict) and p.get("key")}

    def options(*keys):
        values = []
        for key in keys:
            for value in (params.get(key) or {}).get("options") or []:
                text = " ".join(str(value).split())
                if text and text not in values:
                    values.append(text)
        return values

    task = str(meta.get("task") or "").strip()
    name = " ".join(str(meta.get("name_cn") or meta.get("name_en") or "").split())
    if not name:
        name = endpoint.rsplit("/", 1)[-1] or endpoint
    deprecated = ("[deprecated]" in endpoint.lower() or "已下架" in name
                  or "deprecated" in name.lower())
    mode = RH_TASK_TYPES.get(task)
    if not mode:
        has_image = any(
            "image" in key.lower()
            or str(param.get("type") or "").upper().startswith("IMAGE")
            for key, param in params.items())
        mode = ("i2i" if has_image else "t2i") if media_type == "image" \
            else ("i2v" if has_image else "t2v")
    task_label = RH_TASK_LABELS.get(task) or RH_TASK_TYPES.get(task, task)
    label = name if not task_label or task_label in name \
        else "%s · %s" % (name, task_label)
    if len(label) > 72:
        label = label[:71].rstrip() + "…"

    resolutions = options("resolution", "imageSize", "videoSize", "size")
    durations = []
    for value in options("duration", "videoDuration", "seconds"):
        match = re.search(r"\d+", value)
        if match:
            number = int(match.group())
            if number not in durations:
                durations.append(number)
    duration_param = params.get("duration") or params.get("videoDuration") \
        or params.get("seconds") or {}
    if not durations and duration_param.get("min") is not None:
        try:
            low = int(duration_param.get("min"))
            high = int(duration_param.get("max") or low)
            step = int(duration_param.get("step") or 1)
            durations = list(range(low, high + 1, max(1, step)))
        except (TypeError, ValueError):
            durations = []
    ratios = options("aspectRatio", "ratio", "imageRatio")
    duration_default = duration_param.get("default")
    try:
        duration_default = int(float(str(duration_default).rstrip("s")))
    except (TypeError, ValueError):
        duration_default = durations[0] if durations else (5 if media_type == "video" else 0)
    resolution_param = params.get("resolution") or params.get("imageSize") \
        or params.get("videoSize") or {}
    ratio_param = params.get("aspectRatio") or params.get("ratio") or {}
    defaults = {
        "resolution": resolution_param.get("default")
        or (resolutions[0] if resolutions else ""),
        "duration": duration_default,
        "aspect_ratio": ratio_param.get("default")
        or (ratios[0] if ratios else ("16:9" if media_type == "video" else "1:1")),
    }
    image_keys = [key for key, param in params.items()
                  if "image" in key.lower()
                  or str(param.get("type") or "").upper().startswith("IMAGE")]
    max_images = 0
    if image_keys:
        max_images = 10 if any("images" in key.lower() or "urls" in key.lower()
                               for key in image_keys) else 1
    has_video = any("video" in key.lower()
                    or str(param.get("type") or "").upper().startswith("VIDEO")
                    for key, param in params.items())
    has_audio = any("audio" in key.lower()
                    or str(param.get("type") or "").upper().startswith("AUDIO")
                    for key, param in params.items())
    notes = ["RunningHub 全量模型"]
    category = " ".join(str(meta.get("category") or "").split())
    if category:
        notes.append(category)
    if task_label:
        notes.append(task_label)
    notes.append("端点 " + endpoint)
    if deprecated:
        notes.append("已下架，默认不启用")
    return {
        "key": "runninghub:%s" % endpoint,
        "cli_model": endpoint,
        "type": media_type,
        "label": label,
        "generate_types": [mode],
        "resolutions": resolutions,
        "durations": durations,
        "supports_audio": has_audio,
        "max_reference_images": max_images,
        "max_reference_videos": 1 if has_video else 0,
        "max_reference_audios": 1 if has_audio else 0,
        "defaults": defaults,
        "notes": "；".join(notes),
        "enabled": not deprecated,
    }


def probe_runninghub_cli(cli_path=""):
    """只读探测本地 rh CLI：Key/余额 + model list，映射全部模型端点。"""
    cli = resolve_rh_cli(cli_path)
    base = {"installed": bool(cli), "cli": cli, "candidates": [],
            "parser": "runninghub", "help": "", "auth": {"ok": False, "error": ""}}
    if not cli:
        base["error"] = ("未检测到本地 RunningHub CLI（rh）。请先安装，"
                         "并确认终端可执行 rh --version")
        return base
    auth = _rh_auth(cli)
    base["auth"] = auth
    if not auth.get("ok"):
        base["error"] = "RunningHub CLI 未配置有效 API Key，请先执行 rh auth set-key 或设置 RUNNINGHUB_API_KEY"
        return base
    candidates, seen, labels = [], set(), set()
    errors = []
    for media_type in ("image", "video"):
        data, error = _rh_run(cli, ["--json", "model", "list", "--type", media_type])
        if data is None:
            errors.append("%s：%s" % (media_type, error))
            continue
        for item in data.get("endpoints") or []:
            if not isinstance(item, dict):
                continue
            endpoint = str(item.get("endpoint") or "").strip()
            task = str(item.get("task") or "").strip()
            if not endpoint or endpoint in seen or task in RH_SKIP_TASKS:
                continue
            seen.add(endpoint)
            entry = _rh_candidate(endpoint, media_type, item)
            if entry["label"] in labels:
                entry["label"] = "%s（%s）" % (entry["label"], endpoint)
            labels.add(entry["label"])
            candidates.append(entry)
    base["candidates"] = candidates
    base["ok"] = bool(candidates)
    base["error"] = "" if candidates else ("；".join(errors) or "rh CLI 未返回可用模型")
    return base


def smoke_metadata(key):
    """读取模型的 CLI 实时元数据，仅用于映射校验，不触发生成。"""
    model = get_model(key)
    if not model:
        return None, "模型不存在：%s" % key
    platform = str(model.get("platform") or "updream")
    endpoint = str(model.get("cli_model") or key)
    media_type = str(model.get("type") or "video")
    if platform == "runninghub":
        cli = resolve_rh_cli()
        if not cli:
            return None, "未检测到本地 RunningHub CLI（rh）"
        auth = _rh_auth(cli)
        if not auth.get("ok"):
            return None, auth.get("error") or "RunningHub CLI 未配置有效 API Key"
        data, error = _rh_run(cli, ["--json", "model", "info", endpoint], timeout=60)
        if data is None:
            return None, error or "rh model info 调用失败"
        return data, ""
    if platform == "jimeng":
        cli = resolve_jimeng_cli()
        if not cli:
            return None, "未检测到本地即梦 CLI（dreamina-canvas）"
        auth = _jimeng_auth(cli)
        if not auth.get("ok"):
            return None, "即梦 CLI 未登录，请先执行 dreamina-canvas auth login"
        data, error = _jimeng_run(
            cli, ["model", "ls", "--type", media_type, "--format", "json"], timeout=90)
        if data is None:
            return None, error or "即梦 CLI model ls 调用失败"
        for item in (data.get("data") or {}).get("items") or []:
            if isinstance(item, dict) and str(item.get("model") or "") == endpoint:
                return item, ""
        return None, "即梦 CLI 未返回该模型：%s" % endpoint
    if platform == "updream":
        result = probe()
        if not result.get("ok"):
            return None, result.get("error") or "updream model list 调用失败"
        for item in result.get("models") or []:
            if item.get("key") == key or item.get("cli_model") == endpoint:
                return item, ""
        return None, "updream model list 未返回该模型：%s" % endpoint
    return None, "暂不支持该平台的自动映射校验"


# 能力字段 -> CLI 参数候选。CLI 只有 --param 原样透传，没有参数 schema；
# 这里按 model get 声明的能力推导候选，不臆造服务端未声明的参数名。
CAPABILITY_OPERATION_LABELS = {
    "text_to_video": "文生视频",
    "image_to_video": "图生视频",
    "first_last_frame": "首尾帧",
    "reference_to_video": "全能参考",
    "video_edit": "视频编辑",
    "clip_to_video": "视频续写",
}

CAPABILITY_FLAGS = (
    ("supports_sound", "音效"),
    ("supports_audio_url", "音频URL"),
    ("supports_audio_only_ref", "仅音频参考"),
    ("supports_auto_duration", "自动时长"),
    ("supports_enhance_prompt", "提示词增强"),
    ("supports_negative_prompt", "负向提示词"),
    ("supports_cfg_scale", "CFG 强度"),
    ("supports_firstlast", "首尾帧"),
    ("supports_ref_video", "参考视频"),
    ("supports_omni_ref_video", "全能参考视频"),
    ("supports_shot_type", "镜头类型"),
)


def _capability_params(model):
    """按 model get 的能力字段推导 --param 候选（仅用于展示与核对）。"""
    model = model or {}
    rows = []

    def add(param, label, source, kind="text", values=None, default=None, note=""):
        seen = []
        for value in values or []:
            if value is None or isinstance(value, (dict, list)):
                continue
            text = str(value)
            if text and text not in seen:
                seen.append(text)
        rows.append({
            "param": param,
            "label": label,
            "source": source,
            "kind": kind,
            "values": seen,
            "default": "" if default is None else default,
            "note": note,
        })

    add("aspect_ratio", "画面比例", "aspect_ratios", "enum",
        model.get("aspect_ratios"), model.get("default_aspect_ratio"))
    add("resolution", "分辨率", "resolutions", "enum",
        model.get("resolutions"), model.get("default_resolution"))
    durations = model.get("durations") or []
    add("duration", "时长", "durations", "number", durations,
        model.get("default_duration"),
        "取值 -1 表示自动时长" if -1 in durations else "")
    add("generate_type", "生成类型", "generate_types", "enum",
        model.get("generate_types"), "")
    if model.get("modes"):
        add("mode", "生成档位", "modes", "enum",
            model.get("modes"), model.get("default_mode"))
    if model.get("output_formats"):
        add("output_format", "输出格式", "output_formats", "enum",
            model.get("output_formats"), model.get("default_output_format"))
    if model.get("fps_options"):
        add("fps", "帧率", "fps_options", "number",
            model.get("fps_options"), model.get("default_fps") or "")
    if model.get("bitrate_modes"):
        add("bitrate_mode", "码率模式", "bitrate_modes", "enum",
            model.get("bitrate_modes"), model.get("default_bitrate_mode"))
    if model.get("sizes"):
        add("size", "尺寸", "sizes", "enum",
            model.get("sizes"), model.get("default_size"))
    if model.get("supports_prompt_extend") or (
            "default_prompt_extend" in model and "supports_prompt_extend" not in model):
        add("prompt_extend", "提示词增强", "supports_prompt_extend", "bool",
            ["true", "false"], model.get("default_prompt_extend", ""))
    if model.get("supports_negative_prompt"):
        add("negative_prompt", "负向提示词", "supports_negative_prompt", "text")
    if model.get("supports_audio"):
        add("audio", "音频", "supports_audio", "bool",
            ["true", "false"], model.get("default_audio", ""))
    elif model.get("supports_sound"):
        add("sound", "音效", "supports_sound", "bool",
            ["true", "false"], model.get("default_audio", ""),
            "服务端 supports_audio=false、supports_sound=true，参数名需实测")
    if model.get("supports_cfg_scale"):
        add("cfg_scale", "CFG 强度", "supports_cfg_scale", "number")
    add("seed", "种子", "通用参数", "number")
    images = model.get("supports_image_num") or model.get("max_reference_images") or 0
    videos = model.get("max_ref_videos") or 0
    audios = model.get("max_ref_audios") or 0
    if images:
        add("ref_images", "参考图", "supports_image_num", "media_list",
            note="最多 %s 张" % images)
    if videos:
        add("ref_videos", "参考视频", "max_ref_videos", "media_list",
            note="最多 %s 个" % videos)
    if audios:
        add("ref_audios", "参考音频", "max_ref_audios", "media_list",
            note="最多 %s 个" % audios)
    return rows


def capability_facts(model):
    """把 model get 的能力字段整理成一眼能看懂的事实条目。"""
    model = model or {}
    facts = []
    if model.get("max_prompt_length"):
        facts.append("提示词上限 %s 字" % model["max_prompt_length"])
    images = model.get("supports_image_num") or model.get("max_reference_images") or 0
    videos = model.get("max_ref_videos") or 0
    audios = model.get("max_ref_audios") or 0
    if images or videos or audios:
        facts.append("参考上限 图 %s / 视频 %s / 音频 %s" % (images, videos, audios))
    if model.get("max_total_references"):
        facts.append("参考总数上限 %s" % model["max_total_references"])
    operations = [str(op) for op in model.get("operations") or []]
    if operations:
        facts.append("操作 " + " / ".join(
            CAPABILITY_OPERATION_LABELS.get(op, op) for op in operations))
    for name, item in (model.get("operation_constraints") or {}).items():
        if not isinstance(item, dict):
            continue
        parts = []
        for key, label in (("images", "图"), ("videos", "视频"), ("audios", "音频")):
            spec = item.get(key) or {}
            try:
                low = int(spec.get("min") or 0)
                high = int(spec.get("max") or 0)
            except (TypeError, ValueError):
                continue
            if low or high:
                parts.append("%s %s-%s" % (label, low, high))
        combined = item.get("combined_min") or {}
        if combined.get("min"):
            parts.append("合计≥%s" % combined["min"])
        if parts:
            facts.append("%s：%s" % (
                item.get("label") or CAPABILITY_OPERATION_LABELS.get(name, name),
                " · ".join(parts)))
    flags = [label for key, label in CAPABILITY_FLAGS if model.get(key)]
    if flags:
        facts.append("能力 " + " / ".join(flags))
    defaults = []
    for key, label, unit in (("default_aspect_ratio", "比例", ""),
                             ("default_resolution", "分辨率", ""),
                             ("default_duration", "时长", "s"),
                             ("default_mode", "档位", ""),
                             ("default_output_format", "格式", "")):
        value = model.get(key)
        if value not in (None, "", 0):
            defaults.append("%s %s%s" % (label, value, unit))
    if defaults:
        facts.append("默认 " + " · ".join(defaults))
    if model.get("min_tier"):
        facts.append("最低等级 %s" % model["min_tier"])
    return facts


def capability_drift(profile, live):
    """对比注册表与实时能力，返回「转换/导入后可能丢数据」的差异提示。"""
    profile = profile or {}
    live = live or {}
    notes = []

    def names(values):
        return ["自动(-1)" if str(v) == "-1" else str(v) for v in values or []]

    def diff(field, label, key):
        saved = names(profile.get(field))
        server = names(live.get(key))
        if not saved or not server:
            return
        extra = [item for item in server if item not in saved]
        lost = [item for item in saved if item not in server]
        if extra:
            notes.append("%s：服务端多出 %s（注册表未登记）"
                         % (label, " / ".join(extra[:8])))
        if lost:
            notes.append("%s：注册表有 %s，服务端已不返回"
                         % (label, " / ".join(lost[:8])))

    diff("resolutions", "分辨率", "resolutions")
    diff("durations", "时长", "durations")
    diff("generate_types", "生成类型", "generate_types")
    defaults = profile.get("defaults") or {}
    for field, key, label, unit in (("resolution", "default_resolution", "分辨率", ""),
                                    ("aspect_ratio", "default_aspect_ratio", "比例", ""),
                                    ("duration", "default_duration", "时长", "s")):
        saved = defaults.get(field)
        server = live.get(key)
        if saved in (None, "") or server in (None, ""):
            continue
        if str(saved).lower() != str(server).lower():
            notes.append("%s默认：注册表 %s%s → 服务端 %s%s"
                         % (label, saved, unit, server, unit))
    params = profile.get("params") or {}
    if live.get("supports_audio") and not profile.get("supports_audio"):
        notes.append("音频：服务端 supports_audio=true，注册表标记为不支持")
    elif not live.get("supports_audio") and live.get("supports_sound") \
            and "audio" not in params and "sound" not in params:
        notes.append("音效：服务端 supports_sound=true / default_audio=%s，"
                     "注册表没有 audio 或 sound 参数" % live.get("default_audio"))
    modes = names(live.get("modes"))
    if modes and "mode" not in params:
        notes.append("生成档位：服务端支持 %s，注册表没有 mode 参数" % " / ".join(modes))
    formats = names(live.get("output_formats"))
    if formats and "output_format" not in params:
        notes.append("输出格式：服务端支持 %s，注册表没有 output_format 参数"
                     % " / ".join(formats))
    return notes


def probe_model_detail(key, timeout=60):
    """只读探测单个模型：updream model get 的完整能力 + 推导出的参数候选。

    CLI 没有模型参数 schema，能力字段就是服务端下发的全部信息；
    这里原样保留 capabilities，避免注册表裁剪后丢数据。
    """
    profile = get_model(key)
    if not profile:
        return {"ok": False, "error": "模型不存在：%s" % key, "key": key}
    if str(profile.get("platform") or "updream") != "updream":
        return {"ok": False, "error": "能力探测目前只支持 UPdream CLI", "key": key}
    endpoint = str(profile.get("cli_model") or key)
    cli = resolve_cli()
    if not cli:
        return {"ok": False, "error": "未找到 updream CLI（%USERPROFILE%\\bin\\updream.exe）",
                "key": key, "cli_model": endpoint}
    try:
        proc = subprocess.run([cli, "model", "get", endpoint], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": "CLI 调用失败：%s" % exc, "key": key,
                "cli_model": endpoint, "cli": cli}
    data = _extract_json(proc.stdout) or _extract_json(proc.stderr)
    if not isinstance(data, dict) or data.get("ok") is False:
        err = ((data or {}).get("error") or {}).get("message") \
            or (proc.stdout or proc.stderr or "").strip()[:300]
        return {"ok": False, "error": err or "CLI 输出无法解析", "key": key,
                "cli_model": endpoint, "cli": cli}
    live = ((data.get("data") or {}).get("model") or {})
    if not live:
        return {"ok": False, "error": "model get 未返回模型能力", "key": key,
                "cli_model": endpoint, "cli": cli}
    return {
        "ok": True,
        "error": "",
        "key": key,
        "label": profile.get("label") or live.get("label") or key,
        "cli_model": endpoint,
        "cli": cli,
        "capabilities": live,
        "derived": _capability_params(live),
        "facts": capability_facts(live),
        "warnings": capability_drift(profile, live),
    }


def probe(cli_path="", timeout=120):
    """调用 updream model list，返回标准化模型数组（只读探测）。"""
    cli = resolve_cli(cli_path)
    if not cli:
        return {"ok": False, "error": "未找到 updream CLI（%USERPROFILE%\\bin\\updream.exe）",
                "models": [], "cli": ""}
    try:
        proc = subprocess.run([cli, "model", "list"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": "CLI 调用失败：%s" % exc, "models": [], "cli": cli}
    data = _extract_json(proc.stdout) or _extract_json(proc.stderr)
    if not isinstance(data, dict) or data.get("ok") is False:
        err = ((data or {}).get("error") or {}).get("message") or (proc.stderr or "")[:300]
        return {"ok": False, "error": err or "CLI 输出无法解析", "models": [], "cli": cli}
    payload = data.get("data") or {}
    out = []
    normalized_keys = ("value", "label", "generate_types", "resolutions", "durations",
                       "supports_audio", "max_reference_images", "supports_image_num",
                       "max_ref_audios", "max_ref_videos")
    for media_type in ("video", "image"):
        for item in ((payload.get(media_type) or {}).get("models") or []):
            value = item.get("value")
            if not value or str(value).startswith("local:"):
                continue
            out.append({
                "key": value,
                "cli_model": value,
                "type": media_type,
                "label": item.get("label") or value,
                "generate_types": item.get("generate_types") or [],
                "resolutions": item.get("resolutions") or [],
                "durations": item.get("durations") or [],
                "supports_audio": bool(item.get("supports_audio")),
                "max_reference_images": item.get("max_reference_images") or item.get("supports_image_num") or 0,
                "max_reference_audios": item.get("max_ref_audios") or 0,
                "max_reference_videos": item.get("max_ref_videos") or 0,
                # 原样保留服务端能力字段，避免只取 12 个字段导致能力丢失
                "capabilities": {key: val for key, val in item.items()
                                 if key not in normalized_keys},
            })
    return {"ok": True, "error": "", "models": out, "cli": cli}


def merge_probe(probed, registry=None, platform="updream", enabled=False):
    """把探测结果合并进注册表：只新增缺失模型，保留已有配置。"""
    registry = registry or load_registry()
    models = registry.get("models") or []
    by_key = {item.get("key"): item for item in models}
    added = []
    for item in probed or []:
        key = item.get("key")
        if not key or key in by_key:
            continue
        entry = dict(item)
        defaults = dict(entry.get("defaults") or {})
        defaults.setdefault("resolution", (entry.get("resolutions") or ["720p"])[0])
        defaults.setdefault("duration", (entry.get("durations") or [5])[0] or 5)
        defaults.setdefault("aspect_ratio", "16:9")
        entry.update({
            "platform": entry.get("platform") or platform,
            "enabled": entry.get("enabled", enabled),
            "draft": False,
            "resolution_format": entry.get("resolution_format") or "lower",
            "defaults": defaults,
            "params": entry.get("params") or {},
            "notes": entry.get("notes")
                     or "由 updream model list 探测到的候选模型，确认参数后再启用。",
        })
        models.append(entry)
        by_key[key] = entry
        added.append(key)
    saved = save_registry(models)
    return added, saved


def auth_status(cli_path=""):
    cli = resolve_cli(cli_path)
    if not cli:
        return {"ok": False, "cli": "", "error": "未找到 updream CLI"}
    try:
        proc = subprocess.run([cli, "auth", "status"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "cli": cli, "error": str(exc)}
    return {"ok": proc.returncode == 0, "cli": cli,
            "error": "" if proc.returncode == 0 else (proc.stdout or proc.stderr or "").strip()[:300]}
