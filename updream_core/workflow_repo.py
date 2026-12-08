"""工作流仓库：列表摘要、统一槽位映射、文件状态与端口解析。"""

import os

from . import paths


def _slots(mapping):
    """把旧版零散的 mapping 字段归一成可展示的槽位。"""
    result = {
        "prompt": [], "negative_prompt": [], "resolution": [], "megapixels": [],
        "duration": [], "seed": [], "images": [], "videos": [], "audios": [],
        "switch": [], "save": [], "postprocess": {},
    }
    if not isinstance(mapping, dict):
        return result

    def add(key, node, field, **extra):
        if node:
            item = {"node": str(node), "field": field or ""}
            item.update(extra)
            result[key].append(item)

    add("prompt", mapping.get("prompt_node"), mapping.get("prompt_field"))
    add("negative_prompt", mapping.get("negative_prompt_node"),
        mapping.get("negative_prompt_field"))

    res_node = mapping.get("resolution_node")
    if mapping.get("dimension_node"):
        res = {"node": str(mapping["dimension_node"]),
               "field": "%s/%s" % (mapping.get("width_field") or "width",
                                   mapping.get("height_field") or "height"),
               "kind": "width_height"}
        result["resolution"].append(res)
    if res_node and mapping.get("resolution_field"):
        result["resolution"].append({
            "node": str(res_node), "field": mapping.get("resolution_field"),
            "kind": "selector",
        })
    if res_node and mapping.get("resolution_ratio_field"):
        result["resolution"].append({
            "node": str(res_node), "field": mapping.get("resolution_ratio_field"),
            "kind": "ratio",
        })
    for field in ("megapixels_field", "resolution_mp_field"):
        if mapping.get(field):
            result["megapixels"].append({
                "node": str(res_node or mapping.get("resolution_node") or ""),
                "field": mapping[field], "kind": "megapixels",
            })

    add("duration", mapping.get("duration_node"), mapping.get("duration_field"),
        unit=mapping.get("duration_unit", "frames"),
        fps=mapping.get("fps"))
    add("seed", mapping.get("seed_node"), mapping.get("seed_field"))

    for key, param in (("images", "ref_image_nodes"), ("videos", "ref_video_nodes"),
                       ("audios", "ref_audio_nodes")):
        for index, node in enumerate(mapping.get(param) or []):
            result[key].append({"node": str(node), "index": index})

    if mapping.get("expand_switch_node"):
        result["switch"].append({
            "node": str(mapping["expand_switch_node"]), "enabled_when": "expand",
        })
    if mapping.get("save_node"):
        result["save"].append({"node": str(mapping["save_node"])})
    if mapping.get("postprocess"):
        result["postprocess"] = dict(mapping["postprocess"])
    return result


def _file_state(path):
    absolute = paths.resolve(path)
    return {
        "path": path or "",
        "absolute": absolute,
        "exists": bool(path) and os.path.exists(absolute),
        "size": os.path.getsize(absolute) if path and os.path.exists(absolute) else 0,
    }


def workflow_files(wf):
    files = []
    for key in ("workflow_file", "workflow_file_fast", "ui_file"):
        if wf.get(key):
            state = _file_state(wf[key])
            state["kind"] = key
            files.append(state)
    for name, variant in (wf.get("variants") or {}).items():
        for key in ("workflow_file", "workflow_file_fast"):
            if (variant or {}).get(key):
                state = _file_state(variant[key])
                state["variant"] = name
                state["kind"] = key
                files.append(state)
    return files


def effective_cloud_config(wf, registry_entry=None):
    entry = registry_entry or {}
    cloud = ((entry.get("backends") or {}).get("cloud") or {})
    return {
        "workflow_id": cloud.get("runninghub_workflow_id") or wf.get("workflow_id") or "",
        "endpoint_type": cloud.get("endpoint_type") or wf.get("endpoint_type") or "workflow",
        "instance_type": cloud.get("instance_type") or wf.get("instance_type") or "default",
        "api_key_ref": cloud.get("api_key_ref") or "default",
    }


def generate_type_label(wf, entry=None):
    """按工作流类型与能力生成展示用的生成类型，如「文生图 / 图片编辑」。"""
    entry = entry or {}
    caps = entry.get("capabilities") or {}
    wf_type = wf.get("type", "video")
    if wf_type == "other":
        return ""
    if wf_type == "image":
        can_edit = bool(caps.get("edit")) \
            or bool((wf.get("variants") or {}).get("edit")) \
            or bool((wf.get("mapping") or {}).get("ref_image_nodes"))
        return "文生图 / 图片编辑" if can_edit else "文生图"
    parts = ["文生视频"]
    if int(caps.get("max_images") or 0) > 0:
        parts.append("图生视频")
    if int(caps.get("max_videos") or 0) > 0:
        parts.append("参考生视频")
    if caps.get("edit"):
        parts.append("视频编辑")
    return " / ".join(parts)


def summarize(wf, entry=None, base=None):
    entry = entry or {}
    backend = wf.get("backend", "runninghub")
    files = workflow_files(wf)
    caps = (entry.get("capabilities") or {})
    cloud = effective_cloud_config(wf, entry)
    return {
        "id": wf.get("id", ""),
        "name": wf.get("name", ""),
        "backend": backend,
        "type": wf.get("type", "video"),
        "generate_type": generate_type_label(wf, entry),
        "description": wf.get("description", ""),
        "variant_group": wf.get("variant_group", ""),
        "variant": wf.get("variant", ""),
        "tela": bool(wf.get("tela")),
        "archived": bool(entry.get("archived")),
        "status": entry.get("status", "published"),
        "tags": entry.get("tags") or [],
        "capabilities": caps,
        "cloud": cloud,
        "files": files,
        "file_ok": all(f["exists"] for f in files if f.get("kind") != "ui_file")
                   if backend == "comfyui" else True,
        "mapping": _slots(wf.get("mapping") or {}),
        "has_mapping": bool(wf.get("mapping") or wf.get("variants")),
        "repair": entry.get("repair") or "",
        "cli_model": wf.get("variant", "") if backend == "updream_cli" else "",
        "available": {
            "local": backend == "comfyui",
            "cloud": backend == "runninghub",
            "cli": backend == "updream_cli",
        },
    }


def list_summaries(data):
    registry = data.get("registry") or {}
    base = data.get("base") or {}
    return [
        summarize(wf, registry.get(wf.get("id")), base)
        for wf in (data.get("workflows") or [])
    ]


def find(data, workflow_id):
    for wf in (data.get("workflows") or []):
        if wf.get("id") == workflow_id:
            return wf
    return None


def port_workflows(port, data):
    """返回端口绑定的本地/云端/CLI 目标，附存在性检查。"""
    defaults = port.get("default_workflow") or {}
    result = {}
    for kind in ("local", "cloud"):
        wid = defaults.get(kind) or ""
        wf = find(data, wid) if wid else None
        result[kind] = {
            "id": wid,
            "exists": bool(wf),
            "name": (wf or {}).get("name", ""),
            "type": (wf or {}).get("type", ""),
            "backend": (wf or {}).get("backend", ""),
            "type_ok": bool(wf) and wf.get("type", "video") == port.get("type", "video"),
        }
    cli = port.get("cli_model") or {}
    result["cli"] = {
        "model": cli.get("model") or "",
        "type": cli.get("type") or port.get("type", "video"),
    }
    return result
