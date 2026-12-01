#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""标准中间层 v1 审计与现状盘点。

只读 data/interface_standards.json、workflows.json、data/mapping_templates.json
与 data/cli_models.json，不修改任何端口/工作流/运行配置。

用法：
  python tools/standards_v1_audit.py           # 校验并写入 inventory.json / inventory.md
  python tools/standards_v1_audit.py --check   # 只校验，不写文件
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from updream_core import adapters  # noqa: E402  适配器契约（第 2 阶段统一读法）

DATA_DIR = ROOT / "data"
STANDARD_FILE = DATA_DIR / "interface_standards.json"
TEMPLATES_FILE = DATA_DIR / "mapping_templates.json"
CLI_MODELS_FILE = DATA_DIR / "cli_models.json"
WORKFLOWS_FILE = ROOT / "workflows.json"
INVENTORY_JSON = DATA_DIR / "standards_v1_inventory.json"
INVENTORY_MD = DATA_DIR / "standards_v1_inventory.md"

TZ = timezone(timedelta(hours=8))

# v1 冻结基线：槽位键、顺序与 mapping 字段必须保持不变。
LEGACY_SLOT_KEYS = {
    "image": [
        "prompt", "negative_prompt", "reference_images", "mask", "size", "ratio",
        "resolution", "quality", "megapixels", "count", "seed", "save", "model",
    ],
    "video": [
        "prompt", "negative_prompt", "reference_images", "reference_videos",
        "reference_audios", "first_frame", "last_frame", "ratio", "duration",
        "resolution", "megapixels", "seed", "fps", "generate_type",
        "audio_capability", "save", "model",
    ],
}

# 1.1 增量槽位：v1 冻结的槽位键与顺序不能动，新增能力只能追加在尾部。
# 这些槽位一律 tier=reserved、mapping=[]，只登记厂商能力，不进入运行时契约。
AMENDED_SLOT_KEYS = {
    "image": [
        "width", "height", "output_format", "output_compression", "background",
        "moderation", "safety_identifier", "stream", "partial_images",
        "watermark", "layer_decomposition",
    ],
    "video": [
        "count", "output_format", "keep_original_sound", "bitrate_mode",
        "watermark", "camera_fixed", "return_last_frame", "draft",
        "reference_task_type", "prompt_optimize_mode", "guidance_scale",
    ],
}

LEGACY_MAPPINGS = {
    "image": {
        "prompt": ["prompt_node", "prompt_field"],
        "negative_prompt": ["negative_prompt_node", "negative_prompt_field"],
        "reference_images": ["ref_image_nodes"],
        "mask": ["mask_node"],
        "size": ["dimension_node", "width_field", "height_field"],
        "ratio": ["resolution_node", "resolution_ratio_field"],
        "resolution": ["resolution_node", "resolution_field", "default_resolution"],
        "quality": ["quality_field"],
        "megapixels": ["megapixels_node", "megapixels_field",
                       "manual_megapixels", "fixed_megapixels"],
        "count": ["variants"],
        "seed": ["seed_node", "seed_field"],
        "save": ["save_node"],
        "model": [],
    },
    "video": {
        "prompt": ["prompt_node", "prompt_field"],
        "negative_prompt": ["negative_prompt_node", "negative_prompt_field"],
        "reference_images": ["ref_image_nodes"],
        "reference_videos": ["ref_video_nodes"],
        "reference_audios": ["ref_audio_nodes"],
        "first_frame": ["first_frame_node"],
        "last_frame": ["last_frame_node"],
        "ratio": ["resolution_node", "resolution_ratio_field"],
        "duration": ["duration_node", "duration_field", "duration_unit"],
        "resolution": ["resolution_node", "resolution_field", "default_resolution"],
        "megapixels": ["megapixels_node", "megapixels_field", "manual_megapixels",
                       "fixed_megapixels", "resolution_mp_field"],
        "seed": ["seed_node", "seed_field"],
        "fps": ["fps"],
        "generate_type": [],
        "audio_capability": ["supports_audio"],
        "save": ["save_node"],
        "model": [],
    },
}

INPUT_CLASSES = {"prompt", "image", "video", "audio", "other"}
SLOT_GROUPS = {"prompt", "media", "dimension", "generation", "capability",
               "output", "model", "extension"}
SLOT_TIERS = {"core", "reserved"}
RESERVED_SLOT_KEYS = {
    "image": {"negative_prompt", "mask"},
    "video": {"negative_prompt", "first_frame", "last_frame"},
}

KNOWN_MAPPING_KEYS = {
    "prompt_node", "prompt_field",
    "negative_prompt_node", "negative_prompt_field",
    "resolution_node", "resolution_field", "resolution_ratio_field", "ratio_labels",
    "default_resolution", "default_megapixels", "resolution_mp_field", "resolution_mp_map",
    "megapixels_node", "megapixels_field", "manual_megapixels", "fixed_megapixels",
    "dimension_node", "width_field", "height_field",
    "duration_node", "duration_field", "duration_unit",
    "seed_node", "seed_field",
    "ref_image_nodes", "ref_video_nodes", "ref_audio_nodes",
    "first_frame_node", "last_frame_node", "mask_node",
    "fps", "supports_audio", "save_node",
    "postprocess", "secondary_resolution_node", "secondary_megapixels_ratio",
    "default_params", "direct_api", "fixed_short_side",
    "quality_field", "quality_node", "count_field", "variants",
    "extra_params", "extra_media",
}

SUPPORTED_STATUSES = {"mapped", "derived", "implied", "conditional"}
STRICT_CORE_STATUSES = {"mapped", "derived", "implied"}
NON_INPUT_SLOTS = {"save", "model", "audio_capability", "fps"}
RESERVED_STATUS = "reserved"

SYMBOL = {
    "mapped": "Y",
    "conditional": "M",
    "derived": "D",
    "implied": "P",
    "missing": "-",
    "reserved": "R",
    "not_required": "n/a",
    "not_declared": "?",
    "external": "ext",
}

STATUS_LABEL = {
    "mapped": "已映射",
    "conditional": "按模式",
    "derived": "自动推导",
    "implied": "平台输出",
    "missing": "未支持",
    "reserved": "预留",
    "not_required": "不需要",
    "not_declared": "未声明",
    "external": "外部选择",
}

BACKEND_LABEL = {"comfyui": "ComfyUI", "runninghub": "RunningHub", "cli": "CLI"}
MEDIA_LABEL = {"image": "图片", "video": "视频"}
COMPAT_LABEL = {"full": "完整", "partial": "部分", "missing": "缺失"}


def load_json(path, default=None):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def now_iso():
    return datetime.now(TZ).isoformat(timespec="seconds")


def validate_standards(std):
    errors = []
    warnings = []
    if std.get("version") != 1:
        errors.append("顶层 version 必须保持为 1")
    schema = std.get("schema") or {}
    if not schema.get("version"):
        errors.append("缺少 schema.version")
    if schema.get("status") != "frozen":
        errors.append("schema.status 必须为 frozen")
    if not schema.get("compatibility"):
        warnings.append("缺少 schema.compatibility 说明")
    tiers = schema.get("slot_tiers") or {}
    if tiers.get("runtime_status") != RESERVED_STATUS:
        errors.append("schema.slot_tiers.runtime_status 必须为 %s" % RESERVED_STATUS)
    if tiers.get("gap_accounting") is not False:
        errors.append("schema.slot_tiers.gap_accounting 必须为 false")

    kinds = {item.get("kind") for item in std.get("capability_kinds") or []
             if isinstance(item, dict)}
    if not kinds:
        errors.append("capability_kinds 为空")

    allowed_types = {"text", "media", "media_list", "size", "enum", "number",
                     "int", "bool", "node", "param_map", "media_map"}
    for media in ("image", "video"):
        block = (std.get("media") or {}).get(media) or {}
        slots = block.get("slots") or []
        if not slots:
            errors.append("media.%s.slots 为空" % media)
            continue
        keys = [slot.get("key") for slot in slots]
        expected = LEGACY_SLOT_KEYS[media]
        amended = AMENDED_SLOT_KEYS[media]
        if keys[:len(expected)] != expected:
            errors.append("media.%s 前 %d 个槽位键/顺序偏离 v1 冻结基线：%s"
                          % (media, len(expected), keys[:len(expected)]))
        if keys[len(expected):] != amended:
            errors.append("media.%s 的 1.1 增量槽位偏离基线：%s"
                          % (media, keys[len(expected):]))
        for slot in slots:
            key = slot.get("key")
            label = slot.get("label") or key
            if not key:
                errors.append("media.%s 存在无 key 槽位" % media)
                continue
            if slot.get("type") not in allowed_types:
                errors.append("%s.%s 的 type 非法：%s" % (media, key, slot.get("type")))
            if slot.get("group") not in SLOT_GROUPS:
                errors.append("%s.%s 的 group 非法：%s" % (media, key, slot.get("group")))
            if slot.get("input_class") not in INPUT_CLASSES:
                errors.append("%s.%s 的 input_class 非法：%s"
                              % (media, key, slot.get("input_class")))
            if slot.get("capability_kind") not in kinds:
                errors.append("%s.%s 的 capability_kind 未登记：%s"
                              % (media, key, slot.get("capability_kind")))
            if not isinstance(slot.get("multiple"), bool):
                errors.append("%s.%s 缺少布尔 multiple" % (media, key))
            is_legacy = key in LEGACY_MAPPINGS[media]
            if is_legacy:
                if slot.get("mapping") != LEGACY_MAPPINGS[media].get(key):
                    errors.append("%s.%s 的 mapping 偏离 v1 冻结基线" % (media, key))
            elif slot.get("mapping") not in ([], None):
                errors.append("%s.%s 是 1.1 增量槽位，mapping 必须为空" % (media, key))
            tier = slot.get("tier")
            if tier not in SLOT_TIERS:
                errors.append("%s.%s 的 tier 非法：%s" % (media, key, tier))
            if is_legacy:
                expected_tier = "reserved" if key in RESERVED_SLOT_KEYS[media] else "core"
            else:
                expected_tier = "reserved"
            if tier != expected_tier:
                errors.append("%s.%s 的 tier 应为 %s，当前为 %s"
                              % (media, key, expected_tier, tier))
            if slot.get("multiple"):
                low = slot.get("min")
                high = slot.get("max")
                if not isinstance(low, int) or not isinstance(high, int) or low > high:
                    errors.append("%s.%s 的 min/max 非法" % (media, key))
            if key == "prompt" and slot.get("required") is not True:
                errors.append("%s.prompt 必须 required=true" % media)
        if not block.get("output"):
            errors.append("media.%s 缺少 output 声明" % media)

    extension = std.get("extension") or {}
    ext_slots = extension.get("slots") or []
    if not ext_slots:
        errors.append("extension.slots 为空")
    ext_keys = [slot.get("key") for slot in ext_slots]
    if ext_keys != ["extra_params", "extra_media"]:
        errors.append("extension.slots 必须为 extra_params / extra_media 且顺序固定：%s"
                      % ext_keys)
    wiring = extension.get("wiring") or {}
    for key in ("extra_params", "extra_media"):
        targets = (wiring.get(key) or {}).get("targets") or []
        if not targets:
            errors.append("extension.wiring.%s.targets 为空" % key)
        for target in targets:
            if target not in KNOWN_MAPPING_KEYS:
                errors.append("extension.wiring.%s 目标未登记：%s" % (key, target))
    for slot in ext_slots:
        if slot.get("input_class") != "other":
            errors.append("扩展槽 %s 的 input_class 必须为 other" % slot.get("key"))
        if slot.get("capability_kind") not in kinds:
            errors.append("扩展槽 %s 的 capability_kind 未登记" % slot.get("key"))

    outputs = std.get("outputs") or {}
    for media in ("image", "video"):
        block = outputs.get(media) or {}
        if not block.get("fields"):
            errors.append("outputs.%s.fields 为空" % media)
        if not block.get("content_types"):
            errors.append("outputs.%s.content_types 为空" % media)
    envelope_block = outputs.get("envelope") or {}
    if not envelope_block.get("fields"):
        errors.append("outputs.envelope.fields 为空")
    if not envelope_block.get("version"):
        errors.append("outputs.envelope.version 缺失")
    envelope_keys = {item.get("key") for item in envelope_block.get("fields") or []
                     if isinstance(item, dict)}
    missing_envelope = {"status", "media", "items"} - envelope_keys
    if missing_envelope:
        errors.append("outputs.envelope 缺少必填字段：%s" % sorted(missing_envelope))

    return errors, warnings


def slot_defs(std, media):
    return ((std.get("media") or {}).get(media) or {}).get("slots") or []


def resolve_model(templates, media):
    models = templates.get("models") or {}
    selected = (templates.get("selected_models") or {}).get(media)
    if selected in models:
        return selected, models[selected]
    for key, item in models.items():
        if (item or {}).get("type") == media:
            return key, item
    return "", {}


def model_slot_map(templates, model_key, model):
    media = "image" if (model or {}).get("type") == "image" else "video"
    standard = set(LEGACY_SLOT_KEYS[media])
    params = [str(name).strip() for name in (model or {}).get("params") or []
              if str(name).strip()]
    stored = (templates.get("model_mappings") or {}).get(model_key) or {}
    if isinstance(stored, dict) and stored:
        slot_to_param = {
            str(slot): str(param)
            for slot, param in stored.items()
            if str(slot) in standard and str(param) in params
        }
    else:
        slot_to_param = {name: name for name in params if name in standard}
    unknown = [name for name in params if name not in slot_to_param.values()]
    return params, slot_to_param, unknown


def build_modes(workflow, port_mapping):
    """统一委托给适配器契约，避免审计与运行期各算一份映射。"""
    return adapters.workflow_modes(workflow, port_mapping or {})


def evaluate_adapter(media, slots, backend, modes, profile=None, port_cli_mapping=None):
    """委托适配器契约：逐模式评估槽位能力，并给出聚合状态。"""
    return adapters.evaluate_slots(slots, backend, modes, profile, port_cli_mapping)


def core_compat(media, statuses):
    core = (["prompt", "ratio", "resolution", "duration", "save"]
            if media == "video" else ["prompt", "ratio", "resolution", "save"])
    missing = [key for key in core
               if key != "save" and statuses.get(key) not in STRICT_CORE_STATUSES]
    save_ok = statuses.get("save") in ("mapped", "implied", "conditional")
    if not save_ok:
        missing.append("save")
    if statuses.get("prompt") not in SUPPORTED_STATUSES or not save_ok:
        return "missing", missing
    if missing:
        return "partial", missing
    return "full", []


def resolve_adapter(port):
    """统一委托适配器契约的静态目标解析（本地 → 云端 → CLI）。"""
    return adapters.resolve_static_target(port)


def mapping_keys_of(workflow, port_mapping):
    keys = set()
    for mode in build_modes(workflow, port_mapping or {}):
        keys.update(mode["mapping"].keys())
    return sorted(keys)


def build_inventory(std, templates, workflows_doc, cli_doc):
    workflows = workflows_doc.get("workflows") or []
    workflows_by_id = {wf.get("id"): wf for wf in workflows}
    registry = workflows_doc.get("registry") or {}
    ports = sorted(workflows_doc.get("ports") or [],
                   key=lambda item: str(item.get("id") or ""))
    cli_profiles = {item.get("key"): item for item in (cli_doc.get("models") or [])
                    if isinstance(item, dict)}

    model_info = {}
    for media in ("image", "video"):
        model_key, model = resolve_model(templates, media)
        params, slot_to_param, unknown = model_slot_map(templates, model_key, model)
        model_info[media] = {
            "key": model_key,
            "model": model,
            "params": params,
            "slot_to_param": slot_to_param,
            "exposed": set(slot_to_param),
            "unknown_params": unknown,
        }

    # 端口级 UPdream 模型绑定：同一媒体可能有多个模型，按端口所选计算暴露参数。
    model_cache = {}
    for key, item in (templates.get("models") or {}).items():
        if not isinstance(item, dict):
            continue
        model_key = str(key)
        params, slot_to_param, unknown = model_slot_map(templates, model_key, item)
        model_cache[model_key] = {
            "key": model_key,
            "model": item,
            "params": params,
            "slot_to_param": slot_to_param,
            "exposed": set(slot_to_param),
            "unknown_params": unknown,
        }

    port_entries = []
    for port in ports:
        media = "image" if port.get("type") == "image" else "video"
        slots = slot_defs(std, media)
        port_mapping = port.get("mapping") or {}
        adapter_kind, adapter_id, scope = resolve_adapter(port)
        adapter_entry = {
            "kind": adapter_kind,
            "scope": scope,
            "id": adapter_id,
            "name": adapter_id,
            "backend": "",
            "workflow_file": "",
            "remote_workflow_id": "",
            "modes": [],
            "mapping_keys": [],
            "port_mapping_override": bool(port_mapping),
            "extra_params": [],
        }
        workflow = None
        profile = {}
        if adapter_kind == "workflow":
            workflow = workflows_by_id.get(adapter_id) or {}
            backend = workflow.get("backend") or ""
            profile = {}
            modes = build_modes(workflow, port_mapping) if workflow else []
            statuses, mode_statuses = (evaluate_adapter(media, slots, backend, modes)
                                       if modes else ({}, {}))
            adapter_entry.update({
                "name": workflow.get("name") or adapter_id,
                "backend": backend,
                "workflow_file": workflow.get("workflow_file") or "",
                "remote_workflow_id": workflow.get("workflow_id") or "",
                "modes": [{"name": mode["name"], "label": mode["label"]}
                          for mode in modes],
                "mapping_keys": mapping_keys_of(workflow, port_mapping) if workflow else [],
            })
        else:
            backend = "cli"
            profile = cli_profiles.get(adapter_id) or {}
            modes = [{"name": "default", "label": "默认", "workflow": {}, "mapping": {}}]
            statuses, mode_statuses = evaluate_adapter(
                media, slots, backend, modes, profile=profile,
                port_cli_mapping=port.get("cli_mapping") or {})
            adapter_entry.update({
                "name": profile.get("label") or adapter_id,
                "backend": backend,
                "extra_params": sorted((profile.get("params") or {}).keys()),
            })

        if not workflow and adapter_kind == "workflow":
            statuses = {slot["key"]: (RESERVED_STATUS
                                      if slot.get("tier") == "reserved" else "missing")
                        for slot in slots}

        slot_statuses = {slot["key"]: statuses.get(slot["key"], "missing")
                         for slot in slots}
        reserved_keys = {slot["key"] for slot in slots
                         if slot.get("tier") == "reserved"}
        coverage_slots = [slot["key"] for slot in slots
                          if slot["key"] not in ("save", "model", "audio_capability")
                          and slot["key"] not in reserved_keys]
        applicable = [key for key in coverage_slots
                      if slot_statuses.get(key) != "not_required"]
        supported = [key for key in applicable
                     if slot_statuses.get(key) in SUPPORTED_STATUSES]
        compat, core_missing = core_compat(media, slot_statuses)

        picked_model = adapters.select_updream_model(
            port, templates.get("models") or {},
            templates.get("selected_models") or {})
        port_model = model_cache.get(picked_model["key"]) or model_info[media]
        exposed = set(port_model["exposed"])
        exposed_inputs = [key for key in coverage_slots if key in exposed]
        e2e = [key for key in exposed_inputs if key in supported]
        updream_only = [key for key in exposed_inputs if key not in supported]
        adapter_only = [key for key in supported
                        if key not in exposed and key not in NON_INPUT_SLOTS]
        neither = [key for key in applicable
                   if key not in exposed and key not in supported]

        if adapter_kind == "workflow":
            ext_mapping = (adapters.effective_mapping(workflow, port_mapping)
                           if workflow else {})
            ext_caps = adapters.extension_capability(std, ext_mapping, backend=backend)
        else:
            ext_caps = adapters.extension_capability(std, {}, "cli", profile)
        extension_entry = {
            "slots": ext_caps["slots"],
            "capabilities": ext_caps["capabilities"],
            "wired": ext_caps["wired"],
            "params": ext_caps["capabilities"]["extra_params"]["status"],
            "media": ext_caps["capabilities"]["extra_media"]["status"],
        }

        label_by_key = {slot["key"]: slot.get("label") or slot["key"] for slot in slots}
        port_entry = {
            "port": str(port.get("id") or ""),
            "label": port.get("label") or "",
            "enabled": bool(port.get("enabled", True)),
            "media": media,
            "protocol": port.get("protocol") or "",
            "adapter": adapter_entry,
            "updream": {
                "model": port_model["key"],
                "label": (port_model["model"] or {}).get("label") or "",
                "source": picked_model["source"],
                "params": port_model["params"],
                "exposed_slots": sorted(exposed),
                "unknown_params": port_model["unknown_params"],
            },
            "slot_statuses": slot_statuses,
            "mode_statuses": mode_statuses,
            "slot_tiers": {slot["key"]: slot.get("tier") or "core" for slot in slots},
            "slot_labels": label_by_key,
            "compatibility": {
                "core": compat,
                "core_missing": [label_by_key.get(key, key) for key in core_missing],
                "slot_coverage": {
                    "supported": len(supported),
                    "applicable": len(applicable),
                },
                "e2e_coverage": {
                    "supported": len(e2e),
                    "exposed": len(exposed_inputs),
                },
            },
            "supported_slots": supported,
            "updream_only_slots": updream_only,
            "adapter_only_slots": adapter_only,
            "neither_slots": neither,
            "output": {
                "binding": slot_statuses.get("save", "missing"),
                "contract": "outputs.%s" % media,
                "content_types": ((std.get("outputs") or {}).get(media) or {}).get("content_types") or [],
                "envelope": "outputs.envelope",
                "envelope_version": ((std.get("outputs") or {}).get("envelope") or {}).get("version"),
            },
            "reserved_slots": sorted(reserved_keys),
            "extension": extension_entry,
        }
        port_entries.append(port_entry)

    used_by = {}
    for entry in port_entries:
        if entry["adapter"]["kind"] == "workflow" and entry["adapter"]["id"]:
            used_by.setdefault(entry["adapter"]["id"], []).append(entry["port"])

    workflow_entries = []
    for workflow in workflows:
        media = workflow.get("type")
        entry = {
            "id": workflow.get("id") or "",
            "name": workflow.get("name") or "",
            "type": media or "",
            "backend": workflow.get("backend") or "",
            "role": "generation" if media in ("image", "video") else "helper",
            "used_by_ports": used_by.get(workflow.get("id"), []),
            "workflow_file": workflow.get("workflow_file") or "",
            "remote_workflow_id": workflow.get("workflow_id") or "",
            "registry_capabilities": (registry.get(workflow.get("id")) or {}).get("capabilities") or {},
        }
        if media in ("image", "video"):
            slots = slot_defs(std, media)
            modes = build_modes(workflow, {})
            statuses, mode_statuses = evaluate_adapter(media, slots, workflow.get("backend"), modes)
            entry.update({
                "slot_statuses": statuses,
                "mode_statuses": mode_statuses,
                "modes": [{"name": mode["name"], "label": mode["label"]} for mode in modes],
                "mapping_keys": mapping_keys_of(workflow, {}),
                "unknown_mapping_keys": [key for key in mapping_keys_of(workflow, {})
                                         if key not in KNOWN_MAPPING_KEYS],
                "slot_coverage": {
                    "supported": len([key for key in statuses
                                      if key not in NON_INPUT_SLOTS
                                      and statuses[key] in SUPPORTED_STATUSES]),
                    "total": len([key for key in statuses if key not in NON_INPUT_SLOTS]),
                },
            })
        workflow_entries.append(entry)

    model_entries = []
    all_models = templates.get("models") or {}
    if all_models:
        # 一个媒体可以有多个 UPdream 模型，逐个登记，便于页面与审计核对
        for model_key in all_models:
            info = model_cache.get(str(model_key))
            if not info:
                continue
            model = info["model"] or {}
            media = str(model.get("type") or "")
            standard = LEGACY_SLOT_KEYS.get(media) or []
            not_exposed = [key for key in standard
                           if key not in info["exposed"] and key not in ("save", "model")]
            model_entries.append({
                "key": info["key"],
                "label": model.get("label") or info["key"],
                "type": media,
                "params": info["params"],
                "standard_slots": sorted(info["exposed"]),
                "unknown_params": info["unknown_params"],
                "not_exposed_slots": not_exposed,
                "defaults": model.get("defaults") or {},
                "value_maps": model.get("value_maps") or {},
            })
    else:
        for media in ("image", "video"):
            info = model_info[media]
            model = info["model"] or {}
            standard = LEGACY_SLOT_KEYS[media]
            not_exposed = [key for key in standard
                           if key not in info["exposed"] and key not in ("save", "model")]
            model_entries.append({
                "key": info["key"],
                "label": model.get("label") or info["key"],
                "type": media,
                "params": info["params"],
                "standard_slots": sorted(info["exposed"]),
                "unknown_params": info["unknown_params"],
                "not_exposed_slots": not_exposed,
                "defaults": model.get("defaults") or {},
                "value_maps": model.get("value_maps") or {},
            })

    return {
        "generated_at": now_iso(),
        "generator": "tools/standards_v1_audit.py",
        "standard": {
            "file": "data/interface_standards.json",
            "version": std.get("version"),
            "schema_version": (std.get("schema") or {}).get("version"),
            "status": (std.get("schema") or {}).get("status"),
            "media": {
                media: {
                    "slot_count": len(slot_defs(std, media)),
                    "slots": [slot["key"] for slot in slot_defs(std, media)],
                    "core_slots": [slot["key"] for slot in slot_defs(std, media)
                                   if slot.get("tier") == "core"],
                    "reserved_slots": [slot["key"] for slot in slot_defs(std, media)
                                       if slot.get("tier") == "reserved"],
                    "tiers": {slot["key"]: slot.get("tier") for slot in slot_defs(std, media)},
                }
                for media in ("image", "video")
            },
            "extension_slots": [slot["key"] for slot in (std.get("extension") or {}).get("slots") or []],
            "outputs": ["image", "video"],
        },
        "summary": {
            "port_count": len(port_entries),
            "enabled_ports": len([entry for entry in port_entries if entry["enabled"]]),
            "ports_by_media": {
                "video": len([entry for entry in port_entries if entry["media"] == "video"]),
                "image": len([entry for entry in port_entries if entry["media"] == "image"]),
            },
            "ports_by_core_compat": {
                level: len([entry for entry in port_entries
                            if entry["compatibility"]["core"] == level])
                for level in ("full", "partial", "missing")
            },
            "workflow_count": len(workflow_entries),
            "generation_workflow_count": len([entry for entry in workflow_entries
                                              if entry["role"] == "generation"]),
            "helper_workflow_count": len([entry for entry in workflow_entries
                                          if entry["role"] == "helper"]),
            "updream_model_count": len(model_entries),
            "extension_wired_ports": len([entry for entry in port_entries
                                          if entry["extension"]["wired"]]),
            "reserved_slot_statuses": {
                slot: {
                    status: len([entry for entry in port_entries
                                 if entry["slot_statuses"].get(slot) == status])
                    for status in sorted({entry["slot_statuses"].get(slot)
                                          for entry in port_entries
                                          if slot in entry["slot_statuses"]})
                }
                for slot in sorted({slot for entry in port_entries
                                    for slot in entry.get("reserved_slots") or []})
            },
        },
        "updream_templates": {
            "selected": templates.get("selected_models") or {},
            "models": model_entries,
        },
        "ports": port_entries,
        "workflows": workflow_entries,
        "findings": [],
        "phase3_recommendations": [
            "端口列表展示：前端读取端口 updream_model 与盘点里的 updream.source，并调整导航顺序（本阶段未做前端改版）。",
            "CLI 首尾帧：seed 与参考视频/音频已接通，first_frame/last_frame 仍需按模型能力补参并验证。",
            "reference_videos 接线：CLI 端口已接住；工作流端口因没有 ref_video_nodes，需更换支持视频输入的工作流后再映射。",
            "扩展区配置化：extra_params 通过 mapping.default_params、extra_media 通过 ref_*_nodes 承接；需要时在映射页提供编辑入口。",
            "输出信封前端消费：管理台与下游可按 envelope.status / media / items 统一解析，旧字段继续兼容。",
        ],
    }


def add_findings(inventory):
    findings = []
    ports = inventory["ports"]
    video_ports = [port for port in ports if port["media"] == "video"]
    image_ports = [port for port in ports if port["media"] == "image"]

    def statuses(slot):
        return {port["port"]: port["slot_statuses"].get(slot, "missing") for port in ports}

    for slot in ("count", "quality"):
        states = statuses(slot) if slot in LEGACY_SLOT_KEYS["image"] else {}
        if states and not any(state in SUPPORTED_STATUSES for state in states.values()):
            findings.append({
                "id": "unwired-%s" % slot,
                "severity": "medium",
                "title": "%s 槽位无适配器支持" % slot,
                "detail": "UPdream 图片模型会传入 %s，但当前所有图片端口都没有对应映射。" % slot,
                "affected": [port["port"] for port in image_ports],
            })

    ref_video = {port["port"]: port["slot_statuses"].get("reference_videos", "missing")
                 for port in video_ports}
    ref_video_missing = [port for port, state in ref_video.items()
                         if state not in SUPPORTED_STATUSES]
    if ref_video_missing:
        findings.append({
            "id": "reference-videos-gap",
            "severity": "medium",
            "title": "工作流端口未接住参考视频",
            "detail": "Seedance 2.5 模板暴露 reference_videos；工作流端口没有 ref_video_nodes，CLI 端口已通过 ref_videos 参数接住。",
            "affected": ref_video_missing,
        })

    derived = [port["port"] for port in video_ports
               if port["slot_statuses"].get("generate_type") == "derived"]
    cli_mapped = [port["port"] for port in video_ports
                  if port["slot_statuses"].get("generate_type") == "mapped"]
    if derived:
        findings.append({
            "id": "generate-type-derived",
            "severity": "medium",
            "title": "generate_type 在工作流端口靠输入推导",
            "detail": "工作流类端口不读取 generate_type，而是按是否带参考图/首尾帧切换模式；CLI 端口才显式传参。",
            "affected": {"derived": derived, "cli_mapped": cli_mapped},
        })

    cli_ports = [port for port in ports if port["adapter"]["kind"] == "cli"]
    if cli_ports:
        findings.append({
            "id": "cli-mapping-limit",
            "severity": "low",
            "title": "CLI 适配器尚未开放首尾帧等槽位",
            "detail": "CLI_MAPPING_SLOTS 已包含参考图/视频/音频、ratio、resolution、duration、generate_type、seed；首尾帧等仍无法从标准层下发。",
            "affected": [port["port"] for port in cli_ports],
        })

    unbound_models = [port["port"] for port in ports
                      if (port.get("updream") or {}).get("source") != "port"]
    if unbound_models:
        findings.append({
            "id": "global-updream-model",
            "severity": "low",
            "title": "UPdream 传入模型默认仍是媒体级选择（端口级可覆盖）",
            "detail": "端口级绑定已可用（port.updream_model）；当前 %d 个端口未绑定，沿用 mapping_templates.selected_models 的媒体级选择。"
                      % len(unbound_models),
            "affected": unbound_models,
        })

    unwired_ext = [port["port"] for port in ports
                   if not (port.get("extension") or {}).get("wired")]
    if unwired_ext:
        findings.append({
            "id": "extension-not-wired",
            "severity": "medium",
            "title": "部分端口未接住“其它”扩展槽",
            "detail": "extra_params 通过 mapping.default_params（或 CLI 模型 params）承接，extra_media 通过参考图/视频/音频节点列表承接；以下端口两条通道都未声明。",
            "affected": unwired_ext,
        })

    audio_ports = []
    for port in video_ports:
        if (port["adapter"]["kind"] == "workflow"
                and port["slot_statuses"].get("audio_capability") == "mapped"):
            audio_ports.append(port["port"])
    if audio_ports:
        findings.append({
            "id": "audio-capability",
            "severity": "low",
            "title": "音频输出能力已声明但未进入 UPdream 模板",
            "detail": "部分 H3 工作流 supports_audio=true，输出带音轨；Seedance 2.5 模板没有 audio_capability 参数，UPdream 侧无法感知。",
            "affected": audio_ports,
        })

    image_edit = []
    for port in image_ports:
        states = port["slot_statuses"]
        if states.get("ratio") == "missing" or states.get("resolution") == "missing":
            image_edit.append(port["port"])
    if image_edit:
        findings.append({
            "id": "image-edit-dimensions",
            "severity": "medium",
            "title": "图片编辑端口不接收比例/分辨率",
            "detail": "8034 与 Qwen 编辑变体没有分辨率节点，输出尺寸跟随参考图；标准层仍会下发 ratio/resolution。",
            "affected": image_edit,
        })

    unused = [entry["id"] for entry in inventory["workflows"]
              if entry["role"] == "generation" and not entry["used_by_ports"]]
    if unused:
        findings.append({
            "id": "unused-workflows",
            "severity": "low",
            "title": "存在未被端口引用的生成工作流",
            "detail": "这些工作流仍在 workflows.json 中，但没有任何端口绑定，迁移时需要决定归档或保留为适配器候选。",
            "affected": unused,
        })

    findings.append({
        "id": "mapping-sources",
        "severity": "low",
        "title": "映射来源已统一读取，运行期已切换",
        "detail": "workflow.mapping、变体 mapping、port.mapping 覆盖由 updream_core.adapters 合并成一份有效映射；proxy_runninghub 已改读适配器，settings.port_workflows 仅作为旧缓存兜底展示。",
        "affected": [port["port"] for port in ports if port["adapter"]["port_mapping_override"]],
    })

    inventory["findings"] = findings
    return inventory


def render_markdown(inventory):
    lines = []
    summary = inventory["summary"]
    standard = inventory["standard"]
    lines.append("# 标准中间层 v1 现状盘点")
    lines.append("")
    lines.append("生成时间：%s  " % inventory["generated_at"])
    lines.append("标准文件：`%s`（version %s / schema %s / %s）  "
                 % (standard["file"], standard["version"],
                    standard["schema_version"], standard["status"]))
    lines.append("数据来源：`workflows.json`、`data/mapping_templates.json`、`data/cli_models.json`")
    lines.append("")
    lines.append("## 1. 总览")
    lines.append("")
    lines.append("- 端口 %d 个（视频 %d / 图片 %d），全部启用 %d 个"
                 % (summary["port_count"], summary["ports_by_media"]["video"],
                    summary["ports_by_media"]["image"], summary["enabled_ports"]))
    lines.append("- 工作流 %d 条（生成 %d / 辅助 %d），UPdream 模型模板 %d 个"
                 % (summary["workflow_count"], summary["generation_workflow_count"],
                    summary["helper_workflow_count"], summary["updream_model_count"]))
    lines.append("- 核心槽位兼容：完整 %d / 部分 %d / 缺失 %d"
                 % (summary["ports_by_core_compat"]["full"],
                    summary["ports_by_core_compat"]["partial"],
                    summary["ports_by_core_compat"]["missing"]))
    lines.append("- “其它”扩展槽已接线端口：%d 个（extra_params / extra_media）"
                 % summary["extension_wired_ports"])
    reserved_states = summary.get("reserved_slot_statuses") or {}
    if reserved_states:
        counts = []
        for slot, states in reserved_states.items():
            text = "/".join("%s %d" % (STATUS_LABEL.get(key, key), value)
                            for key, value in sorted(states.items()))
            counts.append("%s（%s）" % (slot, text))
        lines.append("- 预留槽位状态（不计入缺口）：" + "；".join(counts))
    lines.append("")
    lines.append("核心槽位：视频 = prompt / ratio / resolution / duration / save；"
                 "图片 = prompt / ratio / resolution / save。")
    reserved_notes = []
    for media in ("video", "image"):
        reserved = standard["media"][media].get("reserved_slots") or []
        if reserved:
            reserved_notes.append("%s：%s" % (MEDIA_LABEL[media], "、".join(reserved)))
    if reserved_notes:
        lines.append("预留槽位（tier=reserved）：" + "；".join(reserved_notes)
                     + "。运行时未接线时矩阵显示 R，不计入缺口。")
    lines.append("")

    lines.append("## 2. 端口现状")
    lines.append("")
    lines.append("| 端口 | 媒体 | UPdream 模型 | 适配器 | 后端 | 核心兼容 | 槽位覆盖 | E2E 覆盖 | 关键缺口 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for port in inventory["ports"]:
        gaps = port["updream_only_slots"]
        gap_text = "、".join(gaps[:4]) + (" 等" if len(gaps) > 4 else "") if gaps else "—"
        compat = port["compatibility"]
        lines.append("| %s | %s | %s | %s | %s | %s | %d/%d | %d/%d | %s |" % (
            port["port"], MEDIA_LABEL[port["media"]],
            port["updream"]["model"] or "—",
            port["adapter"]["name"] or "—",
            BACKEND_LABEL.get(port["adapter"]["backend"], port["adapter"]["backend"] or "—"),
            COMPAT_LABEL[compat["core"]],
            compat["slot_coverage"]["supported"], compat["slot_coverage"]["applicable"],
            compat["e2e_coverage"]["supported"], compat["e2e_coverage"]["exposed"],
            gap_text,
        ))
    lines.append("")

    for media in ("video", "image"):
        media_ports = [port for port in inventory["ports"] if port["media"] == media]
        if not media_ports:
            continue
        slots = inventory["standard"]["media"][media]["slots"]
        labels = media_ports[0]["slot_labels"]
        lines.append("## %d. %s端口槽位矩阵" % (3 if media == "video" else 4, MEDIA_LABEL[media]))
        lines.append("")
        lines.append("| 槽位 | " + " | ".join(port["port"] for port in media_ports) + " |")
        lines.append("| --- | " + " | ".join("---" for _ in media_ports) + " |")
        for key in slots:
            label = labels.get(key, key)
            if (inventory["standard"]["media"][media].get("tiers") or {}).get(key) == "reserved":
                label += "（预留）"
            row = [label]
            for port in media_ports:
                row.append(SYMBOL.get(port["slot_statuses"].get(key, "missing"), "?"))
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")
        lines.append("图例：Y 已映射 / M 按模式（部分模式支持）/ D 自动推导 / P 平台输出 / "
                     "R 预留（不计入缺口）/ - 未支持 / n/a 不需要 / ? 未声明 / ext 外部选择")
        lines.append("")

    lines.append("## 5. UPdream 传入模板")
    lines.append("")
    lines.append("| 模型 | 类型 | 参数数 | 可映射标准槽位 | 未暴露的标准槽位 | 未知参数 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for model in inventory["updream_templates"]["models"]:
        lines.append("| %s | %s | %d | %s | %s | %s |" % (
            model["key"], MEDIA_LABEL.get(model["type"], model["type"]),
            len(model["params"]),
            "、".join(model["standard_slots"]) or "—",
            "、".join(model["not_exposed_slots"]) or "—",
            "、".join(model["unknown_params"]) or "—",
        ))
    lines.append("")

    lines.append("## 6. 工作流清单")
    lines.append("")
    lines.append("| 工作流 | 类型 | 后端 | 使用端口 | 角色 | 备注 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for workflow in inventory["workflows"]:
        note = ""
        if workflow["role"] == "helper":
            note = "超分/插帧等辅助链路"
        elif not workflow["used_by_ports"]:
            note = "未被任何端口引用"
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            workflow["id"], workflow["type"],
            BACKEND_LABEL.get(workflow["backend"], workflow["backend"]),
            "、".join(workflow["used_by_ports"]) or "—",
            "生成" if workflow["role"] == "generation" else "辅助",
            note or "—",
        ))
    lines.append("")

    lines.append("## 7. 关键发现")
    lines.append("")
    for index, finding in enumerate(inventory["findings"], 1):
        severity = {"high": "高", "medium": "中", "low": "低"}.get(finding["severity"],
                                                                   finding["severity"])
        lines.append("%d. **[%s] %s** — %s" % (index, severity, finding["title"],
                                                finding["detail"]))
    lines.append("")

    lines.append("## 8. 后续建议")
    lines.append("")
    for item in inventory["phase3_recommendations"]:
        lines.append("- %s" % item)
    lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="标准中间层 v1 审计")
    parser.add_argument("--check", action="store_true", help="只校验，不写盘点文件")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    std = load_json(STANDARD_FILE)
    templates = load_json(TEMPLATES_FILE, {})
    workflows_doc = load_json(WORKFLOWS_FILE, {})
    cli_doc = load_json(CLI_MODELS_FILE, {})

    if not std:
        print("[FAIL] 无法读取 %s" % STANDARD_FILE)
        return 2

    errors, warnings = validate_standards(std)
    if errors:
        print("[FAIL] 标准文件校验失败：")
        for error in errors:
            print("  - %s" % error)
        return 1
    if warnings:
        print("[WARN] 标准文件提示：")
        for warning in warnings:
            print("  - %s" % warning)

    inventory = build_inventory(std, templates, workflows_doc, cli_doc)
    inventory["standard"]["validation"] = {"errors": errors, "warnings": warnings}
    add_findings(inventory)

    if args.check:
        print("[OK] 标准文件校验通过；端口 %d / 工作流 %d / 模型 %d"
              % (inventory["summary"]["port_count"],
                 inventory["summary"]["workflow_count"],
                 inventory["summary"]["updream_model_count"]))
        return 0

    with INVENTORY_JSON.open("w", encoding="utf-8") as fh:
        json.dump(inventory, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    INVENTORY_MD.write_text(render_markdown(inventory), encoding="utf-8")

    compat = inventory["summary"]["ports_by_core_compat"]
    print("[OK] 标准 v1 校验通过")
    print("     端口 %d（视频 %d / 图片 %d），核心兼容：完整 %d / 部分 %d / 缺失 %d"
          % (inventory["summary"]["port_count"],
             inventory["summary"]["ports_by_media"]["video"],
             inventory["summary"]["ports_by_media"]["image"],
             compat["full"], compat["partial"], compat["missing"]))
    print("     工作流 %d，UPdream 模型 %d，发现 %d 条"
          % (inventory["summary"]["workflow_count"],
             inventory["summary"]["updream_model_count"],
             len(inventory["findings"])))
    print("     已写入 %s" % INVENTORY_JSON.relative_to(ROOT))
    print("     已写入 %s" % INVENTORY_MD.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
