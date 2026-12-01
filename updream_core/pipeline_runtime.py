# -*- coding: utf-8 -*-
"""运行期流水线接入：按端口绑定选择步骤，只接管后端参数的构建阶段。

影子模式（shadow）用于与旧逻辑对照；正式模式（active）在产物一致时采用
流水线结果，不一致由调用方回退旧逻辑。联网步骤（素材上传、提示词优化、
提交、轮询）仍由现有链路执行，不在此模块内运行。
"""

from . import pipeline, pipeline_steps  # noqa: F401 触发步骤注册
from . import pipeline_store


def bound_pipeline(port_id):
    """返回端口绑定的流水线；未绑定或不存在时返回 None。"""
    doc = pipeline_store.load()
    pipeline_id = doc["bindings"].get(str(port_id))
    if not pipeline_id:
        return None
    return next((item for item in doc["pipelines"]
                 if item.get("id") == pipeline_id), None)


def has_binding(port_id):
    return bound_pipeline(port_id) is not None


def bound_steps(port_id):
    """返回 (pipeline_id, steps)；未绑定返回 ("", [])。"""
    item = bound_pipeline(port_id)
    if not item:
        return "", []
    return str(item.get("id") or ""), list(item.get("steps") or [])


def _executable_steps(steps, params_by_type):
    """过滤出可执行的纯计算步骤，并注入调用方已知的上下文参数。"""
    selected = []
    for step in steps or []:
        type_name = str(step.get("type") or "")
        entry = pipeline.get(type_name)
        if entry is None:
            continue
        if type_name == "ingest.request":
            continue  # 请求已由现有链路解析完成
        if entry.get("network"):
            continue  # 联网步骤仍走现有链路
        extra = (params_by_type or {}).get(type_name)
        if extra:
            step = dict(step)
            params = dict(step.get("params") or {})
            for key, value in extra.items():
                params.setdefault(key, value)
            step["params"] = params
        selected.append(step)
    return selected


def _rules_steps(steps):
    """只挑参数处理步骤（纯计算、按槽位改标准层取值）。"""
    return [dict(step) for step in (steps or [])
            if str(step.get("type") or "") == "process.param_rules"]


def has_processing(port_id):
    """端口绑定里是否有真正配置了动作的参数处理步骤。"""
    _, steps = bound_steps(port_id)
    for step in _rules_steps(steps):
        if step.get("enabled") is False:
            continue
        rules = (step.get("params") or {}).get("rules") or []
        for rule in rules:
            if not isinstance(rule, dict) or rule.get("enabled") is False:
                continue
            if rule.get("ops"):
                return True
    return False


def apply_processing(port_id, backend, values):
    """只跑参数处理步骤，返回处理后的标准层取值。

    与 build_* 的区别：不重建后端参数，只把 prompt / ratio / duration /
    resolution / megapixels / seed / 参考素材换成处理后的值，并把转换类动作
    汇总成 transforms，交给调用方合并进端口映射。
    """
    values = values or {}
    out = {
        "applied": False,
        "pipeline_id": "",
        "prompt": values.get("prompt") or "",
        "ratio": values.get("ratio") or "",
        "duration": values.get("duration"),
        "resolution": values.get("resolution") or "",
        "megapixels": values.get("megapixels"),
        "seed": values.get("seed"),
        "images": list(values.get("images") or []),
        "videos": list(values.get("videos") or []),
        "audios": list(values.get("audios") or []),
        "transforms": dict(values.get("transforms") or {}),
        "trace": [],
    }
    pipeline_id, steps = bound_steps(port_id)
    selected = _rules_steps(steps)
    if not selected:
        return out
    ctx = _new_ctx(port_id, backend, {})
    ctx["request"].update({
        "ratio": values.get("ratio") or "",
        "duration": values.get("duration"),
        "resolution": values.get("resolution") or "",
        "megapixels": values.get("megapixels"),
        "body": values.get("body") or {},
    })
    ctx["prompt"]["final"] = values.get("prompt") or ""
    ctx["prompt"]["seed"] = values.get("seed")
    ctx["media"] = {
        "images": list(values.get("images") or []),
        "videos": list(values.get("videos") or []),
        "audios": list(values.get("audios") or []),
    }
    try:
        pipeline.run_pipeline(ctx, selected)
    except Exception as exc:  # noqa: BLE001 - 处理失败回退原值，不影响出图/出片
        out["trace"] = [{"step": "process.param_rules", "ok": False,
                         "error": "%s: %s" % (type(exc).__name__, exc)}]
        return out
    request = ctx.get("request") or {}
    media = ctx.get("media") or {}
    out.update({
        "applied": True,
        "pipeline_id": pipeline_id,
        "prompt": pipeline.prompt_text(ctx),
        "ratio": request.get("ratio") or "",
        "duration": request.get("duration"),
        "resolution": request.get("resolution") or "",
        "megapixels": request.get("megapixels"),
        "seed": (ctx.get("prompt") or {}).get("seed"),
        "images": list(media.get("images") or []),
        "videos": list(media.get("videos") or []),
        "audios": list(media.get("audios") or []),
        "transforms": dict(request.get("transforms") or {}),
        "trace": list((ctx.get("meta") or {}).get("trace") or []),
    })
    return out



def _new_ctx(port_id, backend, wf):
    ctx = pipeline.new_context(port_id=str(port_id), backend=backend, workflow=wf)
    ctx["request"]["backend"] = backend
    ctx["request"]["workflow"] = wf
    return ctx


def build_cloud_payload(port_id, wf, mapping, prompt, images, videos, audios,
                        ratio, duration, megapixels, resolution, seed, policy,
                        steps=None):
    """按绑定流水线重算云端 nodeInfoList；未绑定时回退 default_v1。"""
    if steps is None:
        pipeline_id, steps = bound_steps(port_id)
        if not steps:
            pipeline_id, steps = pipeline.PIPELINE_ID, pipeline.default_pipeline_v1()
    else:
        pipeline_id = pipeline.PIPELINE_ID
    ctx = _new_ctx(port_id, "cloud", wf)
    ctx["input"]["prompt_raw"] = prompt
    ctx["prompt"]["final"] = prompt
    ctx["prompt"]["seed"] = seed
    ctx["request"].update({
        "ratio": ratio or "", "duration": duration,
        "resolution": resolution or "", "megapixels": megapixels,
    })
    ctx["media"] = {"images": list(images or []), "videos": list(videos or []),
                    "audios": list(audios or [])}
    selected = _executable_steps(steps, {
        "emit.cloud_nodes": {"wf": wf, "mapping": mapping, "policy": policy},
    })
    pipeline.run_pipeline(ctx, selected)
    return {
        "pipeline_id": pipeline_id,
        "nodes": (ctx.get("backend_payload") or {}).get("node_info_list"),
        "trace": list((ctx.get("meta") or {}).get("trace") or []),
    }


def build_comfy_payload(port_id, wf, template, prompt, image_names, audio_names,
                        ratio, duration, megapixels, resolution, seed, steps=None):
    """按绑定流水线重算 ComfyUI 工作流；未绑定时回退 default_v1。"""
    if steps is None:
        pipeline_id, steps = bound_steps(port_id)
        if not steps:
            pipeline_id, steps = pipeline.PIPELINE_ID, pipeline.default_pipeline_v1()
    else:
        pipeline_id = pipeline.PIPELINE_ID
    ctx = _new_ctx(port_id, "local", wf)
    ctx["input"]["prompt_raw"] = prompt
    ctx["prompt"]["final"] = prompt
    ctx["prompt"]["seed"] = seed
    ctx["request"].update({
        "ratio": ratio or "", "duration": duration,
        "resolution": resolution or "", "megapixels": megapixels,
    })
    ctx["media"] = {"images": [], "videos": [], "audios": [],
                    "image_names": list(image_names or []),
                    "audio_names": list(audio_names or []),
                    "ingested": True}
    selected = _executable_steps(steps, {
        "emit.comfy_workflow": {"wf": wf, "template": template},
    })
    pipeline.run_pipeline(ctx, selected)
    return {
        "pipeline_id": pipeline_id,
        "workflow": (ctx.get("backend_payload") or {}).get("workflow"),
        "trace": list((ctx.get("meta") or {}).get("trace") or []),
    }
