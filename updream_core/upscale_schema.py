"""超分模型参数定义：供 8010 设置页动态渲染表单，并在保存时做范围收敛。"""

import copy

# 每个模型的能力与参数选项；字段类型：bool / number / select / text
MODELS = [
    {
        "id": "rtx",
        "label": "RTX 超分 / 补帧",
        "media": "video",
        "note": "可同时勾选超分与补帧；先超分、后补帧，帧率按倍率同步。",
        "fields": [
            {"key": "sr", "label": "启用超分", "type": "bool", "default": True},
            {"key": "interp", "label": "启用补帧", "type": "bool", "default": True},
            {"key": "generation_type", "label": "生成类型", "type": "select",
             "options": ["frame rate multiplier", "frame rate"], "default": "frame rate multiplier"},
            {"key": "multiplier", "label": "帧率倍率", "type": "number", "min": 2, "max": 16, "step": 1, "default": 2},
            {"key": "timestep", "label": "补帧强度", "type": "number", "min": 0.01, "max": 0.99, "step": 0.01, "default": 0.5},
            {"key": "interp_mode", "label": "补帧质量", "type": "select",
             "options": ["FAST", "MEDIUM", "SLOW"], "default": "MEDIUM"},
            {"key": "automatic_shot_change_detection", "label": "自动识别镜头切换", "type": "bool", "default": True},
            {"key": "shot_change", "label": "允许跨镜头补帧", "type": "bool", "default": False},
            {"key": "interp_encoding", "label": "补帧编码", "type": "select",
             "options": ["8-bit RGB", "10-bit RGB", "10-bit YUV420"], "default": "8-bit RGB"},
            {"key": "resize_type", "label": "缩放方式", "type": "select",
             "options": ["scale by multiplier", "scale to size", "scale"], "default": "scale by multiplier"},
            {"key": "scale", "label": "缩放倍数", "type": "number", "min": 1, "max": 4, "step": 0.05, "default": 1.5},
            {"key": "width", "label": "目标宽（scale to size）", "type": "number", "min": 64, "max": 8192, "step": 8, "default": 1920},
            {"key": "height", "label": "目标高（scale to size）", "type": "number", "min": 64, "max": 8192, "step": 8, "default": 1080},
            {"key": "quality", "label": "超分模型档位", "type": "select",
             "options": ["LOW", "MEDIUM", "HIGH", "ULTRA"], "default": "ULTRA"},
            {"key": "strength", "label": "超分强度", "type": "number", "min": 0, "max": 1, "step": 0.01, "default": 1.0},
            {"key": "sr_encoding", "label": "超分编码", "type": "select",
             "options": ["8-bit RGB", "10-bit RGB", "10-bit YUV420"], "default": "8-bit RGB"},
        ],
    },
    {
        "id": "seedvr2",
        "label": "SeedVR2",
        "media": "video",
        "note": "扩散式视频超分；3B 更快，7B 细节更好。",
        "fields": [
            {"key": "model", "label": "模型", "type": "select", "options": ["3b", "7b"], "default": "7b"},
            {"key": "scale", "label": "放大倍数", "type": "number", "min": 1, "max": 4, "step": 0.05, "default": 2.0},
            {"key": "color_correction", "label": "颜色校正", "type": "select",
             "options": ["lab", "none"], "default": "lab"},
            {"key": "temporal_overlap", "label": "时序重叠帧", "type": "number", "min": 0, "max": 16384, "step": 1, "default": 6},
            {"key": "chunking_mode", "label": "分块模式", "type": "select",
             "options": ["auto", "fixed"], "default": "auto"},
            {"key": "frames_per_chunk", "label": "每块帧数", "type": "number", "min": 1, "max": 16384, "step": 1, "default": 49},
        ],
    },
    {
        "id": "relayvsr",
        "label": "RelayVSR",
        "media": "video",
        "note": "扩散式视频超分，variant 决定输出倍率。",
        "fields": [
            {"key": "variant", "label": "倍率", "type": "select", "options": ["2x", "4x"], "default": "2x"},
            {"key": "detail", "label": "细节强度", "type": "number", "min": 0, "max": 1, "step": 0.01, "default": 1.0},
        ],
    },
]

MODEL_MAP = {m["id"]: m for m in MODELS}

# 默认参数与旧版 settings.output_policy.upscale_params 保持一致
DEFAULTS = {
    "rtx": {
        "interp": True, "sr": True, "generation_type": "frame rate multiplier",
        "multiplier": 2, "timestep": 0.5, "interp_mode": "MEDIUM",
        "automatic_shot_change_detection": True, "shot_change": False,
        "interp_encoding": "8-bit RGB", "resize_type": "scale by multiplier",
        "scale": 1.5, "width": 1920, "height": 1080, "quality": "ULTRA",
        "strength": 1.0, "sr_encoding": "8-bit RGB",
    },
    "seedvr2": {
        "model": "7b", "scale": 2.0, "color_correction": "lab",
        "temporal_overlap": 6, "chunking_mode": "auto", "frames_per_chunk": 49,
    },
    "relayvsr": {"variant": "2x", "detail": 1.0},
}

# 旧版 webui 的超分云端工作流 ID（RunningHub）
CLOUD_DEFAULTS = {
    "rtx_sr": "2125809405848543233",
    "rtx_interp": "2125807912625983490",
    "rtx_sr_interp": "2125808450830684161",
    "seedvr2": "2125811076163002369",
    "relayvsr": "2125807146414731265",
}


def model_list():
    rows = []
    for model in MODELS:
        item = copy.deepcopy(model)
        item["defaults"] = copy.deepcopy(DEFAULTS.get(model["id"], {}))
        rows.append(item)
    return rows


def _number(value, field):
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = float(field.get("default", 0))
    lo = field.get("min")
    hi = field.get("max")
    if lo is not None:
        number = max(lo, number)
    if hi is not None:
        number = min(hi, number)
    step = field.get("step")
    if field.get("type") == "number" and float(step or 0).is_integer() and float(lo or 0).is_integer():
        return int(round(number))
    digits = 2 if (step or 0.01) < 0.1 else 1
    return round(number, digits)


def sanitize(model_id, raw):
    """按模型定义校验并补齐参数，未知字段丢弃。"""
    model = MODEL_MAP.get(model_id)
    if not model:
        return {}
    raw = raw or {}
    base = copy.deepcopy(DEFAULTS.get(model_id, {}))
    for field in model["fields"]:
        key = field["key"]
        if key not in raw:
            continue
        value = raw.get(key)
        kind = field.get("type")
        if kind == "bool":
            base[key] = bool(value)
        elif kind == "number":
            base[key] = _number(value, field)
        elif kind == "select":
            options = field.get("options") or []
            base[key] = value if value in options else field.get("default")
        else:
            base[key] = str(value)
    return base
