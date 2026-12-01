"""适配器契约：把端口收敛成「一个适配器目标 + 一份有效映射」。

第 2 阶段的双轨读法：
- 端口只声明 adapter_kind（workflow / cli）+ adapter_id，后端与工作流由候选解析；
- workflow.mapping、变体 mapping、port.mapping 覆盖、CLI slot_map 在本模块合并；
- 标准槽位的能力状态由同一套规则产出，供管理台与审计脚本共用。

第 3 阶段起运行时（proxy_runninghub.py）也改读本模块，运行期与管理台
共用同一套合并与变体选择规则；旧字段与对外响应保持不变。
"""

from . import cli_models, schema, workflow_repo

KIND_WORKFLOW = "workflow"
KIND_CLI = "cli"

SUPPORTED_STATUSES = frozenset({"mapped", "derived", "implied", "conditional"})
RESERVED_STATUS = "reserved"
SLOT_TIERS = ("core", "reserved")
EXTENSION_KEYS = ("extra_params", "extra_media")
EXTRA_MEDIA_TARGETS = {
    "image": "ref_image_nodes",
    "video": "ref_video_nodes",
    "audio": "ref_audio_nodes",
}


def port_media(port):
    return "image" if (port or {}).get("type") == "image" else "video"


def standard_slots(standards, media):
    block = ((standards or {}).get("media") or {}).get(media) or {}
    return [slot for slot in block.get("slots") or []
            if isinstance(slot, dict) and str(slot.get("key") or "").strip()]


def extension_slots(standards):
    """标准「其它」扩展区槽位定义（extra_params / extra_media）。"""
    block = (standards or {}).get("extension") or {}
    return [slot for slot in block.get("slots") or []
            if isinstance(slot, dict) and str(slot.get("key") or "").strip()]


def extension_capability(standards, mapping=None, backend="", profile=None):
    """扩展区能力：extra_params / extra_media 是否被当前适配器接住。

    extra_params: 工作流写入 mapping.default_params（nodeId -> 固定值）；
                  CLI 使用模型档案 params（提交时作为额外参数）。
    extra_media:  按媒体类型落到 ref_image_nodes / ref_video_nodes / ref_audio_nodes；
                  CLI 只接图片参考（slot_map.images），视频/音频不转发。
    """
    mapping = mapping or {}
    profile = profile or {}
    keys = [str(slot.get("key") or "") for slot in extension_slots(standards)]

    default_params = mapping.get("default_params")
    if isinstance(default_params, dict) and default_params:
        param_targets = sorted(str(key) for key in default_params)
        param_status = "mapped"
    elif backend == KIND_CLI and (profile.get("params") or {}):
        param_targets = sorted(str(key) for key in (profile.get("params") or {}))
        param_status = "mapped"
    else:
        param_targets = []
        param_status = "missing"

    media_targets = {}
    for media, key in EXTRA_MEDIA_TARGETS.items():
        nodes = [str(node) for node in (mapping.get(key) or []) if str(node).strip()]
        if nodes:
            media_targets[media] = nodes
    if backend == KIND_CLI and "image" not in media_targets:
        images_param = (profile.get("slot_map") or {}).get("images")
        if images_param:
            media_targets["image"] = [str(images_param)]
    media_status = ("mapped" if len(media_targets) >= len(EXTRA_MEDIA_TARGETS)
                    else "conditional" if media_targets else "missing")

    capabilities = {
        "extra_params": {"status": param_status, "targets": param_targets},
        "extra_media": {"status": media_status, "targets": media_targets},
    }
    return {
        "slots": keys,
        "capabilities": capabilities,
        "wired": any(item["status"] in SUPPORTED_STATUSES
                     for item in capabilities.values()),
    }


def _tier_status(slot, status):
    """预留槽未接线时统一输出 reserved，与核心槽的 missing 区分。"""
    if status == "missing" and str((slot or {}).get("tier") or "") == "reserved":
        return RESERVED_STATUS
    return status


def workflow_mapping(workflow):
    return dict((workflow or {}).get("mapping") or {})


def port_mapping(port):
    mapping = (port or {}).get("mapping")
    return dict(mapping) if isinstance(mapping, dict) else {}


def effective_mapping(workflow, override=None):
    """工作流基线 + 端口覆盖；与旧 _apply_port_mapping 的浅合并完全一致。"""
    merged = workflow_mapping(workflow)
    merged.update(override or {})
    return merged


def apply_port_mapping(workflow, override=None):
    """工作流浅拷贝 + 端口 mapping 覆盖；无工作流或无覆盖时原样返回。"""
    if not workflow:
        return workflow
    override = dict(override or {})
    if not override:
        return workflow
    merged = dict(workflow)
    merged["mapping"] = effective_mapping(workflow, override)
    return merged


def select_variant_group(workflows, workflow, selection):
    """H3 变体组：按运行时模式选具体变体；直接绑定的变体优先。"""
    if not workflow:
        return workflow
    group = workflow.get("variant_group")
    if group not in ("local_h3", "cloud_h3"):
        return workflow
    if (workflow.get("variant") or "standard") != "standard":
        return workflow
    if not selection:
        return workflow
    for cand in workflows or []:
        if (cand.get("variant_group") == group
                and (cand.get("variant") or "standard") == selection):
            return cand
    for cand in workflows or []:
        if (cand.get("variant_group") == group
                and (cand.get("variant") or "standard") == "standard"):
            return cand
    return workflow


def local_image_variant(workflow, mode, override=None):
    """本地图片变体合并：与运行时 dict(workflow) + update(variant) 同构。"""
    variant = dict(workflow or {})
    variant.update(((workflow or {}).get("variants") or {}).get(mode) or {})
    override = dict(override or {})
    if override:
        mapping = dict(variant.get("mapping") or {})
        mapping.update(override)
        variant["mapping"] = mapping
    return variant


def workflow_modes(workflow, override=None):
    """默认模式与每个变体的有效映射。

    变体语义与运行时一致：变体自带 mapping 时整体替换基线，否则继承基线；
    端口覆盖最后再浅合并进每个模式。
    """
    override = dict(override or {})
    base = workflow_mapping(workflow)
    modes = [{
        "name": "default",
        "label": "默认",
        "workflow_id": (workflow or {}).get("id", ""),
        "mapping": effective_mapping(workflow, override),
    }]
    for name, variant in ((workflow or {}).get("variants") or {}).items():
        if not isinstance(variant, dict):
            continue
        mapping = dict(variant.get("mapping") or {}) if "mapping" in variant \
            else dict(base)
        mapping.update(override)
        modes.append({
            "name": str(name),
            "label": str(name),
            "workflow_id": (workflow or {}).get("id", ""),
            "mapping": mapping,
        })
    return modes


def cli_mappings(profile, port):
    """返回 (模型默认, 端口覆盖, 有效) 三份 CLI 映射。"""
    raw = (profile or {}).get("slot_map") or {}
    model_mapping = {}
    for source, slot in (("images", "reference_images"),
                         ("videos", "reference_videos"),
                         ("audios", "reference_audios")):
        if raw.get(source):
            model_mapping[slot] = str(raw[source])
    for key in ("ratio", "resolution", "duration", "generate_type", "seed"):
        if raw.get(key):
            model_mapping[key] = str(raw[key])
    port_map = {}
    for slot, param in ((port or {}).get("cli_mapping") or {}).items():
        if slot in schema.CLI_MAPPING_SLOTS:
            port_map[slot] = str(param or "").strip()
    effective = dict(model_mapping)
    for slot, value in port_map.items():
        if value:
            effective[slot] = value
        else:
            # 空字符串是显式清除：连模型默认也一起移除
            effective.pop(slot, None)
    return model_mapping, port_map, effective


def runtime_cli_slot_map(profile, port_cli_mapping=None):
    """运行期 CLI slot_map：基座 + 端口覆盖；空字符串表示显式清除。"""
    slot_map = dict((profile or {}).get("slot_map") or {})
    _, port_map, effective = cli_mappings(
        profile, {"cli_mapping": dict(port_cli_mapping or {})})
    runtime_keys = {"reference_images": "images",
                    "reference_videos": "videos",
                    "reference_audios": "audios"}
    for slot, param in effective.items():
        if slot == "prompt":
            continue
        slot_map[runtime_keys.get(slot, slot)] = param
    for slot, param in port_map.items():
        if not param:
            slot_map.pop(runtime_keys.get(slot, slot), None)
    return slot_map


def slot_status(key, mapping, backend, profile=None, port_cli_mapping=None):
    """单个标准槽位在当前适配器下的能力状态（与 v1 盘点规则一致）。"""
    mapping = mapping or {}
    profile = profile or {}
    if key == "model":
        return "external"

    if backend == "comfyui":
        if key == "prompt":
            return "mapped" if mapping.get("prompt_node") and mapping.get("prompt_field") else "missing"
        if key == "negative_prompt":
            return "missing"
        if key == "reference_images":
            return "mapped" if mapping.get("ref_image_nodes") else "missing"
        if key == "reference_videos":
            return "mapped" if mapping.get("ref_video_nodes") else "missing"
        if key == "reference_audios":
            return "mapped" if mapping.get("ref_audio_nodes") else "missing"
        if key in ("mask", "first_frame", "last_frame"):
            return "missing"
        if key == "size":
            return "derived" if mapping.get("dimension_node") else "missing"
        if key == "ratio":
            return "mapped" if (mapping.get("resolution_node")
                                or mapping.get("dimension_node")) else "missing"
        if key == "resolution":
            return "mapped" if (mapping.get("resolution_node")
                                or mapping.get("dimension_node")) else "missing"
        if key == "quality":
            return "missing"
        if key == "megapixels":
            return "mapped" if (mapping.get("resolution_node")
                                or mapping.get("dimension_node")
                                or mapping.get("megapixels_field")) else "missing"
        if key == "count":
            return "missing"
        if key == "seed":
            return "mapped" if mapping.get("seed_node") and mapping.get("seed_field") else "missing"
        if key == "duration":
            return "mapped" if mapping.get("duration_node") and mapping.get("duration_field") else "missing"
        if key == "fps":
            if str(mapping.get("duration_unit") or "").lower() == "frames":
                return "mapped" if mapping.get("fps") else "derived"
            return "not_required"
        if key == "generate_type":
            return "derived"
        if key == "audio_capability":
            return "mapped" if mapping.get("supports_audio") else "not_declared"
        if key == "save":
            return "mapped" if mapping.get("save_node") else "implied"
        return "missing"

    if backend == "runninghub":
        if key == "prompt":
            return "mapped" if mapping.get("prompt_node") and mapping.get("prompt_field") else "missing"
        if key == "negative_prompt":
            return "missing"
        if key == "reference_images":
            return "mapped" if mapping.get("ref_image_nodes") else "missing"
        if key == "reference_videos":
            return "mapped" if mapping.get("ref_video_nodes") else "missing"
        if key == "reference_audios":
            return "mapped" if mapping.get("ref_audio_nodes") else "missing"
        if key in ("mask", "first_frame", "last_frame", "size"):
            return "missing"
        if key == "ratio":
            return "mapped" if mapping.get("resolution_node") else "missing"
        if key == "resolution":
            if mapping.get("resolution_node") and (
                    mapping.get("resolution_field")
                    or mapping.get("resolution_mp_field")
                    or mapping.get("megapixels_node")):
                return "mapped"
            return "missing"
        if key == "quality":
            return "mapped" if (mapping.get("quality_field")
                                or mapping.get("quality_node")) else "missing"
        if key == "megapixels":
            return "mapped" if (mapping.get("megapixels_node")
                                or mapping.get("resolution_mp_field")) else "missing"
        if key == "count":
            return "missing"
        if key == "seed":
            return "mapped" if mapping.get("seed_node") and mapping.get("seed_field") else "missing"
        if key == "duration":
            return "mapped" if mapping.get("duration_node") and mapping.get("duration_field") else "missing"
        if key == "fps":
            if str(mapping.get("duration_unit") or "").lower() == "frames":
                return "mapped" if mapping.get("fps") else "derived"
            return "not_required"
        if key == "generate_type":
            return "derived"
        if key == "audio_capability":
            return "mapped" if mapping.get("supports_audio") else "not_declared"
        if key == "save":
            return "implied"
        return "missing"

    if backend == "cli":
        effective = dict(profile.get("slot_map") or {})
        for source, slot in (("images", "reference_images"),
                             ("videos", "reference_videos"),
                             ("audios", "reference_audios")):
            if effective.get(source):
                effective[slot] = effective[source]
        effective.update(port_cli_mapping or {})
        if key == "prompt":
            return "mapped"
        if key in ("reference_images", "reference_videos", "reference_audios",
                   "ratio", "resolution", "duration", "generate_type", "seed"):
            return "mapped" if effective.get(key) else "missing"
        if key == "save":
            return "implied"
        if key == "fps":
            return "not_required"
        if key == "audio_capability":
            return "mapped" if "supports_audio" in profile else "not_declared"
        return "missing"

    return "missing"


def evaluate_slots(slots, backend, modes, profile=None, port_cli_mapping=None):
    """逐模式评估槽位状态，并给出聚合状态。"""
    mode_statuses = {}
    for mode in modes:
        statuses = {}
        for slot in slots:
            statuses[slot["key"]] = _tier_status(slot, slot_status(
                slot["key"], mode["mapping"], backend, profile, port_cli_mapping))
        mode_statuses[mode["name"]] = statuses

    aggregate = {}
    for slot in slots:
        key = slot["key"]
        values = [mode_statuses[name][key] for name in mode_statuses]
        aggregate[key] = values[0] if len(set(values)) == 1 else "conditional"
    return aggregate, mode_statuses


def resolve_static_target(port):
    """配置层的静态适配器目标：本地 → 云端 → CLI，不做存在性检查。"""
    backends = (port or {}).get("backends") or {}
    defaults = (port or {}).get("default_workflow") or {}
    if backends.get("local") and defaults.get("local"):
        return KIND_WORKFLOW, defaults["local"], "local"
    if backends.get("cloud") and defaults.get("cloud"):
        return KIND_WORKFLOW, defaults["cloud"], "cloud"
    if backends.get("cli"):
        return KIND_CLI, ((port or {}).get("cli_model") or {}).get("model") or "", "cli"
    return KIND_WORKFLOW, defaults.get("local") or defaults.get("cloud") or "", ""


def build_candidates(data, port):
    """映射页可选适配器：只列已存在的工作流/CLI 模型，本地 > 云端 > CLI。"""
    out = []
    defaults = (port or {}).get("default_workflow") or {}
    backends = (port or {}).get("backends") or {}
    for kind in ("local", "cloud"):
        workflow_id = str(defaults.get(kind) or "").strip()
        if not workflow_id:
            continue
        wf = workflow_repo.find(data, workflow_id)
        if not wf:
            continue
        out.append({
            "value": "%s:%s" % (kind, workflow_id),
            "kind": kind,
            "id": workflow_id,
            "name": wf.get("name") or workflow_id,
            "type": wf.get("type") or (port or {}).get("type") or "video",
            "backend": wf.get("backend") or ("comfyui" if kind == "local" else "runninghub"),
            "endpoint_type": wf.get("endpoint_type") or "",
            "mode": "comfy_local" if kind == "local" else "runninghub_app",
            "enabled": bool(backends.get(kind)),
        })
    model_key = str(((port or {}).get("cli_model") or {}).get("model") or "").strip()
    if model_key:
        profile = cli_models.get_model(model_key) or {}
        out.append({
            "value": "cli:%s" % model_key,
            "kind": "cli",
            "id": model_key,
            "name": profile.get("label") or model_key,
            "type": profile.get("type") or (port or {}).get("type") or "video",
            "backend": "cli",
            "endpoint_type": "",
            "mode": "cli",
            "enabled": bool(backends.get("cli")),
        })
    return out


def select_candidate(candidates, requested=""):
    requested = str(requested or "").strip()
    chosen = next((item for item in candidates if item["value"] == requested), None)
    if chosen is None:
        chosen = next((item for item in candidates if item["enabled"]), None) \
            or (candidates[0] if candidates else None)
    return chosen


def select_updream_model(port, models, selected=None):
    """端口级 UPdream 模型：端口绑定 > 媒体级选择 > 首个同类型模型。

    返回 {"key", "model", "source"}；source 为 port / media / default / none。
    """
    media = port_media(port)
    media_models = [(str(key), item) for key, item in (models or {}).items()
                    if isinstance(item, dict)
                    and str(item.get("type") or "") == media]
    bound = str((port or {}).get("updream_model") or "").strip()
    if bound:
        for key, item in media_models:
            if key == bound:
                return {"key": key, "model": item, "source": "port"}
    pick = str((selected or {}).get(media) or "").strip()
    for key, item in media_models:
        if key == pick:
            return {"key": key, "model": item, "source": "media"}
    if media_models:
        return {"key": media_models[0][0], "model": media_models[0][1],
                "source": "default"}
    return {"key": "", "model": {}, "source": "none"}


def legacy_port_workflow(data, port):
    """旧版 settings.port_workflows 缓存：只做兜底展示，不参与映射合并。"""
    pinned = str((((data or {}).get("settings") or {}).get("port_workflows") or {})
                 .get(str((port or {}).get("id") or "")) or "")
    if not pinned:
        return {"workflow_id": "", "exists": False, "used": False}
    return {"workflow_id": pinned,
            "exists": bool(workflow_repo.find(data, pinned)),
            "used": False}


def describe_adapter(data, port, standards, requested=""):
    """端口的适配器契约：kind / id / backend / 有效映射 / 模式 / 槽位能力。"""
    media = port_media(port)
    slots = standard_slots(standards, media)
    override = port_mapping(port)
    candidates = build_candidates(data, port)
    chosen = select_candidate(candidates, requested) if candidates else None
    legacy = legacy_port_workflow(data, port)

    if chosen is None and legacy["exists"]:
        legacy_wf = workflow_repo.find(data, legacy["workflow_id"]) or {}
        chosen = {
            "value": "legacy:%s" % legacy["workflow_id"],
            "kind": "legacy",
            "id": legacy["workflow_id"],
            "name": legacy_wf.get("name") or legacy["workflow_id"],
            "type": legacy_wf.get("type") or port.get("type") or "video",
            "backend": legacy_wf.get("backend") or "",
            "endpoint_type": legacy_wf.get("endpoint_type") or "",
            "mode": "legacy",
            "enabled": True,
        }
        legacy["used"] = True

    descriptor = {
        "port_id": str(port.get("id") or ""),
        "media": media,
        "protocol": port.get("protocol") or "",
        "kind": "",
        "adapter_id": "",
        "name": "",
        "backend": "",
        "scope": "",
        "ready": False,
        "exists": False,
        "selected": chosen["value"] if chosen else "",
        "workflow_mapping": {},
        "port_mapping": dict(override),
        "effective_mapping": {},
        "modes": [],
        "cli": {"model_mapping": {}, "port_mapping": {}, "effective": {}},
        "slot_capabilities": {},
        "legacy_port_workflow": legacy,
        "warnings": [],
    }
    if chosen is None:
        descriptor["slot_capabilities"] = {
            slot["key"]: {"status": _tier_status(slot, "missing"), "supported": False,
                          "tier": slot.get("tier") or "core", "modes": {}}
            for slot in slots
        }
        descriptor["extension"] = extension_capability(standards, {}, "")
        return descriptor

    if chosen["kind"] == "cli":
        profile = cli_models.get_model(chosen["id"]) or {}
        model_mapping, cli_port_mapping, cli_effective = cli_mappings(profile, port)
        modes = [{"name": "default", "label": "默认", "workflow_id": "",
                  "mapping": {}}]
        aggregate, mode_statuses = evaluate_slots(
            slots, "cli", modes, profile=profile,
            port_cli_mapping=port.get("cli_mapping") or {})
        descriptor.update({
            "kind": KIND_CLI,
            "adapter_id": chosen["id"],
            "name": chosen["name"],
            "backend": "cli",
            "scope": "cli",
            "ready": bool(chosen["enabled"]),
            "exists": True,
            "modes": modes,
            "cli": {"model_mapping": model_mapping,
                    "port_mapping": cli_port_mapping,
                    "effective": cli_effective},
        })
    else:
        workflow = workflow_repo.find(data, chosen["id"]) or {}
        backend = workflow.get("backend") or chosen.get("backend") or ""
        modes = workflow_modes(workflow, override) if workflow else []
        aggregate, mode_statuses = (evaluate_slots(slots, backend, modes)
                                    if modes else ({}, {}))
        descriptor.update({
            "kind": KIND_WORKFLOW,
            "adapter_id": chosen["id"],
            "name": chosen["name"],
            "backend": backend,
            "scope": chosen["kind"],
            "ready": bool(chosen["enabled"]),
            "exists": bool(workflow),
            "workflow_mapping": workflow_mapping(workflow),
            "effective_mapping": effective_mapping(workflow, override),
            "modes": modes,
        })
        if legacy["workflow_id"] and legacy["workflow_id"] != chosen["id"]:
            descriptor["warnings"].append(
                "settings.port_workflows 仍指向 %s；以端口绑定 %s 为准"
                % (legacy["workflow_id"], chosen["id"]))

    descriptor["slot_capabilities"] = {
        slot["key"]: {
            "status": aggregate.get(slot["key"], "missing"),
            "supported": aggregate.get(slot["key"]) in SUPPORTED_STATUSES,
            "tier": slot.get("tier") or "core",
            "modes": {name: statuses.get(slot["key"], "missing")
                      for name, statuses in mode_statuses.items()},
        }
        for slot in slots
    }
    if descriptor["kind"] == KIND_CLI:
        descriptor["extension"] = extension_capability(standards, {}, "cli", profile)
    else:
        descriptor["extension"] = extension_capability(
            standards, descriptor.get("effective_mapping") or {},
            backend=descriptor.get("backend") or "")
    return descriptor
