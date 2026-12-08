"""内置 ComfyUI 工作流的质量 / 速度调节定义。

只调整采样、缓存与调度相关节点，不触碰 UPdream 传入的分辨率、比例、
时长与种子槽位；调节值按工作流保存在 registry.<id>.tuning，提交时注入。
"""

from copy import deepcopy

DEFAULT_LEVEL = 3
LEVEL_COUNT = 5

_STANDARD_SCHEDULERS = ["simple", "normal", "beta", "karras", "exponential"]
_SAMPLERS = ["res_multistep", "euler", "uni_pc", "dpmpp_2m"]

SCHEMAS = {
    "comfyui_local_h3_v2": {
        "title": "质量 / 速度",
        "note": "滑条只调整采样步数、采样器、调度器与 EasyCache 缓存，"
                "不改 UPdream 的分辨率、比例和时长。",
        "levels": [
            {"label": "极速", "hint": "12 步 + 强缓存", "values": {"steps": 12, "easycache": 0.35}},
            {"label": "偏快", "hint": "18 步 + 中缓存", "values": {"steps": 18, "easycache": 0.28}},
            {"label": "平衡", "hint": "25 步 + 轻缓存（默认）", "values": {"steps": 25, "easycache": 0.2}},
            {"label": "偏质量", "hint": "32 步 + 弱缓存", "values": {"steps": 32, "easycache": 0.1}},
            {"label": "最佳", "hint": "40 步，关闭 EasyCache", "values": {"steps": 40, "easycache": 0}},
        ],
        "defaults": {
            "steps": 25, "sampler": "res_multistep", "scheduler": "simple",
            "easycache": 0.2,
        },
        "fields": [
            {"key": "steps", "label": "采样步数", "node": "124", "input": "steps",
             "type": "number", "integer": True, "min": 4, "max": 60,
             "help": "步数越高细节越多，耗时近似线性增加。"},
            {"key": "sampler", "label": "采样器", "node": "123", "input": "sampler_name",
             "type": "select", "options": _SAMPLERS,
             "help": "res_multistep 更适合 H3；euler 更快，uni_pc 更平滑。"},
            {"key": "scheduler", "label": "调度器", "node": "124", "input": "scheduler",
             "type": "select", "options": _STANDARD_SCHEDULERS,
             "help": "simple 最稳；karras / beta 在高步数下细节更好。"},
            {"key": "easycache", "label": "EasyCache 阈值（0=关闭）",
             "node": "136", "input": "reuse_threshold",
             "type": "number", "min": 0, "max": 1, "step": 0.01,
             "help": "缓存复用阈值：越大越快，但细节损失越明显。"},
        ],
    },
    "comfyui_local_h3_ultrafast4v80": {
        "title": "质量 / 速度",
        "note": "滑条主要调整步数；进阶参数可动采样器、Sigma Shift 与 "
                "Spectrum 真实预热/收尾步数。不改分辨率、比例和时长。",
        "levels": [
            {"label": "极速", "hint": "3 步（最快）", "values": {"steps": 3}},
            {"label": "偏快", "hint": "4 步", "values": {"steps": 4}},
            {"label": "平衡", "hint": "5 步（默认）", "values": {"steps": 5}},
            {"label": "偏质量", "hint": "6 步", "values": {"steps": 6}},
            {"label": "最佳", "hint": "8 步", "values": {"steps": 8}},
        ],
        "defaults": {
            "steps": 5, "sampler": "euler", "scheduler": "simple",
            "shift_video": 12, "shift_audio": 3,
            "spectrum_warmup": 1, "spectrum_tail": 1,
        },
        "fields": [
            {"key": "steps", "label": "采样步数", "node": "5485", "input": "steps",
             "type": "number", "integer": True, "min": 2, "max": 20,
             "help": "UltraFast v80 默认 5 步；3 步最快，8 步细节更稳。"},
            {"key": "sampler", "label": "采样器", "node": "5477", "input": "sampler_name",
             "type": "select", "options": _SAMPLERS,
             "help": "euler 是蒸馏 LoRA 的推荐值。"},
            {"key": "scheduler", "label": "调度器", "node": "5485", "input": "scheduler",
             "type": "select", "options": _STANDARD_SCHEDULERS,
             "help": "simple 最稳。"},
            {"key": "shift_video", "label": "Sigma Shift（视频）",
             "node": "5476", "input": "shift_video",
             "type": "number", "min": 1, "max": 30, "step": 0.5,
             "help": "越大越偏运动，越小越偏静态细节；默认 12。"},
            {"key": "shift_audio", "label": "Sigma Shift（音频）",
             "node": "5476", "input": "shift_audio",
             "type": "number", "min": 1, "max": 10, "step": 0.5,
             "help": "默认 3，一般不需要改。"},
            {"key": "spectrum_warmup", "label": "Spectrum 真实预热步数",
             "node": "5496", "input": "warmup_steps",
             "type": "number", "integer": True, "min": 0, "max": 8,
             "help": "前段真实计算步数，越大越稳但越慢。"},
            {"key": "spectrum_tail", "label": "Spectrum 真实收尾步数",
             "node": "5496", "input": "tail_actual_steps",
             "type": "number", "integer": True, "min": 0, "max": 8,
             "help": "末段真实计算步数，越大收尾越稳。"},
        ],
    },
}


def schema(workflow_id):
    """返回某工作流的调节定义副本；没有定义时返回 None。"""
    return deepcopy(SCHEMAS.get(str(workflow_id or "")))


def sanitize(workflow_id, values):
    """按 schema 清洗用户提交的字段值，非法项直接丢弃。"""
    schema_def = SCHEMAS.get(str(workflow_id or ""))
    if not schema_def or not isinstance(values, dict):
        return {}
    clean = {}
    for field in schema_def.get("fields") or []:
        key = field.get("key")
        if key not in values:
            continue
        value = values.get(key)
        field_type = field.get("type")
        if field_type == "number":
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if field.get("min") is not None:
                number = max(float(field["min"]), number)
            if field.get("max") is not None:
                number = min(float(field["max"]), number)
            if field.get("integer"):
                clean[key] = int(round(number))
            else:
                clean[key] = int(round(number)) if number.is_integer() else round(number, 3)
        elif field_type == "select":
            text = str(value)
            if text in (field.get("options") or []):
                clean[key] = text
    return clean


def level_values(workflow_id, level):
    """取第 N 档滑条的推荐值（1..5）。"""
    schema_def = SCHEMAS.get(str(workflow_id or ""))
    if not schema_def:
        return {}
    levels = schema_def.get("levels") or []
    try:
        index = int(level) - 1
    except (TypeError, ValueError):
        index = DEFAULT_LEVEL - 1
    if index < 0 or index >= len(levels):
        index = min(max(index, 0), max(0, len(levels) - 1))
    return deepcopy(levels[index].get("values") or {}) if levels else {}


def apply_tuning(workflow_json, workflow_id, settings):
    """把已保存的调节值写入 ComfyUI API 工作流节点。"""
    schema_def = SCHEMAS.get(str(workflow_id or ""))
    if not schema_def or not isinstance(workflow_json, dict):
        return workflow_json
    values = (settings or {}).get("values") if isinstance(settings, dict) else {}
    if not isinstance(values, dict):
        return workflow_json
    for field in schema_def.get("fields") or []:
        key = field.get("key")
        if key not in values:
            continue
        node = workflow_json.get(str(field.get("node") or ""))
        if not isinstance(node, dict):
            continue
        node.setdefault("inputs", {})[field.get("input") or "value"] = values[key]
    return workflow_json
