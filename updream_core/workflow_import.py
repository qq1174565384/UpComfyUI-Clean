"""ComfyUI 工作流导入：解析、分类、映射建议、静态与实跑校验。

只使用标准库；LLM 只给映射建议，发布门槛仍是静态校验 + 实跑结果。
错误码统一为 E_*，每项都带原因、解决方向与是否可自动修复。
"""

import copy
import json
import os
import re
import uuid

from . import comfy_client, llm_gateway, schema

ERROR_CATALOG = {
    "E_NOT_WORKFLOW": {
        "title": "不是图片/视频生成工作流",
        "hint": "请上传 ComfyUI「导出（API）」得到的 JSON；UI 格式需先在 ComfyUI 里另存为 API 格式",
        "why": ("ComfyUI 有两种导出。默认保存的是 UI 格式：它只记录节点在画布上的位置，"
                "参数是 values 数组、只有顺序没有名字，提交给执行接口时无法判断哪个值是提示词、哪个是宽度。"
                "API 格式是「节点 → 具名字段」的执行图，程序靠字段名定位参数，所以只能用 API 格式。"
                "导出方式：菜单 Workflow → Export (API)；旧版需先在设置里开启 Dev Mode，再用 Save (API Format)。"),
        "auto_fixable": False,
    },
    "E_NO_COMFY": {
        "title": "ComfyUI 不可达",
        "hint": "在控制台「底座」填写 ComfyUI 地址并启动；确认 /system_stats 可访问",
        "auto_fixable": False,
    },
    "E_NODE_MISSING": {
        "title": "缺少自定义节点",
        "hint": "在 ComfyUI Manager 安装对应节点包后重启，或在「模型迁移」确认节点环境",
        "auto_fixable": False,
    },
    "E_MODEL_MISSING": {
        "title": "缺少模型文件",
        "hint": "在控制台「模型迁移」从旧 ComfyUI 关联/复制模型，或手动放入对应 models 子目录",
        "auto_fixable": True,
    },
    "E_MAPPING_FAILED": {
        "title": "参数映射不完整",
        "hint": "打开映射编辑器补全提示词/尺寸/时长/参考图槽位，或让 LLM 重新分析",
        "auto_fixable": True,
    },
    "E_RUN_FAILED": {
        "title": "ComfyUI 实跑失败",
        "hint": "按错误信息处理：显存不足降分辨率，dtype 不匹配换模型精度，缺节点补装",
        "auto_fixable": False,
    },
    "E_NO_CLOUD": {
        "title": "RunningHub 云端未就绪",
        "hint": "在「运行状态 → RunningHub」配置 API Key，并在导入页填写云端工作流 ID",
        "auto_fixable": False,
    },
}

VIDEO_OUTPUT_CLASSES = {
    "SaveVideo", "VHS_VideoCombine", "SaveAnimatedWEBP", "SaveWEBM",
    "SaveAnimatedPNG", "VHS_SplitVideo", "VideoCombine",
}
IMAGE_OUTPUT_CLASSES = {
    "SaveImage", "PreviewImage", "Image Save", "ImageSave", "SaveImageWebsocket",
}
VIDEO_HINTS = (
    "VideoCombine", "SaveVideo", "WanImageToVideo", "EmptyLatentVideo",
    "HunyuanVideo", "WanVideo", "SVD_", "Cosmos", "AnimateDiff", "LTX",
    "Wan2", "WanFirstLastFrame", "CreateVideo",
)
IMAGE_HINTS = (
    "EmptyLatentImage", "EmptySD3LatentImage", "EmptyFlux", "FluxGuidance",
    "ResolutionSelector",
)
SAMPLER_HINTS = ("KSampler", "SamplerCustom", "SamplerCustomAdvanced", "BasicScheduler")
DURATION_FIELDS = ("length", "num_frames", "frames", "video_frames",
                   "frame_count", "duration")
TEXT_FIELDS = ("text", "prompt", "value", "clip_l", "t5xxl", "string")
IMAGE_LOAD_CLASSES = ("LoadImage", "LoadImageMask", "Image Load", "LoadImageOutput")
AUDIO_LOAD_CLASSES = ("LoadAudio", "LoadAudioUI", "VHS_LoadAudio")
VIDEO_LOAD_CLASSES = ("LoadVideo", "VHS_LoadVideo", "VHS_LoadVideoPath")

MAPPING_KEYS = (
    "prompt_node", "prompt_field", "negative_prompt_node", "negative_prompt_field",
    "resolution_node", "resolution_field", "megapixels_field",
    "dimension_node", "width_field", "height_field",
    "duration_node", "duration_field", "duration_unit", "fps",
    "seed_node", "seed_field", "ref_image_nodes", "ref_video_nodes",
    "ref_audio_nodes", "save_node",
)


def catalog(code):
    return dict(ERROR_CATALOG.get(code) or {
        "title": code, "hint": "", "auto_fixable": False,
    })


def issue(code, message, detail=None):
    item = {"code": code, "message": message}
    item.update(catalog(code))
    if detail:
        item["detail"] = detail
    return item


def _link_target(value):
    if isinstance(value, list) and len(value) == 2 and isinstance(value[0], (str, int)):
        return str(value[0])
    return None


def is_ui_format(raw):
    return isinstance(raw, dict) and isinstance(raw.get("nodes"), list) \
        and isinstance(raw.get("links"), list)


def normalize_nodes(raw):
    """返回 (nodes, error)。只接受 ComfyUI API 格式。"""
    if is_ui_format(raw):
        return None, issue(
            "E_NOT_WORKFLOW",
            "这是 ComfyUI 的 UI 工作流格式，无法直接提交到 /prompt",
            {"format": "ui", "hint": "在 ComfyUI 使用「导出（API）」或 Save (API Format) 重新导出"})
    payload = raw
    if isinstance(raw, dict) and isinstance(raw.get("prompt"), dict):
        payload = raw["prompt"]
    if not isinstance(payload, dict) or not payload:
        return None, issue("E_NOT_WORKFLOW", "JSON 不是 ComfyUI API 工作流节点表")
    nodes = {}
    for node_id, node in payload.items():
        if not isinstance(node, dict):
            continue
        class_type = node.get("class_type") or node.get("type")
        if not class_type:
            continue
        nodes[str(node_id)] = {
            "id": str(node_id),
            "class_type": str(class_type),
            "inputs": dict(node.get("inputs") or {}),
            "title": str((node.get("_meta") or {}).get("title") or ""),
        }
    if not nodes:
        return None, issue("E_NOT_WORKFLOW", "JSON 里没有可识别的 ComfyUI 节点")
    return nodes, None


def classify(nodes):
    """按输出节点与视频/图片特征推断类型，返回 (media_type, evidence)。"""
    video_outputs, image_outputs, video_hints, image_hints = [], [], [], []
    for node in nodes.values():
        cls = node["class_type"]
        if cls in VIDEO_OUTPUT_CLASSES or any(h in cls for h in ("SaveVideo",)):
            video_outputs.append(node["id"])
        if cls in IMAGE_OUTPUT_CLASSES or cls.endswith("SaveImage"):
            image_outputs.append(node["id"])
        if any(h in cls for h in VIDEO_HINTS):
            video_hints.append({"node": node["id"], "class_type": cls})
        if any(h in cls for h in IMAGE_HINTS):
            image_hints.append({"node": node["id"], "class_type": cls})
    evidence = {
        "video_outputs": video_outputs,
        "image_outputs": image_outputs,
        "video_hints": video_hints[:8],
        "image_hints": image_hints[:8],
    }
    if video_outputs or (video_hints and not image_outputs):
        return "video", evidence
    if image_outputs or image_hints:
        return "image", evidence
    return None, evidence


def _text_node(nodes, node_id, depth=0):
    node = nodes.get(str(node_id or ""))
    if not node or depth > 5:
        return None
    for field in TEXT_FIELDS:
        value = node["inputs"].get(field)
        if isinstance(value, str):
            return {"node": node["id"], "field": field,
                    "class_type": node["class_type"], "sample": value[:80]}
    # 优先沿条件/提示词方向穿过中间节点，避免跑到模型加载链里
    preferred = ("conditioning", "positive", "prompt", "text",
                 "on_false", "on_true", "conditioning_1")
    keys = sorted(node["inputs"].keys(),
                  key=lambda key: 0 if key in preferred else 1)
    for key in keys:
        target = _link_target(node["inputs"].get(key))
        if target and target != node["id"]:
            found = _text_node(nodes, target, depth + 1)
            if found:
                return found
    return None


def _samplers(nodes):
    return [n for n in nodes.values()
            if any(h in n["class_type"] for h in SAMPLER_HINTS)]


def _conditioning_roots(nodes, sampler):
    roots = []
    for name in ("positive", "guider", "conditioning"):
        target = _link_target(sampler["inputs"].get(name))
        if target:
            roots.append(target)
    for root in list(roots):
        node = nodes.get(root)
        if node is None:
            continue
        target = _link_target(node["inputs"].get("conditioning"))
        if target:
            roots.append(target)
    return roots


def _text_slot(node_id, node, field):
    return {"node": node_id, "field": field,
            "class_type": node["class_type"],
            "sample": str(node["inputs"].get(field) or "")[:80]}


def _find_text_slots(nodes):
    positive = negative = None
    for sampler in _samplers(nodes):
        if not positive:
            for root in _conditioning_roots(nodes, sampler):
                positive = _text_node(nodes, root)
                if positive:
                    break
        if not negative:
            negative = _text_node(
                nodes, _link_target(sampler["inputs"].get("negative")))
        if positive and negative:
            break
    if not positive:
        # 全局兜底：优先文本/编码类节点，其次任意带 prompt/text/value 的节点
        candidates = []
        for node in nodes.values():
            cls = node["class_type"]
            field = next((f for f in TEXT_FIELDS
                          if isinstance(node["inputs"].get(f), str)), "")
            if not field:
                continue
            score = 2 if any(h in cls for h in ("Text", "Prompt", "Encode")) else 0
            if field in ("prompt", "text"):
                score += 1
            candidates.append((score, node["id"], field, node))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        if candidates:
            positive = _text_slot(candidates[0][1], candidates[0][3], candidates[0][2])
    return positive, negative


def _find_resolution(nodes):
    dimension = selector = None
    best_score = 0
    for node in nodes.values():
        cls = node["class_type"]
        inputs = node["inputs"]
        if isinstance(inputs.get("width"), (int, float)) \
                and isinstance(inputs.get("height"), (int, float)):
            score = 2 if ("Empty" in cls or "Latent" in cls) else 1
            if score > best_score:
                best_score = score
                dimension = {"node": node["id"], "width_field": "width",
                             "height_field": "height"}
        ratio_field = None
        for name in ("aspect_ratio", "ratio", "aspect"):
            if isinstance(inputs.get(name), str):
                ratio_field = name
                break
        mp_field = None
        for name in ("megapixels", "mp", "megapixel"):
            if name in inputs:
                mp_field = name
                break
        if selector is None and ratio_field:
            selector = {"node": node["id"], "field": ratio_field,
                        "megapixels_field": mp_field or ""}
    return dimension, selector


def _input_value(inputs, name):
    if name in inputs:
        return inputs[name]
    for key, value in inputs.items():
        if key.startswith(name + "."):
            return value
    return None


def _trace_numeric(nodes, node_id, field, depth=0, math_hint=False):
    """把被连线占用的时长输入回溯到可写的原始数值节点。"""
    node = nodes.get(str(node_id or ""))
    if not node or depth > 4:
        return None
    value = _input_value(node["inputs"], field)
    if isinstance(value, (int, float)):
        return {"node": node["id"], "field": field,
                "unit": "seconds" if math_hint else None}
    target = _link_target(value)
    upstream = nodes.get(target) if target else None
    if upstream is None:
        return None
    expression = node["inputs"].get("expression")
    if isinstance(expression, str) and ("* 24" in expression or "fps" in expression.lower()):
        math_hint = True
    for name in ("value", "a", "seconds", "duration", "number", "int", "float"):
        literal = upstream["inputs"].get(name)
        if isinstance(literal, (int, float)) and any(
                h in upstream["class_type"] for h in
                ("Primitive", "Int", "Float", "Number", "Math", "Value")):
            return {"node": upstream["id"], "field": name,
                    "unit": "seconds" if math_hint else None}
    for name in ("values.a", "value", "a", "length", "frames"):
        found = _trace_numeric(nodes, target, name, depth + 1, math_hint)
        if found:
            return found
    return None


def _find_duration(nodes):
    candidates = []
    for node in nodes.values():
        cls = node["class_type"]
        if any(h in cls for h in ("Image", "Batch", "Scale", "Save")):
            continue
        score = 2 if any(h in cls for h in (
            "Video", "H3", "Wan", "Condition", "Reference", "Latent")) else 0
        for index, field in enumerate(DURATION_FIELDS):
            if _input_value(node["inputs"], field) is not None:
                candidates.append((score, -index, node["id"], field))
    candidates.sort(reverse=True)
    for _score, _index, node_id, field in candidates:
        found = _trace_numeric(nodes, node_id, field)
        if found:
            unit = found.get("unit") or ("seconds" if field == "duration" else "frames")
            return {"node": found["node"], "field": found["field"], "unit": unit}
    return None


def _find_fps(nodes):
    for node in nodes.values():
        value = node["inputs"].get("fps")
        if isinstance(value, (int, float)) and value > 0:
            return float(value)
    return None


def _find_seed(nodes):
    for sampler in _samplers(nodes):
        for field in ("seed", "noise_seed"):
            if field in sampler["inputs"]:
                return {"node": sampler["id"], "field": field}
    for node in nodes.values():
        if "RandomNoise" in node["class_type"] and "noise_seed" in node["inputs"]:
            return {"node": node["id"], "field": "noise_seed"}
    return None


def _media_loaders(nodes):
    images, audios, videos = [], [], []
    roles = {}
    for node in nodes.values():
        cls = node["class_type"]
        if any(h in cls for h in IMAGE_LOAD_CLASSES):
            images.append(node["id"])
        elif any(h in cls for h in AUDIO_LOAD_CLASSES):
            audios.append(node["id"])
        elif any(h in cls for h in VIDEO_LOAD_CLASSES):
            videos.append(node["id"])
    for node in nodes.values():
        for name, value in node["inputs"].items():
            target = _link_target(value)
            if not target:
                continue
            lowered = name.lower()
            if lowered in ("start_image", "first_frame", "first_image", "image"):
                roles.setdefault(target, "first")
            elif lowered in ("end_image", "last_frame", "last_image"):
                roles.setdefault(target, "last")
    def _key(nid):
        return (0, int(nid)) if nid.isdigit() else (1, nid)
    return sorted(images, key=_key), sorted(audios, key=_key), sorted(videos, key=_key), roles


def _find_save_node(nodes, media_type):
    wanted = VIDEO_OUTPUT_CLASSES if media_type == "video" else IMAGE_OUTPUT_CLASSES
    for node in nodes.values():
        if node["class_type"] in wanted:
            return node["id"]
    for node in nodes.values():
        if media_type == "video" and "SaveVideo" in node["class_type"]:
            return node["id"]
        if media_type == "image" and node["class_type"].endswith("SaveImage"):
            return node["id"]
    return ""


def extract_slots(nodes, media_type):
    """规则提取旧版 mapping（与 proxy comfy_build_workflow 兼容）+ 置信度。"""
    positive, negative = _find_text_slots(nodes)
    dimension, selector = _find_resolution(nodes)
    duration = _find_duration(nodes)
    seed = _find_seed(nodes)
    images, audios, videos, roles = _media_loaders(nodes)
    confidence = {}
    mapping = {}
    if positive:
        mapping["prompt_node"] = positive["node"]
        mapping["prompt_field"] = positive["field"]
        confidence["prompt"] = 0.92
    if negative:
        mapping["negative_prompt_node"] = negative["node"]
        mapping["negative_prompt_field"] = negative["field"]
        confidence["negative_prompt"] = 0.8
    if selector:
        mapping["resolution_node"] = selector["node"]
        mapping["resolution_field"] = selector["field"]
        if selector.get("megapixels_field"):
            mapping["megapixels_field"] = selector["megapixels_field"]
        confidence["resolution"] = 0.9
    elif dimension:
        mapping["dimension_node"] = dimension["node"]
        mapping["width_field"] = dimension["width_field"]
        mapping["height_field"] = dimension["height_field"]
        confidence["resolution"] = 0.85
    if duration:
        mapping["duration_node"] = duration["node"]
        mapping["duration_field"] = duration["field"]
        mapping["duration_unit"] = duration["unit"]
        confidence["duration"] = 0.88
    fps = _find_fps(nodes)
    if fps:
        mapping["fps"] = fps
    if seed:
        mapping["seed_node"] = seed["node"]
        mapping["seed_field"] = seed["field"]
        confidence["seed"] = 0.9
    if images:
        mapping["ref_image_nodes"] = images
        confidence["images"] = 0.85
    if audios:
        mapping["ref_audio_nodes"] = audios
        confidence["audios"] = 0.85
    if videos:
        mapping["ref_video_nodes"] = videos
        confidence["videos"] = 0.85
    save_node = _find_save_node(nodes, media_type)
    if save_node:
        mapping["save_node"] = save_node
    return mapping, confidence, {
        "images": images, "audios": audios, "videos": videos,
        "roles": roles, "save_node": save_node,
    }


def mapping_review(mapping, media_type):
    """列出仍需人工确认的必填槽位。"""
    missing = []
    if not mapping.get("prompt_node"):
        missing.append({"slot": "prompt", "message": "未识别到提示词输入节点"})
    if not (mapping.get("resolution_node") or mapping.get("dimension_node")):
        missing.append({"slot": "resolution", "message": "未识别到尺寸/比例节点"})
    if media_type == "video" and not mapping.get("duration_node"):
        missing.append({"slot": "duration", "message": "未识别到时长/帧数节点"})
    if media_type == "video" and not mapping.get("save_node"):
        missing.append({"slot": "save", "message": "未识别到视频输出节点"})
    if media_type == "image" and not mapping.get("save_node"):
        missing.append({"slot": "save", "message": "未识别到图片输出节点"})
    return missing


def _node_brief(nodes, limit=40):
    items = []
    for node in list(nodes.values())[:limit]:
        literal = {}
        for key, value in node["inputs"].items():
            if isinstance(value, (str, int, float, bool)):
                literal[key] = str(value)[:60]
        items.append({
            "id": node["id"], "class_type": node["class_type"],
            "title": node["title"], "inputs": literal,
        })
    return items


def llm_suggest(nodes, media_type, mapping, llm_config, timeout=90):
    """让 LLM 在现有规则映射上做修正；失败不阻断，返回 (mapping, info)。"""
    client = llm_gateway.LLMClient(llm_config or {}, timeout=timeout)
    if not client.base_url or not client.model:
        return mapping, {"used": False, "error": "未配置 LLM 地址或模型"}
    prompt = {
        "task": "把 ComfyUI API 工作流节点映射到 UPdream 参数槽位",
        "media_type": media_type,
        "rules_mapping": mapping,
        "allowed_keys": list(MAPPING_KEYS),
        "nodes": _node_brief(nodes),
        "requirements": [
            "只返回 JSON 对象，不要解释",
            "node 必须是节点 id 字符串；field 必须是该节点 inputs 里真实存在的键",
            "prompt 槽位优先选连接到采样器 positive 的 CLIPTextEncode",
            "分辨率优先选 ResolutionSelector 的 aspect_ratio + megapixels；否则 EmptyLatent 的 width/height",
            "时长优先选 length / num_frames（帧），duration 字段按秒",
            "参考图列出所有 LoadImage 节点 id，按顺序",
        ],
    }
    messages = [
        {"role": "system", "content": "你是 ComfyUI 工作流结构分析器，只输出严格 JSON。"},
        {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
    ]
    try:
        result = client.chat_json(messages)
    except llm_gateway.LLMError as exc:
        return mapping, {"used": False, "error": str(exc)}
    if not isinstance(result, dict):
        return mapping, {"used": False, "error": "LLM 返回不是对象"}
    merged = dict(mapping)
    applied = []
    for key in MAPPING_KEYS:
        if key not in result:
            continue
        value = result[key]
        if key in ("ref_image_nodes", "ref_video_nodes", "ref_audio_nodes"):
            if isinstance(value, list):
                valid = [str(v) for v in value if str(v) in nodes]
                if valid:
                    merged[key] = valid
                    applied.append(key)
            continue
        if key in ("prompt_node", "negative_prompt_node", "resolution_node",
                   "dimension_node", "duration_node", "seed_node", "save_node"):
            if str(value) in nodes:
                merged[key] = str(value)
                applied.append(key)
            continue
        if key in ("fps",):
            try:
                merged[key] = float(value)
                applied.append(key)
            except (TypeError, ValueError):
                pass
            continue
        if isinstance(value, str) and value:
            merged[key] = value
            applied.append(key)
    # 校验 field 是否真实存在，避免 LLM 幻觉
    for node_key, field_key in (("prompt_node", "prompt_field"),
                                ("negative_prompt_node", "negative_prompt_field"),
                                ("duration_node", "duration_field"),
                                ("seed_node", "seed_field")):
        node = nodes.get(str(merged.get(node_key) or ""))
        if node and merged.get(field_key) not in node["inputs"]:
            merged.pop(node_key, None)
            merged.pop(field_key, None)
            if node_key in applied:
                applied.remove(node_key)
    return merged, {"used": True, "applied": applied}


def fetch_object_info(base_url, timeout=10):
    client = comfy_client.ComfyClient(base_url, timeout=timeout)
    try:
        data = client.object_info(timeout=timeout)
    except comfy_client.ComfyError as exc:
        return None, issue("E_NO_COMFY", str(exc))
    return data or {}, None


def _enum_values(spec):
    if isinstance(spec, (list, tuple)) and spec and isinstance(spec[0], list):
        return spec[0]
    return None


def validate_static(nodes, object_info):
    """检查节点类、必填输入与模型文件；返回问题列表。"""
    issues, missing_nodes, missing_models, broken_inputs = [], [], [], []
    for node in nodes.values():
        cls = node["class_type"]
        spec = object_info.get(cls)
        if not spec:
            missing_nodes.append({"node": node["id"], "class_type": cls})
            continue
        required = ((spec.get("input") or {}).get("required") or {})
        is_media_loader = any(h in cls for h in
                              IMAGE_LOAD_CLASSES + AUDIO_LOAD_CLASSES + VIDEO_LOAD_CLASSES)
        for name, rule in required.items():
            if _input_value(node["inputs"], name) is None:
                broken_inputs.append({"node": node["id"], "class_type": cls,
                                      "input": name})
                continue
            if is_media_loader:
                continue
            value = node["inputs"].get(name)
            enum = _enum_values(rule)
            if enum and isinstance(value, str) and value not in enum \
                    and value not in ("None", ""):
                missing_models.append({
                    "node": node["id"], "class_type": cls,
                    "input": name, "value": value,
                })
    if missing_nodes:
        issues.append(issue(
            "E_NODE_MISSING",
            "缺少 %d 个节点类：%s" % (
                len(missing_nodes),
                "、".join(sorted({m["class_type"] for m in missing_nodes})[:8])),
            missing_nodes))
    if missing_models:
        issues.append(issue(
            "E_MODEL_MISSING",
            "有 %d 个模型/资源文件在 ComfyUI 里找不到" % len(missing_models),
            missing_models))
    if broken_inputs:
        issues.append(issue(
            "E_MAPPING_FAILED",
            "有 %d 个必填输入未连接或为空" % len(broken_inputs),
            broken_inputs))
    return issues


def build_live_probe(nodes):
    """生成低负载实跑工作流：小尺寸、短时长、1 步。"""
    probe = copy.deepcopy({nid: {"class_type": n["class_type"],
                                 "inputs": copy.deepcopy(n["inputs"])}
                           for nid, n in nodes.items()})
    for node in probe.values():
        inputs = node["inputs"]
        for key in ("width", "height"):
            if isinstance(inputs.get(key), (int, float)):
                inputs[key] = 256
        if "megapixels" in inputs:
            try:
                inputs["megapixels"] = min(0.25, float(inputs["megapixels"]))
            except (TypeError, ValueError):
                inputs["megapixels"] = 0.25
        for field in ("length", "num_frames", "frames", "video_frames", "frame_count"):
            if isinstance(inputs.get(field), (int, float)):
                inputs[field] = 5
        if isinstance(inputs.get("duration"), (int, float)):
            inputs["duration"] = 1
        if "steps" in inputs and isinstance(inputs["steps"], (int, float)):
            inputs["steps"] = 1
        if "batch_size" in inputs and isinstance(inputs["batch_size"], (int, float)):
            inputs["batch_size"] = 1
    return probe


def _classify_run_error(message):
    text = str(message or "").lower()
    if "out of memory" in text or "allocation" in text or "oom" in text:
        return "E_RUN_FAILED", "显存不足：降低分辨率/帧数，或换更小的模型精度"
    if "does not exist" in text or "cannot execute because node" in text:
        return "E_NODE_MISSING", "缺少自定义节点：安装后重启 ComfyUI"
    if "value not in list" in text or "not found" in text or "no such file" in text:
        return "E_MODEL_MISSING", "模型文件缺失：在「模型迁移」关联或复制模型"
    if "required input is missing" in text or "returned no output" in text:
        return "E_MAPPING_FAILED", "工作流连线/必填输入有问题：检查映射或重新导出 API 工作流"
    return "E_RUN_FAILED", "查看 ComfyUI 控制台错误，按提示处理"


def run_live(base_url, probe, timeout=300, interval=1.0):
    """提交低负载工作流并等待结果；返回 {ok, prompt_id, error}。"""
    client = comfy_client.ComfyClient(base_url, timeout=15)
    try:
        result = client.submit(probe, timeout=30)
    except comfy_client.ComfyError as exc:
        code, hint = _classify_run_error(exc)
        return {"ok": False, "prompt_id": "",
                "error": issue(code, str(exc), {"hint_extra": hint})}
    prompt_id = str((result or {}).get("prompt_id") or "")
    if not prompt_id:
        return {"ok": False, "prompt_id": "",
                "error": issue("E_RUN_FAILED", "ComfyUI 未返回 prompt_id")}
    try:
        entry = client.wait_history(prompt_id, timeout=timeout, interval=interval)
    except comfy_client.ComfyError as exc:
        return {"ok": False, "prompt_id": prompt_id,
                "error": issue("E_RUN_FAILED", str(exc))}
    status = (entry or {}).get("status") or {}
    if status.get("status_str") == "error" or status.get("completed") is False:
        messages = status.get("messages") or []
        message = ""
        for item in messages:
            if isinstance(item, list) and len(item) >= 2 and item[0] == "execution_error":
                message = str((item[1] or {}).get("exception_message") or "")
                break
        code, hint = _classify_run_error(message)
        return {"ok": False, "prompt_id": prompt_id,
                "error": issue(code, message or "ComfyUI 执行失败", {"hint_extra": hint})}
    return {"ok": True, "prompt_id": prompt_id, "outputs": (entry or {}).get("outputs") or {},
            "error": None}


def analyze(raw, media_hint="", comfy_url="", object_info=None,
            llm_config=None, use_llm=True):
    """完整分析：返回可直接给前端/发布使用的报告。"""
    nodes, err = normalize_nodes(raw)
    if err:
        return {"ok": False, "stage": "parse", "error": err, "issues": [err]}
    media_type, evidence = classify(nodes)
    if not media_type:
        err = issue("E_NOT_WORKFLOW", "没有找到图片/视频输出节点，无法判断生成类型", evidence)
        return {"ok": False, "stage": "classify", "error": err, "issues": [err],
                "nodes": _node_brief(nodes)}
    if media_hint and media_hint != media_type:
        evidence["type_mismatch"] = {"hint": media_hint, "detected": media_type}
    mapping, confidence, extras = extract_slots(nodes, media_type)
    llm_info = {"used": False, "error": ""}
    if use_llm and llm_config:
        mapping, llm_info = llm_suggest(nodes, media_type, mapping, llm_config)
        if llm_info.get("used"):
            for key in list(confidence.keys()):
                confidence[key] = max(confidence[key], 0.75)
    missing = mapping_review(mapping, media_type)
    issues = []
    if missing:
        issues.append(issue(
            "E_MAPPING_FAILED",
            "有 %d 个必填槽位需要确认：%s" % (
                len(missing), "、".join(m["slot"] for m in missing)),
            missing))
    if comfy_url and object_info is None:
        object_info, fetch_err = fetch_object_info(comfy_url)
        if fetch_err:
            issues.append(fetch_err)
    if object_info:
        issues.extend(validate_static(nodes, object_info))
    status = "mapped" if not issues else "needs_attention"
    return {
        "ok": True,
        "stage": "analyzed",
        "media_type": media_type,
        "evidence": evidence,
        "mapping": mapping,
        "confidence": confidence,
        "missing": missing,
        "extras": extras,
        "llm": llm_info,
        "issues": issues,
        "needs_review": bool(missing),
        "status": status,
        "node_count": len(nodes),
        "nodes": _node_brief(nodes),
        "comfy_checked": bool(object_info),
    }


def build_workflow_entry(report, name, workflow_id="", file_path="", tags=None,
                         backend="comfyui"):
    """把分析报告转换成 workflows.json 的 v2 工作流条目。"""
    media_type = report.get("media_type") or "video"
    wid = workflow_id or ("imported_%s" % uuid.uuid4().hex[:10])
    mapping = copy.deepcopy(report.get("mapping") or {})
    return {
        "id": wid,
        "name": name or ("导入 · %s" % ("视频" if media_type == "video" else "图片")),
        "type": media_type,
        "backend": backend,
        "description": "从控制台导入向导发布",
        "workflow_file": file_path,
        "mapping": mapping,
        "tags": list(tags or ["imported"]),
        "imported_at": schema.now_iso(),
    }


def safe_filename(text, suffix=".json"):
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", str(text or "")).strip("._") or "workflow"
    return base + suffix
