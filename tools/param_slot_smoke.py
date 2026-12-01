#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""参数槽位冒烟审计：分辨率 / 时长(视频) / 提示词 / 画面比例 /
图片引用 / 视频引用 / 音频引用 / 生成数量。

离线运行：只读取 workflows.json 与本地模板，调用代理里现成的参数构建函数做
"空跑"（不提交生成、不扣费、不改配置）。报告写入 data/param_slot_smoke_report.*。

用法：
    python tools/param_slot_smoke.py
退出码：0 = 无 INVALID；1 = 存在映射存在但构建失败/模板节点字段不存在的项。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from updream_core import adapters, cli_models  # noqa: E402

import proxy_runninghub as proxy  # noqa: E402

CONFIG = json.loads((ROOT / "workflows.json").read_text(encoding="utf-8"))
WORKFLOWS = {w["id"]: w for w in (CONFIG.get("workflows") or [])}
PORTS = CONFIG.get("ports") or []

REPORT_JSON = ROOT / "data" / "param_slot_smoke_report.json"
REPORT_MD = ROOT / "data" / "param_slot_smoke_report.md"

SAMPLE = {
    "prompt": "冒烟测试：窗台上的一只橘猫，柔光",
    "ratio": "16:9",
    "duration": 5,
    "resolution": "720p",
    "megapixels": 0.98,
    "seed": 42,
    "images": ["http://127.0.0.1:8010/smoke/image-1.png"],
    "videos": ["http://127.0.0.1:8010/smoke/video-1.mp4"],
    "audios": ["http://127.0.0.1:8010/smoke/audio-1.mp3"],
}

SLOTS = [
    ("prompt", "提示词"),
    ("ratio", "画面比例"),
    ("resolution", "分辨率"),
    ("duration", "时长"),
    ("reference_images", "图片引用"),
    ("reference_videos", "视频引用"),
    ("reference_audios", "音频引用"),
    ("count", "生成数量"),
]
VIDEO_ONLY = {"duration", "reference_videos", "reference_audios"}
OPTIONAL_REFS = {"reference_images", "reference_videos", "reference_audios"}
REQUIRED = {"prompt", "ratio", "resolution"}

BACKEND_KEY = {"comfyui": "comfyui", "runninghub": "runninghub", "updream_cli": "cli"}


def load_template(workflow):
    rel = workflow.get("workflow_file") or ""
    if not rel:
        return None
    path = Path(rel)
    if not path.is_absolute():
        path = ROOT / rel
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def validate_template(workflow, mapping):
    """校验本地 ComfyUI 模板里映射到的节点与字段是否真实存在。"""
    template = load_template(workflow)
    if template is None:
        return None, ["模板文件缺失或无法解析"]
    problems = []

    def node(nid, label):
        nid = str(nid or "")
        if not nid:
            return None
        item = template.get(nid)
        if item is None:
            problems.append("%s 节点 #%s 不存在" % (label, nid))
        return item

    for node_key, field_key in (
        ("prompt_node", "prompt_field"),
        ("resolution_node", "resolution_field"),
        ("resolution_node", "megapixels_field"),
        ("secondary_resolution_node", "secondary_megapixels_ratio"),
        ("dimension_node", "width_field"),
        ("dimension_node", "height_field"),
        ("megapixels_node", "megapixels_field"),
        ("duration_node", "duration_field"),
        ("seed_node", "seed_field"),
        ("save_node", None),
    ):
        nid = mapping.get(node_key)
        if not nid:
            continue
        item = node(nid, node_key)
        if item is None or not field_key:
            continue
        field = mapping.get(field_key)
        if field and field not in (item.get("inputs") or {}):
            problems.append("%s #%s 字段 %s 不存在" % (node_key, nid, field))
    for node_key, label in (
        ("ref_image_nodes", "ref_image_nodes"),
        ("ref_video_nodes", "ref_video_nodes"),
        ("ref_audio_nodes", "ref_audio_nodes"),
    ):
        for nid in mapping.get(node_key) or []:
            node(nid, label)
    return template, problems


CONFLICT_SLOTS = {
    "prompt_node": ("prompt",), "prompt_field": ("prompt",),
    "resolution_node": ("ratio", "resolution"),
    "resolution_ratio_field": ("ratio",),
    "resolution_field": ("resolution",),
    "megapixels_node": ("resolution",), "megapixels_field": ("resolution",),
    "duration_node": ("duration",), "duration_field": ("duration",),
    "ref_image_nodes": ("reference_images",),
    "ref_video_nodes": ("reference_videos",),
    "ref_audio_nodes": ("reference_audios",),
}


def mapping_conflicts(workflow, port_mapping):
    """端口覆盖映射与工作流映射的差异（切换工作流后残留的覆盖会导致写错节点）。"""
    base = workflow.get("mapping") or {}
    conflicts = []
    for key, value in (port_mapping or {}).items():
        if key not in base:
            continue
        old = base.get(key)
        if isinstance(value, list) and isinstance(old, list):
            changed = sorted(map(str, value)) != sorted(map(str, old))
        else:
            changed = value != old
        if changed:
            conflicts.append({"key": key, "workflow": old, "port": value})
    return conflicts


def status_of(mapping, workflow, backend, profile=None, port_cli_mapping=None):
    result = {}
    for slot, _label in SLOTS:
        if slot in VIDEO_ONLY and (workflow.get("type") or "video") != "video":
            result[slot] = "na"
            continue
        if slot == "count":
            media_is_image = (workflow.get("type") or "video") == "image"
            if backend == "cli":
                result[slot] = "unsupported" if media_is_image else "na"
            elif media_is_image:
                result[slot] = "ok"
            else:
                result[slot] = "na"
            continue
        state = adapters.slot_status(slot, mapping, backend, profile, port_cli_mapping)
        if state in ("mapped", "derived", "implied", "not_required"):
            result[slot] = "ok"
        else:
            result[slot] = "missing"
    return result


def smoke_comfy(workflow, mapping):
    template = load_template(workflow)
    if template is None:
        return {"ok": False, "error": "模板文件缺失", "checks": {}}
    wf_eff = {
        "mapping": mapping,
        "resolution_tiers": workflow.get("resolution_tiers") or {},
        "default_megapixels": workflow.get("default_megapixels"),
        "max_megapixels": workflow.get("max_megapixels"),
    }
    try:
        built = proxy.comfy_build_workflow(
            template, wf_eff, SAMPLE["prompt"], SAMPLE["images"], SAMPLE["audios"],
            SAMPLE["ratio"], SAMPLE["duration"], SAMPLE["megapixels"],
            SAMPLE["resolution"], seed=SAMPLE["seed"])
    except Exception as exc:  # noqa: BLE001 - 审计需要收集所有异常
        return {"ok": False, "error": "构建异常：%s" % exc, "checks": {}}

    def inputs(nid):
        return ((built.get(str(nid)) or {}).get("inputs") or {})

    checks = {}
    if mapping.get("prompt_node"):
        checks["prompt"] = inputs(mapping["prompt_node"]).get(
            mapping.get("prompt_field", "prompt")) == SAMPLE["prompt"]
    res_node = mapping.get("resolution_node")
    if res_node:
        ins = inputs(res_node)
        ratio_field = mapping.get("resolution_ratio_field") or mapping.get("resolution_field") or "aspect_ratio"
        checks["ratio"] = ratio_field in ins
        checks["resolution"] = any(
            ins.get(field) not in (None, "")
            for field in (mapping.get("resolution_field"), mapping.get("megapixels_field")))
    if mapping.get("dimension_node"):
        ins = inputs(mapping["dimension_node"])
        w_field = mapping.get("width_field", "width")
        h_field = mapping.get("height_field", "height")
        width = ins.get(w_field)
        height = ins.get(h_field)
        numeric = (isinstance(width, (int, float)) and not isinstance(width, bool)
                   and isinstance(height, (int, float)) and not isinstance(height, bool)
                   and width > 0 and height > 0)
        if numeric:
            checks["resolution"] = True
            try:
                target = 16.0 / 9.0
                checks["ratio"] = abs((float(width) / float(height)) - target) < 0.08
            except (TypeError, ZeroDivisionError):
                checks["ratio"] = False
        else:
            # 宽高是连线或 0 时由工作流自动决定，无法从外部控制
            checks["ratio"] = "unsupported"
            checks["resolution"] = "unsupported"
    if (workflow.get("type") or "video") == "video" and mapping.get("duration_node"):
        checks["duration"] = mapping.get("duration_field", "value") in inputs(mapping["duration_node"])
    refs = mapping.get("ref_image_nodes") or []
    if refs:
        used = min(len(refs), len(SAMPLE["images"]))
        checks["reference_images"] = used > 0 and all(
            inputs(refs[i]).get("image") == SAMPLE["images"][i] for i in range(used))
    arefs = mapping.get("ref_audio_nodes") or []
    if arefs:
        used = min(len(arefs), len(SAMPLE["audios"]))
        checks["reference_audios"] = used > 0 and all(
            inputs(arefs[i]).get("audio") == SAMPLE["audios"][i] for i in range(used))
    # 本地 ComfyUI 构建函数没有参考视频参数：有映射也无法生效
    if mapping.get("ref_video_nodes"):
        checks["reference_videos"] = "unsupported"

    unknown = []
    touched = set()
    for key in ("prompt_node", "resolution_node", "dimension_node", "duration_node",
                "seed_node", "save_node", "secondary_resolution_node"):
        if mapping.get(key):
            touched.add(str(mapping[key]))
    for key in ("ref_image_nodes", "ref_audio_nodes", "ref_video_nodes"):
        touched.update(str(item) for item in (mapping.get(key) or []))
    for nid in touched & set(built):
        original = (template.get(nid) or {}).get("inputs") or {}
        for field in (built[nid].get("inputs") or {}):
            if field not in original:
                unknown.append("%s.%s" % (nid, field))
    return {"ok": True, "checks": checks, "unknown_fields": unknown}


def smoke_runninghub(workflow, mapping):
    try:
        policy = proxy.get_output_policy()
    except Exception:  # noqa: BLE001 - 配置缺失时用空策略
        policy = {}
    try:
        nodes = proxy.rh_build_node_info_list(
            mapping, SAMPLE["prompt"], SAMPLE["images"], SAMPLE["videos"],
            SAMPLE["audios"], SAMPLE["ratio"], SAMPLE["duration"],
            SAMPLE["megapixels"], SAMPLE["resolution"], wf=workflow,
            seed=SAMPLE["seed"], policy=policy)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "构建异常：%s" % exc, "checks": {}}
    ids = [(str(node.get("nodeId")), node.get("fieldName"), node.get("fieldValue"))
           for node in nodes]
    checks = {}
    if mapping.get("prompt_node"):
        checks["prompt"] = any(nid == str(mapping["prompt_node"]) and value == SAMPLE["prompt"]
                               for nid, _field, value in ids)
    if mapping.get("resolution_node"):
        checks["ratio"] = any(nid == str(mapping["resolution_node"]) for nid, _f, _v in ids)
        resolution_nodes = {str(mapping.get("resolution_node"))}
        if mapping.get("resolution_field") and str(mapping["resolution_field"])[:1].isdigit():
            resolution_nodes.add(str(mapping["resolution_field"]))
        if mapping.get("megapixels_node"):
            resolution_nodes.add(str(mapping["megapixels_node"]))
        checks["resolution"] = any(nid in resolution_nodes for nid, _f, _v in ids)
    if (workflow.get("type") or "video") == "video" and mapping.get("duration_node"):
        checks["duration"] = any(nid == str(mapping["duration_node"]) for nid, _f, _v in ids)
    for source, key in (
        ("images", "ref_image_nodes"),
        ("videos", "ref_video_nodes"),
        ("audios", "ref_audio_nodes"),
    ):
        refs = mapping.get(key) or []
        if not refs:
            continue
        expected = SAMPLE[source]
        used = min(len(refs), len(expected))
        slot = {"images": "reference_images", "videos": "reference_videos",
                "audios": "reference_audios"}[source]
        checks[slot] = used > 0 and all(
            any(nid == str(refs[i]) and value == expected[i] for nid, _f, value in ids)
            for i in range(used))
    return {"ok": True, "checks": checks}


def smoke_cli(port):
    key = str((port.get("cli_model") or {}).get("model") or "")
    profile = cli_models.get_model(key)
    if not profile:
        return {"ok": False, "error": "CLI 模型档案不存在：%s" % (key or "(空)"), "checks": {}}
    port_map = port.get("cli_mapping") or {}
    slot_map = adapters.runtime_cli_slot_map(profile, port_map)
    checks = {"prompt": True}
    for slot, source in (("ratio", "ratio"), ("resolution", "resolution"),
                         ("duration", "duration"),
                         ("reference_images", "images"),
                         ("reference_videos", "videos"),
                         ("reference_audios", "audios")):
        checks[slot] = bool(slot_map.get(source))
    checks["ratio_build"] = bool(proxy._wan3_ratio(SAMPLE["ratio"]))
    checks["resolution_build"] = bool(proxy._wan3_resolution(SAMPLE["resolution"], None))
    return {"ok": True, "checks": checks, "profile": key}


def workflow_slot_status(workflow):
    backend = workflow.get("backend") or ""
    if backend not in BACKEND_KEY:
        return {}, {}, []
    key = BACKEND_KEY[backend]
    mapping = workflow.get("mapping") or {}
    if key == "cli":
        return {}, {}, ["CLI 参数由端口 cli_mapping + CLI 模型档案决定（工作流本身无映射）"]
    status = status_of(mapping, workflow, key)
    template_problems = []
    if key == "comfyui":
        _template, template_problems = validate_template(workflow, mapping)
        if mapping.get("ref_video_nodes"):
            status["reference_videos"] = "unsupported"
    if key == "runninghub":
        # 云端节点无法本地校验，映射有无即算对上
        pass
    if backend == "comfyui" and status.get("count") is None:
        status["count"] = "unsupported"
    for slot, state in status.items():
        if state == "ok" and slot in template_problems:
            status[slot] = "invalid"
    return status, mapping, template_problems


def evaluate_port(port):
    records = []
    for kind in ("local", "cloud", "cli"):
        backends = port.get("backends") or {}
        if not backends.get(kind):
            continue
        if kind == "cli":
            key = str((port.get("cli_model") or {}).get("model") or "")
            if not key:
                records.append({"port": str(port.get("id")), "kind": "cli",
                                "label": "Updream CLI", "workflow": "", "error": "未选择 CLI 模型",
                                "status": {}, "smoke": {"ok": False, "error": "未选择 CLI 模型"}})
                continue
            profile = cli_models.get_model(key)
            if not profile:
                records.append({"port": str(port.get("id")), "kind": "cli",
                                "label": "Updream CLI", "workflow": key,
                                "error": "CLI 模型档案不存在", "status": {},
                                "smoke": {"ok": False, "error": "CLI 模型档案不存在"}})
                continue
            status = status_of({}, {"type": port.get("type") or "video"}, "cli",
                               profile, port.get("cli_mapping") or {})
            smoke = smoke_cli(port)
            records.append({"port": str(port.get("id")), "kind": "cli",
                            "label": "Updream CLI", "workflow": key,
                            "task_type": (profile.get("type") or "video"),
                            "status": status, "smoke": smoke})
            continue

        wf_id = (port.get("default_workflow") or {}).get(kind) or ""
        workflow = WORKFLOWS.get(wf_id)
        if not workflow:
            records.append({"port": str(port.get("id")), "kind": kind,
                            "label": "", "workflow": wf_id, "error": "工作流不存在",
                            "status": {}, "smoke": {"ok": False, "error": "工作流不存在"}})
            continue
        mapping = adapters.effective_mapping(workflow, port.get("mapping"))
        backend_key = "comfyui" if kind == "local" else "runninghub"
        status = status_of(mapping, workflow, backend_key)
        conflict = mapping_conflicts(workflow, port.get("mapping"))
        template_problems = []
        stale_mapping = bool(conflict) and bool(workflow.get("mapping")) and backend_key == "runninghub"
        if stale_mapping:
            for item in conflict:
                for slot in CONFLICT_SLOTS.get(item["key"], ()):
                    status[slot] = "invalid"
        if backend_key == "comfyui":
            _template, template_problems = validate_template(workflow, mapping)
            if (workflow.get("type") or "video") == "video":
                status["reference_videos"] = "unsupported"
            if mapping.get("ref_video_nodes"):
                status["reference_videos"] = "unsupported"
            if template_problems:
                for slot, state in list(status.items()):
                    if state == "ok" and any(
                            key in problem for problem in template_problems for key in
                            ({"prompt": ("prompt_node",), "ratio": ("resolution_node", "dimension_node"),
                              "resolution": ("resolution_node", "dimension_node"),
                              "duration": ("duration_node",)}.get(slot) or ())):
                        status[slot] = "invalid"
        if (workflow.get("type") or "video") == "image":
            try:
                if (proxy.image_request_count({"n": 3}) == 3
                        and proxy.image_request_count({}) == 1):
                    status["count"] = "ok"
                else:
                    status["count"] = "invalid"
            except Exception:  # noqa: BLE001
                status["count"] = "invalid"
        smoke = smoke_comfy(workflow, mapping) if backend_key == "comfyui" else smoke_runninghub(workflow, mapping)
        # 构建校验不通过 -> INVALID
        for slot, value in (smoke.get("checks") or {}).items():
            if value is False:
                status[slot] = "invalid"
            elif value == "unsupported":
                status[slot] = "unsupported"
            elif value is True and status.get(slot) in ("missing",):
                status[slot] = "invalid"
        records.append({"port": str(port.get("id")), "kind": kind,
                        "label": {"local": "本地 ComfyUI", "cloud": "云端 RunningHub"}.get(kind, kind),
                        "workflow": wf_id, "task_type": workflow.get("type") or "video",
                        "status": status, "smoke": smoke,
                        "template_problems": template_problems,
                        "mapping_conflicts": conflict,
                        "stale_mapping": stale_mapping})
    return records


def symbol(state):
    return {
        "ok": "OK", "missing": "--", "invalid": "XX",
        "unsupported": "??", "na": "N/A",
    }.get(state, state)


def slot_row(record):
    status = record.get("status") or {}
    return " ".join("%s=%s" % (slot, symbol(status.get(slot, "missing"))) for slot, _label in SLOTS)


def main():
    workflow_reports = []
    for wf_id, workflow in WORKFLOWS.items():
        if (workflow.get("type") or "video") not in ("video", "image"):
            continue
        status, _mapping, problems = workflow_slot_status(workflow)
        if (workflow.get("backend") or "") == "updream_cli":
            status = {slot: "na" for slot, _label in SLOTS}
        workflow_reports.append({
            "workflow": wf_id,
            "name": workflow.get("name"),
            "backend": workflow.get("backend"),
            "type": workflow.get("type") or "video",
            "status": status,
            "problems": problems,
        })

    port_reports = []
    for port in PORTS:
        port_reports.extend(evaluate_port(port))

    invalid = []
    missing_required = []
    for record in port_reports:
        if record.get("error"):
            invalid.append("%s/%s 错误：%s" % (record["port"], record.get("label"), record["error"]))
            continue
        is_video = (record.get("task_type") or "video") == "video"
        for slot, _label in SLOTS:
            state = (record.get("status") or {}).get(slot, "missing")
            if state == "invalid":
                invalid.append("%s/%s %s=%s" % (record["port"], record.get("label"), slot, state))
            if state == "missing":
                required = slot in REQUIRED or (is_video and slot == "duration")
                if required:
                    missing_required.append("%s/%s 缺 %s" % (record["port"], record.get("label"), slot))
                elif slot == "count":
                    pass

    report = {
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "sample": SAMPLE,
        "workflows": workflow_reports,
        "ports": port_reports,
        "invalid": invalid,
        "missing_required": missing_required,
    }
    REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
    REPORT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = ["# 参数槽位冒烟审计", "",
             "生成时间：%s" % report["generated_at"],
             "", "槽位顺序：" + " / ".join(label for _slot, label in SLOTS),
             "", "## 端口实际生效", "",
             "| 端口 | 后端 | 工作流 | " + " | ".join(label for _s, label in SLOTS) + " |",
             "|" + "---|" * (3 + len(SLOTS))]
    for record in port_reports:
        status = record.get("status") or {}
        lines.append("| %s | %s | %s | %s |" % (
            record["port"], record.get("label") or "", record.get("workflow") or "-",
            " | ".join(symbol(status.get(slot, "missing")) for slot, _l in SLOTS)))
    lines += ["", "## 工作流映射", "",
              "| 工作流 | 后端 | 类型 | " + " | ".join(label for _s, label in SLOTS) + " |",
              "|" + "---|" * (3 + len(SLOTS))]
    for item in workflow_reports:
        status = item["status"]
        lines.append("| %s | %s | %s | %s |" % (
            item["workflow"], item["backend"], item["type"],
            " | ".join(symbol(status.get(slot, "missing")) for slot, _l in SLOTS)))
    lines += ["", "图例：OK=已映射且空跑通过；--=未映射；XX=映射存在但构建/模板校验失败；"
                  "??=运行期不支持（本地 ComfyUI 不接收参考视频 / CLI 图片未接）；"
                  "N/A=该类型不适用（视频生成数量上限为 1）。"]
    problems = []
    notes = []
    for record in port_reports:
        for problem in (record.get("template_problems") or []):
            problems.append("%s/%s：%s" % (record["port"], record.get("label"), problem))
        for conflict in (record.get("mapping_conflicts") or []):
            problems.append("%s/%s 端口覆盖与工作流不一致：%s：工作流=%s 端口=%s" % (
                record["port"], record.get("label"), conflict["key"],
                conflict["workflow"], conflict["port"]))
        smoke = record.get("smoke") or {}
        if smoke.get("unknown_fields"):
            problems.append("%s/%s 构建写入模板不存在的字段：%s" % (
                record["port"], record.get("label"), ", ".join(smoke["unknown_fields"])))
        status = record.get("status") or {}
        kind = record.get("kind")
        image_media = (record.get("task_type") or "video") == "image"
        for slot, label in SLOTS:
            state = status.get(slot)
            if state not in ("missing", "invalid", "unsupported"):
                continue
            if record.get("stale_mapping") and state == "invalid":
                reason = "端口覆盖映射与当前工作流不一致（切换工作流后残留），需清除端口覆盖或重新保存映射"
            elif slot == "count":
                reason = "视频端口生成数量上限 1（协议只回传单条任务）；CLI 图片端口尚未实现多图"
            elif slot == "reference_videos" and kind == "local":
                reason = "本地 ComfyUI 构建函数不接收参考视频"
            elif slot == "reference_images" and image_media:
                reason = "图片文生图工作流没有参考图节点"
            elif slot in ("ratio", "resolution") and image_media:
                reason = "该图片工作流未接比例/分辨率（图片编辑跟随参考图尺寸）"
            elif slot in ("reference_videos", "reference_audios") and kind == "local":
                reason = "该本地工作流未声明视频/音频输入"
            elif slot == "reference_audios":
                reason = "该工作流未接音频输入"
            elif slot == "reference_images":
                reason = "该视频工作流未接图片输入"
            else:
                reason = "未映射"
            notes.append("%s/%s %s：%s" % (record["port"], record.get("label"), label, reason))
    if problems:
        lines += ["", "## 需要关注（真实问题）", ""] + ["- " + item for item in problems]
    lines += ["", "## 缺口说明", ""] + (["- " + item for item in notes] if notes else ["- 无"])
    if invalid:
        lines += ["", "## 构建失败项", ""] + ["- " + item for item in invalid]

    # 服务连通性（只探测，不启动服务）
    services = []
    try:
        import socket
        for name, port in (("8010 控制台", 8010), ("8188 ComfyUI", 8188)):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(0.4)
            try:
                sock.connect(("127.0.0.1", port))
                services.append("%s 在线" % name)
            except OSError:
                services.append("%s 未监听" % name)
            finally:
                sock.close()
    except Exception:  # noqa: BLE001
        services = []

    # 未绑定端口的工作流 & 其他类型工作流
    bound = set()
    for port in PORTS:
        for wid in (port.get("default_workflow") or {}).values():
            if wid:
                bound.add(wid)
    unbound = [item["workflow"] for item in workflow_reports
               if item["workflow"] not in bound
               and (WORKFLOWS[item["workflow"]].get("backend") or "") != "updream_cli"]
    other_count = sum(1 for w in WORKFLOWS.values()
                      if (w.get("type") or "video") not in ("video", "image"))

    # 汇总
    counts = {"ok": 0, "missing": 0, "invalid": 0, "unsupported": 0}
    for record in port_reports:
        for slot, _label in SLOTS:
            state = (record.get("status") or {}).get(slot, "missing")
            if state in counts:
                counts[state] += 1
    summary = ["", "## 结论", "",
               "端口 × 槽位：OK %d，未映射 %d，构建失败 %d，运行期不支持 %d"
               % (counts["ok"], counts["missing"], counts["invalid"], counts["unsupported"]),
               "",
               "服务状态：" + ("；".join(services) if services else "未探测")]
    if unbound:
        summary.append("未绑定端口的工作流：" + "、".join(unbound))
    if other_count:
        summary.append("另有 %d 个「其他」类型工作流（超分/插帧）不在本次槽位审计范围。" % other_count)
    if any(item.get("stale_mapping") for item in port_reports):
        summary.append("")
        summary.append("建议：先在「端口管理」把 8000 的云端工作流重新保存一次，清除残留的端口映射覆盖，"
                       "让节点号回到当前工作流的 5707/5708/5709/5483… 后再复测。")
    summary.append("生成数量：图片端口已支持 n/count/num_images 拆分（1–10，串行；云端按张计费）；视频端口按协议固定 1 条。")
    lines = lines[:6] + summary + lines[6:]
    REPORT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("audit ports:", len(port_reports), "workflows:", len(workflow_reports))
    print("services:", "; ".join(services) if services else "n/a")
    print("")
    print("port  backend workflow                        " + " ".join(slot[:5].ljust(5) for slot, _l in SLOTS))
    for record in port_reports:
        row = " ".join(symbol((record.get("status") or {}).get(slot, "missing")).ljust(5)
                       for slot, _label in SLOTS)
        print("%-5s %-7s %-32s %s" % (
            record["port"],
            {"local": "CF", "cloud": "RH", "cli": "CLI"}.get(record.get("kind"), "?"),
            (record.get("workflow") or "-")[:32], row))
    print("")
    print("invalid:", len(invalid))
    for item in invalid:
        print("  XX", item)
    print("mapping conflicts:", sum(1 for item in port_reports if item.get("mapping_conflicts")))
    print("notes:", len(notes))
    print("missing required:", len(missing_required))
    for item in missing_required:
        print("  --", item)
    print("report:", REPORT_MD)
    return 1 if invalid else 0


if __name__ == "__main__":
    sys.exit(main())
