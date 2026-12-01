"""v2 配置数据模型：默认值、v1 迁移、结构补齐与校验。

仅使用标准库，供 8010 控制台与执行器共用。
"""

import copy
import hashlib
import os
from datetime import datetime

from . import paths

CONFIG_VERSION = 2
RESERVED_PORTS = {"8010"}
PORT_PROTOCOLS = {
    "seedance_async": {"type": "video", "label": "Seedance 异步任务协议",
                       "model": "Seedance 2.5"},
    "openai_images": {"type": "image", "label": "OpenAI Images 协议",
                      "model": "GPT-Image-2"},
}
BACKEND_KINDS = ("local", "cloud", "cli")

# 端口级映射覆盖允许写入的键（与现有 workflow.mapping 语义保持一致）
MAPPING_OVERRIDE_KEYS = frozenset({
    "prompt_node", "prompt_field",
    "negative_prompt_node", "negative_prompt_field",
    "resolution_node", "resolution_field", "resolution_ratio_field",
    "resolution_mp_field", "resolution_mp_map", "default_resolution",
    "ratio_labels", "default_megapixels",
    "dimension_node", "width_field", "height_field",
    "secondary_resolution_node", "secondary_megapixels_ratio",
    "megapixels_node", "megapixels_field", "manual_megapixels",
    "fixed_megapixels", "fixed_short_side",
    "duration_node", "duration_field", "duration_unit",
    "seed_node", "seed_field", "fps",
    "ref_image_nodes", "ref_video_nodes", "ref_audio_nodes",
    "first_frame_node", "last_frame_node", "mask_node", "save_node",
    "variants", "resolution_tiers", "supports_audio",
    "direct_api", "postprocess", "default_params",
    "transforms",
})

# 标准中间层「转换插件」：槽位取值与目标字段类型不一致时，按所选插件自动换算。
TRANSFORM_PLUGINS = [
    {"id": "size_mp", "label": "尺寸→像素", "slots": ["megapixels"],
     "desc": "把 1024x1024 这类尺寸换算成百万像素（1MP=1024×1024）后写入目标字段"},
    {"id": "res_mp", "label": "分辨率→像素", "slots": ["megapixels"],
     "desc": "把 1k/2k/4k 或 480p/720p/1080p 档位换算成百万像素"},
    {"id": "ratio_comfy", "label": "比例→ComfyUI 标签", "slots": ["ratio"],
     "desc": "把 16:9 这类比例转换成 ComfyUI 枚举标签「16:9 (Widescreen)」"},
    {"id": "sec_frames", "label": "秒→帧", "slots": ["duration"],
     "desc": "按工作流 fps（默认 24）把秒数换算成帧数；本地 ComfyUI 时长节点适用，不做 17n+5 对齐"},
]

TRANSFORM_IDS = frozenset(plugin["id"] for plugin in TRANSFORM_PLUGINS)
TRANSFORM_SLOTS = {
    plugin["id"]: frozenset(plugin["slots"]) for plugin in TRANSFORM_PLUGINS
}


def clean_transforms(transforms):
    """清洗标准槽位转换插件：槽位 -> 插件 id，仅保留受支持的组合。"""
    if not isinstance(transforms, dict):
        return {}
    clean = {}
    for slot, plugin in transforms.items():
        slot = str(slot or "").strip()
        plugin = str(plugin or "").strip()
        if not slot or plugin not in TRANSFORM_IDS:
            continue
        if slot not in TRANSFORM_SLOTS[plugin]:
            continue
        clean[slot] = plugin
    return clean


def clean_mapping_override(mapping):
    """清洗端口级 mapping 覆盖；只保留已知键，空值剔除。"""
    if not isinstance(mapping, dict):
        return {}
    clean = {}
    for key, value in mapping.items():
        if key not in MAPPING_OVERRIDE_KEYS or value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        if key in ("ref_image_nodes", "ref_video_nodes", "ref_audio_nodes"):
            if isinstance(value, list):
                clean[key] = [str(item).strip() for item in value if str(item).strip()]
            continue
        if key == "transforms":
            if isinstance(value, dict):
                cleaned = clean_transforms(value)
                if cleaned:
                    clean[key] = cleaned
            continue
        if key in ("postprocess", "default_params", "resolution_mp_map"):
            if isinstance(value, dict):
                clean[key] = copy.deepcopy(value)
            continue
        if key == "resolution_tiers":
            if isinstance(value, (list, dict)):
                clean[key] = copy.deepcopy(value)
            continue
        if key in ("fps", "secondary_megapixels_ratio", "default_megapixels",
                   "fixed_megapixels", "fixed_short_side"):
            try:
                clean[key] = float(value)
            except (TypeError, ValueError):
                continue
            continue
        if key == "variants":
            try:
                clean[key] = int(value)
            except (TypeError, ValueError):
                continue
            continue
        if key in ("direct_api", "manual_megapixels", "supports_audio"):
            clean[key] = bool(value)
            continue
        if key == "duration_unit":
            unit = str(value).lower()
            if unit in ("frames", "seconds"):
                clean[key] = unit
            continue
        clean[key] = str(value)
    return clean


# CLI 端口可映射的标准槽位：除 model / save 这类纯内部槽位外全部开放，
# 由 CLI 的 --param 透传；具体参数是否被模型接受由适配器与重试逻辑兜底。
CLI_MAPPING_SLOTS = frozenset({
    "prompt", "negative_prompt", "reference_images", "reference_videos",
    "reference_audios", "first_frame", "last_frame", "ratio", "duration",
    "resolution", "megapixels", "seed", "fps", "generate_type",
    "audio_capability", "count", "output_format", "keep_original_sound",
    "bitrate_mode", "watermark", "camera_fixed", "return_last_frame",
    "draft", "draft_task_id", "reference_task_type", "prompt_optimize_mode",
    "guidance_scale",
})


def clean_cli_mapping(mapping):
    """清洗 CLI 端口映射：标准槽位 -> CLI 参数名；空字符串表示显式清除。"""
    if not isinstance(mapping, dict):
        return {}
    clean = {}
    for slot, value in mapping.items():
        if slot not in CLI_MAPPING_SLOTS:
            continue
        param = str(value or "").strip()
        if not param:
            clean[slot] = ""
            continue
        if not param[0].isalpha():
            continue
        if not all(char.isalnum() or char in "_.-" for char in param):
            continue
        clean[slot] = param
    return clean


def clean_updream_mapping(mapping):
    """清洗 UPdream 侧映射：标准槽位 -> UPdream 参数名。"""
    if not isinstance(mapping, dict):
        return {}
    clean = {}
    for slot, value in mapping.items():
        slot = str(slot or "").strip()
        param = str(value or "").strip()
        if not slot or not slot[0].isalpha():
            continue
        if not all(char.isalnum() or char in "_." for char in slot):
            continue
        if not param or not param[0].isalpha():
            continue
        if not all(char.isalnum() or char in "_.-" for char in param):
            continue
        clean[slot] = param
    return clean


def clean_ignored_fields(mapping):
    """清洗端口级「已从右栏删除的目标字段」：工作流标识 -> ["nodeId.field", ...]。"""
    if not isinstance(mapping, dict):
        return {}
    clean = {}
    for source, values in mapping.items():
        source = str(source or "").strip()
        if not source or len(source) > 120:
            continue
        if not isinstance(values, list):
            continue
        items = []
        for value in values:
            item = str(value or "").strip()
            if not item or len(item) > 160 or "." not in item:
                continue
            if not all(char.isalnum() or char in "_.:-" for char in item):
                continue
            if item not in items:
                items.append(item)
            if len(items) >= 500:
                break
        clean[source] = items
    return clean


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha1(text):
    return hashlib.sha1(str(text).encode("utf-8")).hexdigest()


def _workflow_ids(workflows):
    return {w.get("id") for w in (workflows or []) if w.get("id")}


def _pick_workflow(workflows, preferred, wf_type, backend):
    by_id = {w.get("id"): w for w in (workflows or [])}
    wf = by_id.get(preferred)
    if wf and wf.get("type", "video") == wf_type and wf.get("backend") == backend:
        return preferred
    for cand in workflows or []:
        if cand.get("type", "video") == wf_type and cand.get("backend") == backend:
            return cand.get("id")
    return ""


# 端口默认定义：本地/云端两条默认工作流都先填好，切换勾选即可用。
DEFAULT_PORT_DEFS = (
    {
        "id": "8000", "label": "视频 · 云端", "protocol": "seedance_async", "type": "video",
        "preferred": "runninghub_speed_h3_v2", "local_preferred": "comfyui_local_h3_v2",
        "scope": "cloud", "media": "video",
    },
    {
        "id": "8002", "label": "图片 · 云端", "protocol": "openai_images", "type": "image",
        "preferred": "runninghub_gptimage2_lowcost", "local_preferred": "comfyui_local_ph3_image",
        "scope": "cloud", "media": "image",
    },
    {
        "id": "8004", "label": "图片 · 本地", "protocol": "openai_images", "type": "image",
        "preferred": "comfyui_local_ph3_image", "local_preferred": "comfyui_local_ph3_image",
        "scope": "local", "media": "image",
    },
    {
        "id": "8006", "label": "视频 · 本地", "protocol": "seedance_async", "type": "video",
        "preferred": "comfyui_local_h3_v2", "local_preferred": "comfyui_local_h3_v2",
        "scope": "local", "media": "video",
    },
)


def _legacy_scope_enabled(settings, scope):
    key = {"cloud": "prompt_enhancer_cloud", "local": "prompt_enhancer_local",
           "image": "prompt_enhancer_image"}.get(scope)
    cfg = settings.get(key) or {}
    return bool(cfg.get("enabled"))


def build_default_port(defn, workflows, settings):
    wf_type = defn["type"]
    local_id = _pick_workflow(workflows, defn.get("local_preferred"), wf_type, "comfyui")
    cloud_id = _pick_workflow(workflows, defn.get("preferred"), wf_type, "runninghub")
    legacy_pinned = (settings.get("port_workflows") or {}).get(defn["id"])
    scope = defn["scope"]
    if legacy_pinned and legacy_pinned in _workflow_ids(workflows):
        wf = next(w for w in workflows if w.get("id") == legacy_pinned)
        backend = wf.get("backend")
        if backend == "comfyui":
            scope = "local"
            local_id = legacy_pinned
        elif backend == "runninghub":
            scope = "cloud"
            cloud_id = legacy_pinned

    long_cfg = settings.get("long_video") or {}
    force_all = bool(long_cfg.get("force_all"))
    enhancer_scope = "image" if wf_type == "image" else scope
    interp_tpl = "rtx_2x" if wf_type == "video" else "off"
    return {
        "id": defn["id"],
        "label": defn["label"],
        "enabled": True,
        "type": wf_type,
        "protocol": defn["protocol"],
        "backends": {
            "local": scope == "local",
            "cloud": scope == "cloud",
            "cli": False,
            "local_concurrency": 1,
        },
        "default_workflow": {
            "local": local_id,
            "cloud": cloud_id,
        },
        "cli_model": {"type": wf_type, "model": ""},
        "enhancer": {
            "enabled": _legacy_scope_enabled(settings, enhancer_scope),
            "template": "image_default" if wf_type == "image" else "video_default_zh",
        },
        "upscale": {"template": "rtx" if wf_type == "video" else "off"},
        "interp": {"template": interp_tpl},
        "long_video": {
            "enabled": bool(long_cfg.get("enabled")) and wf_type == "video",
            "mode": "force" if force_all else "keyword",
            "keyword": "长视频：",
            "template": "long_video_default",
            "max_total_seconds": long_cfg.get("max_total_seconds", 90),
        },
        "updream_client": {
            "api_base": "http://127.0.0.1:%s" % defn["id"],
            "model_name": "",
            "api_key": "",
            "endpoint_id": "",
            "notes": "",
        },
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }


def build_default_ports(workflows, settings):
    return [build_default_port(defn, workflows, settings) for defn in DEFAULT_PORT_DEFS]


def build_empty_config(settings=None):
    """首次运行（没有 workflows.json）时使用的空白配置：0 端口、0 工作流、未完成初始化。"""
    settings = settings or {}
    return {
        "version": CONFIG_VERSION,
        "settings": {},
        "workflows": [],
        "base": build_base(settings),
        "ports": [],
        "templates": build_default_templates(settings),
        "registry": {},
        "migration": {},
    }


def _upscale_params(settings):
    policy = settings.get("output_policy") or {}
    return copy.deepcopy(
        policy.get("upscale_params")
        or settings.get("local_upscale_params")
        or {}
    )


def _cloud_upscale_ids(settings):
    return copy.deepcopy((settings.get("cloud_upscale") or {}).get("workflow_ids") or {})


def build_default_templates(settings):
    cloud_ids = _cloud_upscale_ids(settings)
    params = _upscale_params(settings)
    rtx = params.get("rtx") or {}
    prompt_templates = [
        {"id": "video_default_zh", "name": "中文提示词 · 默认", "media": "video",
         "file": "prompt_rules_video.md", "builtin": True},
        {"id": "video_default_en", "name": "英文提示词 · 默认", "media": "video",
         "file": "prompt_rules_video_en.md", "builtin": True},
        {"id": "image_default", "name": "图片提示词 · 默认", "media": "image",
         "file": "prompt_rules_image.md", "builtin": True},
    ]
    upscale_templates = [{"id": "off", "name": "不处理", "media": "both", "builtin": True}]
    template_names = {"rtx": "RTX 2x", "seedvr2": "SeedVR2", "relayvsr": "RelayVSR"}
    for engine, engine_params in params.items():
        upscale_templates.append({
            "id": engine,
            "name": template_names.get(engine, engine),
            "media": "video",
            "builtin": True,
            "local": {"engine": engine, "params": copy.deepcopy(engine_params)},
            "cloud": {
                "engine": engine,
                "workflow_ids": {
                    k: v for k, v in cloud_ids.items()
                    if k.startswith(engine)
                },
            },
        })
    interp_templates = [
        {"id": "off", "name": "不插帧", "media": "both", "builtin": True},
        {
            "id": "rtx_2x", "name": "RTX 2x 插帧", "media": "video", "builtin": True,
            "params": {
                "multiplier": rtx.get("multiplier", 2),
                "interp_mode": rtx.get("interp_mode", "MEDIUM"),
                "interp_encoding": rtx.get("interp_encoding", "8-bit RGB"),
                "automatic_shot_change_detection": rtx.get(
                    "automatic_shot_change_detection", True),
            },
        },
    ]
    long_video_templates = [{
        "id": "long_video_default", "name": "长视频拆段 · 默认", "media": "video",
        "file": "prompt_rules_longvideo.md", "builtin": True,
    }]
    return {
        "prompt": prompt_templates,
        "upscale": upscale_templates,
        "interp": interp_templates,
        "long_video": long_video_templates,
    }


def _mapping_max_slots(mapping, key):
    direct = mapping.get(key) or []
    if isinstance(direct, list):
        return len(direct)
    return 0


def workflow_capabilities(wf):
    mapping = wf.get("mapping") or {}
    max_images = _mapping_max_slots(mapping, "ref_image_nodes")
    max_audios = _mapping_max_slots(mapping, "ref_audio_nodes")
    max_videos = _mapping_max_slots(mapping, "ref_video_nodes")
    for variant in (wf.get("variants") or {}).values():
        vm = (variant or {}).get("mapping") or {}
        max_images = max(max_images, _mapping_max_slots(vm, "ref_image_nodes"))
        max_audios = max(max_audios, _mapping_max_slots(vm, "ref_audio_nodes"))
        max_videos = max(max_videos, _mapping_max_slots(vm, "ref_video_nodes"))
    max_mp = wf.get("max_megapixels")
    if max_mp is None:
        max_mp = ((wf.get("variants") or {}).get("t2i") or {}).get("max_megapixels")
    return {
        "max_images": max_images,
        "max_audios": max_audios,
        "max_videos": max_videos,
        "max_megapixels": max_mp,
        "long_video": (wf.get("type", "video") == "video"),
        "prompt": bool(mapping.get("prompt_node") or (
            (wf.get("variants") or {}).get("edit") or {}).get("mapping", {}).get("prompt_node")),
        "resolution": bool(mapping.get("resolution_node") or mapping.get("resolution_ratio_field")
                           or mapping.get("dimension_node")),
        "duration": bool(mapping.get("duration_node")),
        "seed": bool(mapping.get("seed_node")),
        "edit": bool(wf.get("variants", {}).get("edit")),
    }


def workflow_registry_entry(wf):
    backend = wf.get("backend", "runninghub")
    cloud_enabled = backend == "runninghub"
    local_enabled = backend == "comfyui"
    return {
        "uid": "wf_" + _sha1(wf.get("id", ""))[:10],
        "source": backend,
        "archived": False,
        "status": "published",
        "tags": [],
        "capabilities": workflow_capabilities(wf),
        "backends": {
            "local": {
                "enabled": local_enabled,
                "validation": {"static": "untested", "live": "untested"},
            },
            "cloud": {
                "enabled": cloud_enabled,
                "runninghub_workflow_id": wf.get("workflow_id", ""),
                "endpoint_type": wf.get("endpoint_type", "workflow"),
                "instance_type": wf.get("instance_type", "default"),
                "api_key_ref": "default",
            },
            "cli": {"enabled": backend == "updream_cli"},
        },
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }


def build_base(settings):
    lm = settings.get("prompt_enhancer_lmstudio") or {}
    cloud = settings.get("prompt_enhancer_cloud") or {}
    portable = bool(settings.get("portable_isolated"))
    return {
        "comfyui": {
            "url": settings.get("comfyui_url") or "http://127.0.0.1:8188",
            "dir": settings.get("comfyui_dir") or "",
            "wait": settings.get("comfyui_wait", 900),
            "host": settings.get("comfyui_host") or "127.0.0.1",
            "port": settings.get("comfyui_port", 8188),
        },
        "llm": {
            "engine": "lmstudio",
            "base_url": lm.get("base_url") or "http://127.0.0.1:1234/v1",
            "api_key": lm.get("api_key") or "",
            "model": lm.get("model") or "",
            "temperature": lm.get("temperature", 0.7),
            "max_tokens": lm.get("max_tokens", 8000),
            "timeout": lm.get("timeout", 300),
            "search": {"enabled": False, "provider": "", "api_key": ""},
        },
        "runninghub": {
            "base_url": settings.get("runninghub_url") or "https://www.runninghub.cn",
            "api_key": "",
            # 初始化包隔离模式：不读取本机环境变量或用户目录下的 keys.json
            "api_key_env": "" if portable else cloud.get(
                "api_key_env", "RUNNINGHUB_ENTERPRISE_KEY"),
            "keys_file": "" if portable else cloud.get(
                "keys_file", "~/.runninghub/keys.json"),
            "keys_name": "" if portable else cloud.get(
                "keys_name", "enterprise"),
        },
    }


def migrate_v1_to_v2(data):
    """在保留全部旧键的前提下补齐 v2 结构。"""
    settings = data.get("settings") or {}
    workflows = data.get("workflows") or []
    data["version"] = CONFIG_VERSION
    data["base"] = build_base(settings)
    data["ports"] = build_default_ports(workflows, settings)
    data["templates"] = build_default_templates(settings)
    data["registry"] = {
        wf["id"]: workflow_registry_entry(wf) for wf in workflows if wf.get("id")
    }
    data["migration"] = {
        "from": 1,
        "to": CONFIG_VERSION,
        "v1_backup": paths.relative(paths.CONFIG_BACKUP_V1),
        "migrated_at": now_iso(),
    }
    return data


def _merge_missing(target, defaults):
    changed = False
    for key, value in defaults.items():
        if key not in target:
            target[key] = copy.deepcopy(value)
            changed = True
        elif isinstance(value, dict) and isinstance(target.get(key), dict):
            if _merge_missing(target[key], value):
                changed = True
    return changed


def _normalize_port(port, workflows):
    """补齐单个端口缺失的字段，但不改用户已有选择。"""
    changed = False
    wf_type = port.get("type") or PORT_PROTOCOLS.get(
        port.get("protocol"), {}).get("type") or "video"
    defaults = {
        "label": "端口 %s" % port.get("id", ""),
        "enabled": True,
        "type": wf_type,
        "protocol": "seedance_async" if wf_type == "video" else "openai_images",
        "backends": {"local": False, "cloud": False, "cli": False, "local_concurrency": 1},
        "default_workflow": {"local": "", "cloud": "", "cli": ""},
        "cli_model": {"type": wf_type, "model": ""},
        "enhancer": {"enabled": False,
                     "template": "image_default" if wf_type == "image" else "video_default_zh"},
        "upscale": {"template": "off", "backend": ""},
        "interp": {"template": "off", "backend": ""},
        "long_video": {"enabled": False, "mode": "keyword", "keyword": "长视频：",
                       "template": "long_video_default", "max_total_seconds": 90},
        "updream_client": {"api_base": "http://127.0.0.1:%s" % port.get("id", ""),
                           "model_name": "", "api_key": "", "endpoint_id": "", "notes": ""},
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    if _merge_missing(port, defaults):
        changed = True
    # 超分/插帧执行后端只允许 云端 / 本地 / 空（跟随任务后端）；非法值清空
    for section in ("upscale", "interp"):
        target = port.get(section)
        if isinstance(target, dict) and target.get("backend") not in ("local", "cloud", ""):
            target["backend"] = ""
            changed = True
    return changed


def ensure_v2_sections(data):
    """幂等补齐 v2 段落；返回是否有改动。"""
    changed = False
    settings = data.get("settings") or {}
    workflows = data.get("workflows") or []
    if int(data.get("version") or 1) < CONFIG_VERSION:
        migrate_v1_to_v2(data)
        return True
    if not isinstance(data.get("base"), dict):
        data["base"] = build_base(settings)
        changed = True
    else:
        if _merge_missing(data["base"], build_base(settings)):
            changed = True
    if not isinstance(data.get("ports"), list):
        data["ports"] = build_default_ports(workflows, settings)
        changed = True
    else:
        for port in data["ports"]:
            if _normalize_port(port, workflows):
                changed = True
    if not isinstance(data.get("templates"), dict):
        data["templates"] = build_default_templates(settings)
        changed = True
    else:
        defaults = build_default_templates(settings)
        for kind, items in defaults.items():
            if not isinstance(data["templates"].get(kind), list):
                data["templates"][kind] = items
                changed = True
    if not isinstance(data.get("registry"), dict):
        data["registry"] = {}
        changed = True
    for wf in workflows:
        wid = wf.get("id")
        if not wid:
            continue
        if wid not in data["registry"]:
            data["registry"][wid] = workflow_registry_entry(wf)
            changed = True
        else:
            if _merge_missing(data["registry"][wid], workflow_registry_entry(wf)):
                changed = True
    if "migration" not in data:
        data["migration"] = {
            "from": 1, "to": CONFIG_VERSION,
            "v1_backup": paths.relative(paths.CONFIG_BACKUP_V1),
            "migrated_at": now_iso(),
        }
        changed = True
    if data.get("version") != CONFIG_VERSION:
        data["version"] = CONFIG_VERSION
        changed = True
    return changed


def validate_config(data, base_dir=None):
    """返回问题列表；错误不阻止控制台打开，只提示修复方向。"""
    base_dir = base_dir or paths.BASE_DIR
    issues = []

    def add(level, code, message, target=""):
        issues.append({"level": level, "code": code, "message": message, "target": target})

    workflows = data.get("workflows") or []
    seen = set()
    for wf in workflows:
        wid = wf.get("id")
        if not wid:
            add("error", "E_WF_ID", "工作流缺少 id", wf.get("name", ""))
            continue
        if wid in seen:
            add("error", "E_WF_DUP", "工作流 id 重复：%s" % wid, wid)
        seen.add(wid)
        if wf.get("backend") == "comfyui":
            wf_file = wf.get("workflow_file")
            if wf_file and not os.path.exists(paths.resolve(wf_file)):
                add("error", "E_WF_FILE", "工作流 JSON 不存在：%s" % wf_file, wid)
            if not wf.get("mapping") and not wf.get("variants"):
                add("warning", "E_WF_MAPPING", "ComfyUI 工作流没有 mapping，无法接收参数", wid)
        if wf.get("backend") == "runninghub":
            if not wf.get("workflow_id") and wf.get("endpoint_type") != "magi2":
                add("warning", "E_RH_ID", "RunningHub 工作流缺少 workflow_id", wid)

    ports = data.get("ports") or []
    port_ids = set()
    for port in ports:
        pid = str(port.get("id") or "")
        if not pid:
            add("error", "E_PORT_ID", "端口缺少 id")
            continue
        if pid in port_ids:
            add("error", "E_PORT_DUP", "端口重复：%s" % pid, pid)
        port_ids.add(pid)
        try:
            port_num = int(pid)
            if port_num < 1024 or port_num > 65535:
                add("error", "E_PORT_RANGE", "端口号超出范围：%s" % pid, pid)
        except ValueError:
            add("error", "E_PORT_RANGE", "端口号不是数字：%s" % pid, pid)
        if pid in RESERVED_PORTS:
            add("error", "E_PORT_RESERVED", "端口 %s 保留给控制台" % pid, pid)
        protocol = port.get("protocol")
        if protocol not in PORT_PROTOCOLS:
            add("warning", "E_PORT_PROTO", "未知协议：%s" % protocol, pid)
        backends = port.get("backends") or {}
        if not any(bool(backends.get(k)) for k in BACKEND_KINDS):
            add("warning", "E_PORT_BACKEND", "端口未勾选任何执行后端", pid)
        defaults = port.get("default_workflow") or {}
        for kind in ("local", "cloud"):
            if not backends.get(kind):
                continue
            wid = defaults.get(kind)
            if not wid:
                add("error", "E_PORT_WF", "端口 %s 勾选了 %s 但未选择工作流" % (pid, kind), pid)
            elif wid not in seen:
                add("error", "E_PORT_WF_MISSING", "端口 %s 引用的工作流不存在：%s" % (pid, wid), pid)
            elif kind == "cloud":
                wf = next((w for w in workflows if w.get("id") == wid), {})
                if wf.get("backend") != "runninghub":
                    add("warning", "E_PORT_CLOUD_SRC",
                        "端口 %s 的云端工作流不是 RunningHub 来源：%s" % (pid, wid), pid)
        tpl_refs = (
            (port.get("enhancer") or {}).get("template"),
            (port.get("upscale") or {}).get("template"),
            (port.get("interp") or {}).get("template"),
            (port.get("long_video") or {}).get("template"),
        )
        tpl_ids = {
            "prompt": {t.get("id") for t in (data.get("templates") or {}).get("prompt", [])},
            "upscale": {t.get("id") for t in (data.get("templates") or {}).get("upscale", [])},
            "interp": {t.get("id") for t in (data.get("templates") or {}).get("interp", [])},
            "long_video": {t.get("id") for t in (data.get("templates") or {}).get("long_video", [])},
        }
        kinds = ("prompt", "upscale", "interp", "long_video")
        for kind, ref in zip(kinds, tpl_refs):
            if ref and ref not in tpl_ids[kind]:
                add("warning", "E_TPL_REF", "端口 %s 引用的%s模板不存在：%s" % (pid, kind, ref), pid)
        lv = port.get("long_video") or {}
        if lv.get("enabled") and lv.get("mode") == "keyword" and not lv.get("keyword"):
            add("warning", "E_LV_KEYWORD", "端口 %s 长视频关键词为空" % pid, pid)

    base = data.get("base") or {}
    if not (base.get("comfyui") or {}).get("url"):
        add("warning", "E_BASE_COMFY", "未配置 ComfyUI 地址")
    if not (base.get("llm") or {}).get("base_url"):
        add("warning", "E_BASE_LLM", "未配置 LLM 地址")
    if not ((base.get("runninghub") or {}).get("api_key")
            or (base.get("runninghub") or {}).get("api_key_env")):
        add("warning", "E_BASE_RH_KEY", "RunningHub 未配置 API Key（云端工作流将不可用）")
    return issues
