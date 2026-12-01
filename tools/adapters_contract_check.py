#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""适配器契约对照测试（第 2 阶段）。

用第 1 阶段冻结的旧逻辑作为参照，逐端口比较 updream_core.adapters 的输出：
- 适配器候选列表与静态目标；
- workflow.mapping / 变体 mapping / port.mapping 的合并结果；
- CLI 模型默认、端口覆盖与有效映射；
- 运行期映射/变体合并/CLI slot_map 与旧 proxy 逻辑逐键一致；
- 端口级 UPdream 模型选择（端口绑定 > 媒体级 > 首个）；
- 槽位能力状态与 standards_v1_inventory.json 的基线一致；
- 每个标准槽位都带 core / reserved 分级。

用法：
  python tools/adapters_contract_check.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from updream_core import adapters  # noqa: E402
from updream_core import envelope  # noqa: E402

WORKFLOWS_FILE = ROOT / "workflows.json"
STANDARD_FILE = ROOT / "data" / "interface_standards.json"
INVENTORY_FILE = ROOT / "data" / "standards_v1_inventory.json"
TEMPLATE_FILE = ROOT / "data" / "mapping_templates.json"

FAILURES = []
CHECKS = 0


def load_json(path, default=None):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def check(label, actual, expected):
    global CHECKS
    CHECKS += 1
    if actual != expected:
        FAILURES.append("%s\n  expected: %r\n  actual:   %r"
                        % (label, expected, actual))


# ---------------- 旧逻辑参照实现（冻结自第 1 阶段代码） ----------------

def legacy_candidates(port, data):
    out = []
    defaults = port.get("default_workflow") or {}
    backends = port.get("backends") or {}
    workflows = data.get("workflows") or []
    for kind in ("local", "cloud"):
        workflow_id = str(defaults.get(kind) or "").strip()
        if not workflow_id:
            continue
        wf = next((item for item in workflows if item.get("id") == workflow_id), None)
        if not wf:
            continue
        out.append({
            "value": "%s:%s" % (kind, workflow_id),
            "kind": kind,
            "id": workflow_id,
            "name": wf.get("name") or workflow_id,
            "type": wf.get("type") or port.get("type") or "video",
            "backend": wf.get("backend") or ("comfyui" if kind == "local" else "runninghub"),
            "endpoint_type": wf.get("endpoint_type") or "",
            "mode": "comfy_local" if kind == "local" else "runninghub_app",
            "enabled": bool(backends.get(kind)),
        })
    model_key = str((port.get("cli_model") or {}).get("model") or "").strip()
    if model_key:
        from updream_core import cli_models
        profile = cli_models.get_model(model_key) or {}
        out.append({
            "value": "cli:%s" % model_key,
            "kind": "cli",
            "id": model_key,
            "name": profile.get("label") or model_key,
            "type": profile.get("type") or port.get("type") or "video",
            "backend": "cli",
            "endpoint_type": "",
            "mode": "cli",
            "enabled": bool(backends.get("cli")),
        })
    return out


def legacy_select(candidates, requested=""):
    requested = str(requested or "").strip()
    chosen = next((item for item in candidates if item["value"] == requested), None)
    if chosen is None:
        chosen = next((item for item in candidates if item["enabled"]), None) \
            or (candidates[0] if candidates else None)
    return chosen


def legacy_modes(workflow, port_mapping):
    modes = [{
        "name": "default",
        "label": "默认",
        "workflow_id": workflow.get("id", ""),
        "mapping": dict(workflow.get("mapping") or {}),
    }]
    for name, variant in (workflow.get("variants") or {}).items():
        if not isinstance(variant, dict):
            continue
        if "mapping" in variant:
            mapping = dict(variant.get("mapping") or {})
        else:
            mapping = dict(workflow.get("mapping") or {})
        modes.append({
            "name": str(name),
            "label": str(name),
            "workflow_id": workflow.get("id", ""),
            "mapping": mapping,
        })
    for mode in modes:
        mode["mapping"].update(port_mapping or {})
    return modes


def legacy_cli(profile, port):
    from updream_core import schema
    raw = profile.get("slot_map") or {}
    model_mapping = {}
    for source, slot in (("images", "reference_images"),
                         ("videos", "reference_videos"),
                         ("audios", "reference_audios")):
        if raw.get(source):
            model_mapping[slot] = str(raw[source])
    for key in ("ratio", "resolution", "duration", "generate_type", "seed"):
        if raw.get(key):
            model_mapping[key] = str(raw[key])
    port_mapping = {}
    for slot, param in (port.get("cli_mapping") or {}).items():
        if slot in schema.CLI_MAPPING_SLOTS and str(param or "").strip():
            port_mapping[slot] = str(param).strip()
    return model_mapping, port_mapping, {**model_mapping, **port_mapping}


def legacy_target(port):
    backends = port.get("backends") or {}
    defaults = port.get("default_workflow") or {}
    if backends.get("local") and defaults.get("local"):
        return "workflow", defaults["local"], "local"
    if backends.get("cloud") and defaults.get("cloud"):
        return "workflow", defaults["cloud"], "cloud"
    if backends.get("cli"):
        return "cli", (port.get("cli_model") or {}).get("model") or "", "cli"
    return "workflow", defaults.get("local") or defaults.get("cloud") or "", ""


def legacy_apply_port_mapping(workflow, override):
    if not workflow:
        return workflow
    if not override:
        return workflow
    merged = dict(workflow)
    merged["mapping"] = {**(workflow.get("mapping") or {}), **override}
    return merged


def legacy_refine_variant(workflows, workflow, selection):
    if not workflow:
        return workflow
    group = workflow.get("variant_group")
    if group not in ("local_h3", "cloud_h3"):
        return workflow
    if (workflow.get("variant") or "standard") != "standard":
        return workflow
    if selection:
        for cand in workflows:
            if (cand.get("variant_group") == group
                    and (cand.get("variant") or "standard") == selection):
                return cand
        for cand in workflows:
            if (cand.get("variant_group") == group
                    and (cand.get("variant") or "standard") == "standard"):
                return cand
    return workflow


def legacy_local_image_variant(workflow, mode, override):
    variant = dict(workflow or {})
    variant.update((workflow.get("variants") or {}).get(mode) or {})
    if override:
        mapping = dict(variant.get("mapping") or {})
        mapping.update(override)
        variant["mapping"] = mapping
    return variant


def legacy_cli_slot_map(profile, port_cli_mapping):
    slot_map = dict(profile.get("slot_map") or {})
    runtime_keys = {"reference_images": "images",
                    "reference_videos": "videos",
                    "reference_audios": "audios"}
    for slot, param in (port_cli_mapping or {}).items():
        runtime_key = runtime_keys.get(slot, slot)
        if (runtime_key in ("images", "videos", "audios", "ratio", "resolution",
                            "duration", "generate_type", "seed")
                and str(param or "").strip()):
            slot_map[runtime_key] = str(param).strip()
    return slot_map


def legacy_pick_updream(port, models, selected):
    media = "image" if port.get("type") == "image" else "video"
    media_models = [(str(key), item or {}) for key, item in (models or {}).items()
                    if (item or {}).get("type") == media]
    bound = str(port.get("updream_model") or "").strip()
    if bound:
        for key, _item in media_models:
            if key == bound:
                return key
    pick = str((selected or {}).get(media) or "")
    for key, _item in media_models:
        if key == pick:
            return key
    return media_models[0][0] if media_models else ""


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    data = load_json(WORKFLOWS_FILE, {})
    standards = load_json(STANDARD_FILE, {})
    inventory = load_json(INVENTORY_FILE, {})
    templates = load_json(TEMPLATE_FILE, {})
    baseline = {str(item.get("port")): item for item in inventory.get("ports") or []}

    ports = sorted(data.get("ports") or [], key=lambda item: str(item.get("id") or ""))
    if not ports:
        print("[FAIL] workflows.json 没有端口")
        return 1

    for port in ports:
        port_id = str(port.get("id") or "")
        port_map = adapters.port_mapping(port)
        desc = adapters.describe_adapter(data, port, standards)
        legacy_kind, legacy_id, legacy_scope = legacy_target(port)

        check("%s adapter_kind" % port_id, desc["kind"], legacy_kind)
        check("%s adapter_id" % port_id, desc["adapter_id"], legacy_id)
        check("%s adapter_scope" % port_id, desc["scope"], legacy_scope)
        check("%s candidates" % port_id,
              adapters.build_candidates(data, port),
              legacy_candidates(port, data))
        check("%s selected" % port_id,
              adapters.select_candidate(adapters.build_candidates(data, port)),
              legacy_select(legacy_candidates(port, data)))

        if desc["kind"] == "cli":
            from updream_core import cli_models
            profile = cli_models.get_model(desc["adapter_id"]) or {}
            model_map, cli_port_map, cli_effective = legacy_cli(profile, port)
            check("%s cli_model_mapping" % port_id,
                  desc["cli"]["model_mapping"], model_map)
            check("%s cli_port_mapping" % port_id,
                  desc["cli"]["port_mapping"], cli_port_map)
            check("%s cli_effective" % port_id,
                  desc["cli"]["effective"], cli_effective)
        else:
            workflow = next((item for item in data.get("workflows") or []
                             if item.get("id") == desc["adapter_id"]), None)
            if workflow:
                check("%s workflow_mapping" % port_id,
                      desc["workflow_mapping"], dict(workflow.get("mapping") or {}))
                check("%s port_mapping" % port_id, desc["port_mapping"], port_map)
                check("%s effective_mapping" % port_id,
                      desc["effective_mapping"],
                      adapters.effective_mapping(workflow, port_map))
                check("%s modes" % port_id,
                      desc["modes"], legacy_modes(workflow, port_map))
                check("%s apply_port_mapping empty" % port_id,
                      adapters.apply_port_mapping(workflow, {}),
                      legacy_apply_port_mapping(workflow, {}))
                check("%s apply_port_mapping" % port_id,
                      adapters.apply_port_mapping(workflow, port_map),
                      legacy_apply_port_mapping(workflow, port_map))

        base_entry = baseline.get(port_id)
        if not base_entry:
            FAILURES.append("%s 不在第 1 阶段盘点基线中" % port_id)
            continue
        for key, status in (base_entry.get("slot_statuses") or {}).items():
            actual = (desc["slot_capabilities"].get(key) or {}).get("status")
            check("%s slot %s" % (port_id, key), actual, status)
        for key, capability in desc["slot_capabilities"].items():
            check("%s tier %s" % (port_id, key),
                  capability.get("tier") in ("core", "reserved"), True)
            if capability.get("tier") == "reserved":
                check("%s reserved %s" % (port_id, key),
                      capability.get("status") == "reserved"
                      or capability.get("status") in adapters.SUPPORTED_STATUSES, True)

        baseline_extension = base_entry.get("extension") or {}
        extension = desc.get("extension") or {}
        check("%s extension slots" % port_id,
              extension.get("slots"), ["extra_params", "extra_media"])
        check("%s extension capabilities" % port_id,
              extension.get("capabilities"), baseline_extension.get("capabilities"))
        check("%s extension wired" % port_id,
              extension.get("wired"), baseline_extension.get("wired"))

    # 运行期契约：变体选择 / 本地图片变体 / CLI 槽位 / UPdream 模型选择
    variant_fixture = [
        {"id": "h3-std", "variant_group": "local_h3", "variant": "standard", "mapping": {}},
        {"id": "h3-fast", "variant_group": "local_h3", "variant": "fast", "mapping": {}},
        {"id": "cloud-std", "variant_group": "cloud_h3", "variant": "standard", "mapping": {}},
        {"id": "plain", "variant": "fast", "mapping": {}},
    ]
    for base_id, selection in (("h3-std", "fast"), ("h3-std", "pro"),
                               ("h3-std", ""), ("h3-fast", "standard"),
                               ("cloud-std", "standard"), ("plain", "fast")):
        base = next(item for item in variant_fixture if item["id"] == base_id)
        check("variant_group %s + %s" % (base_id, selection or "空"),
              adapters.select_variant_group(variant_fixture, base, selection),
              legacy_refine_variant(variant_fixture, base, selection))

    overrides = [({}, "无覆盖")] + [
        (adapters.port_mapping(port), "端口 %s" % port.get("id")) for port in ports]
    for workflow in data.get("workflows") or []:
        variants = workflow.get("variants")
        if not isinstance(variants, dict) or not variants:
            continue
        for mode in variants:
            for override, label in overrides:
                check("workflow %s 变体 %s %s" % (workflow.get("id"), mode, label),
                      adapters.local_image_variant(workflow, mode, override),
                      legacy_local_image_variant(workflow, mode, override))

    from updream_core import cli_models
    for port in ports:
        if not (port.get("backends") or {}).get("cli"):
            continue
        profile = cli_models.get_model(
            (port.get("cli_model") or {}).get("model") or "") or {}
        check("%s runtime_cli_slot_map" % port.get("id"),
              adapters.runtime_cli_slot_map(profile, port.get("cli_mapping") or {}),
              legacy_cli_slot_map(profile, port.get("cli_mapping") or {}))
    extra_profile = {"slot_map": {"images": "x", "ratio": "r", "custom": "keep"}}
    extra_override = {"reference_images": "y", "duration": "d", "unknown": "z"}
    check("runtime_cli_slot_map 额外键",
          adapters.runtime_cli_slot_map(extra_profile, extra_override),
          legacy_cli_slot_map(extra_profile, extra_override))

    template_models = templates.get("models") or {}
    selected_models = templates.get("selected_models") or {}
    for port in ports:
        port_id = str(port.get("id") or "")
        media = "image" if port.get("type") == "image" else "video"
        media_models = [(str(key), item) for key, item in template_models.items()
                        if isinstance(item, dict) and item.get("type") == media]
        pick = str(selected_models.get(media) or "")
        bound = str(port.get("updream_model") or "").strip()
        valid_bound = any(key == bound for key, _item in media_models)
        if valid_bound:
            expected_source = "port"
        elif any(key == pick for key, _item in media_models):
            expected_source = "media"
        elif media_models:
            expected_source = "default"
        else:
            expected_source = "none"
        picked = adapters.select_updream_model(port, template_models, selected_models)
        check("%s updream_model key" % port_id,
              picked["key"], legacy_pick_updream(port, template_models, selected_models))
        check("%s updream_model source" % port_id, picked["source"], expected_source)

    models_fixture = {"v1": {"type": "video"}, "v2": {"type": "video"},
                      "i1": {"type": "image"}}
    model_cases = [
        ({"id": "x", "type": "video", "updream_model": "v2"}, {"video": "v1"}, "v2", "port"),
        ({"id": "x", "type": "video", "updream_model": "i1"}, {"video": "v1"}, "v1", "media"),
        ({"id": "x", "type": "video", "updream_model": "nope"}, {}, "v1", "default"),
        ({"id": "x", "type": "image"}, {"image": "i1"}, "i1", "media"),
        ({"id": "x", "type": "video"}, {"video": "i1"}, "v1", "default"),
    ]
    for index, (port_fixture, selected_fixture, expected_key, expected_source) \
            in enumerate(model_cases):
        picked = adapters.select_updream_model(
            port_fixture, models_fixture, selected_fixture)
        check("updream_model 合成 %d key" % index, picked["key"], expected_key)
        check("updream_model 合成 %d source" % index, picked["source"], expected_source)
        if expected_source != "port":
            check("updream_model 合成 %d 旧规则" % index,
                  picked["key"], legacy_pick_updream(
                      port_fixture, models_fixture, selected_fixture))
    check("updream_model 空模型",
          adapters.select_updream_model({"type": "video"}, {}, {}),
          {"key": "", "model": {}, "source": "none"})

    # 扩展槽契约：标准定义、承接通道与夹具
    check("extension 槽位键",
          [slot["key"] for slot in adapters.extension_slots(standards)],
          ["extra_params", "extra_media"])
    ext_empty = adapters.extension_capability(standards, {}, "")
    check("extension 空映射 params", ext_empty["capabilities"]["extra_params"]["status"], "missing")
    check("extension 空映射 media", ext_empty["capabilities"]["extra_media"]["status"], "missing")
    check("extension 空映射 wired", ext_empty["wired"], False)
    ext_params = adapters.extension_capability(
        standards, {"default_params": {"9": "native"}}, "")
    check("extension default_params",
          ext_params["capabilities"]["extra_params"]["status"], "mapped")
    check("extension default_params targets",
          ext_params["capabilities"]["extra_params"]["targets"], ["9"])
    check("extension default_params wired", ext_params["wired"], True)
    ext_partial = adapters.extension_capability(
        standards, {"ref_image_nodes": ["1"]}, "")
    check("extension 部分媒体",
          ext_partial["capabilities"]["extra_media"]["status"], "conditional")
    ext_full = adapters.extension_capability(
        standards,
        {"ref_image_nodes": ["1"], "ref_video_nodes": ["2"], "ref_audio_nodes": ["3"]}, "")
    check("extension 全媒体",
          ext_full["capabilities"]["extra_media"]["status"], "mapped")
    check("extension 全媒体 targets",
          ext_full["capabilities"]["extra_media"]["targets"],
          {"image": ["1"], "video": ["2"], "audio": ["3"]})
    ext_cli = adapters.extension_capability(
        standards, {}, "cli",
        {"params": {"cfg": 1}, "slot_map": {"images": "ref_images"}})
    check("extension CLI params",
          ext_cli["capabilities"]["extra_params"]["status"], "mapped")
    check("extension CLI media",
          ext_cli["capabilities"]["extra_media"]["status"], "conditional")
    check("extension CLI wired", ext_cli["wired"], True)

    # 预留槽：未接线时统一输出 reserved，核心槽仍为 missing
    reserved_fixture = [
        {"key": "prompt", "tier": "core"},
        {"key": "negative_prompt", "tier": "reserved"},
    ]
    reserved_modes = [{"name": "default", "label": "默认", "mapping": {}}]
    reserved_agg, reserved_by_mode = adapters.evaluate_slots(
        reserved_fixture, "comfyui", reserved_modes)
    check("reserved 聚合", reserved_agg["negative_prompt"], "reserved")
    check("reserved 模式", reserved_by_mode["default"]["negative_prompt"], "reserved")
    check("reserved 核心仍 missing", reserved_agg["prompt"], "missing")

    # 输出信封：旧键不变、字段推断与不覆盖
    video_success = {"id": "t1", "status": "succeeded",
                     "content": {"video_url": "http://x/v.mp4"}}
    attached = envelope.attach(video_success)
    check("envelope 旧键", {key: attached[key] for key in video_success}, video_success)
    check("envelope schema", attached["envelope"]["schema"], envelope.SCHEMA)
    check("envelope version", attached["envelope"]["version"], envelope.VERSION)
    check("envelope 状态", attached["envelope"]["status"], "succeeded")
    check("envelope 媒体", attached["envelope"]["media"], "video")
    check("envelope 条目", attached["envelope"]["items"],
          [{"url": "http://x/v.mp4"}])
    check("envelope 任务", attached["envelope"]["task_id"], "t1")
    running = envelope.attach({"id": "t2", "status": "running"})
    check("envelope running", running["envelope"]["status"], "running")
    check("envelope running items", running["envelope"]["items"], [])
    failed = envelope.attach({"id": "t3", "status": "failed",
                              "error": {"message": "boom"}})
    check("envelope failed", failed["envelope"]["status"], "failed")
    check("envelope failed error", failed["envelope"]["error"]["message"], "boom")
    images = envelope.attach(
        {"created": 123, "data": [{"url": "http://x/i.png"}]}, status="succeeded")
    check("envelope images 媒体", images["envelope"]["media"], "image")
    check("envelope images 条目", images["envelope"]["items"],
          [{"url": "http://x/i.png"}])
    custom = {"id": "t4", "status": "running", "envelope": {"status": "custom"}}
    check("envelope 不覆盖", envelope.attach(custom), custom)
    alias = envelope.attach(
        {"id": "t5", "status": "success", "content": {"image_url": "http://x/i.png"}})
    check("envelope success 别名", alias["envelope"]["status"], "succeeded")
    check("envelope 推断图片", alias["envelope"]["media"], "image")

    # 标准文件：全部槽位必须带分级，且键/顺序不变
    for media in ("image", "video"):
        slots = adapters.standard_slots(standards, media)
        check("%s slot count" % media, len(slots),
              len(inventory.get("standard", {}).get("media", {}).get(media, {})
                  .get("slots") or []))
        for slot in slots:
            check("%s %s tier" % (media, slot["key"]),
                  slot.get("tier") in ("core", "reserved"), True)

    if FAILURES:
        print("[FAIL] 适配器契约对照失败 %d 项（检查 %d 项）" % (len(FAILURES), CHECKS))
        for item in FAILURES[:40]:
            print("  - %s" % item)
        if len(FAILURES) > 40:
            print("  ... 其余 %d 项省略" % (len(FAILURES) - 40))
        return 1

    print("[OK] 适配器契约对照通过：端口 %d / 检查 %d 项" % (len(ports), CHECKS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
