# -*- coding: utf-8 -*-
"""任务执行器：把 RunningHub / ComfyUI / CLI 的「提交 + 轮询」收敛成同一契约。

执行器和流水线步骤一样只做薄包装，外部依赖（提交/查询函数、地址、密钥）
都可注入，便于离线等价性校验。CLI 干活的是长视频 job runner（线程 + 文件），
本阶段先用可注入句柄包装，等 runner 改造后再接默认实现。
"""

from .pipeline import field, register

STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"

_ALIAS = {
    "running": STATUS_RUNNING, "pending": STATUS_RUNNING, "queued": STATUS_RUNNING,
    "processing": STATUS_RUNNING, "created": STATUS_RUNNING,
    "success": STATUS_SUCCEEDED, "succeeded": STATUS_SUCCEEDED, "done": STATUS_SUCCEEDED,
    "failed": STATUS_FAILED, "error": STATUS_FAILED, "canceled": STATUS_FAILED,
}

EXECUTORS = {}


def register_executor(name, submit, poll, summary=""):
    EXECUTORS[str(name)] = {"submit": submit, "poll": poll, "summary": summary}
    return str(name)


def get_executor(name):
    return EXECUTORS.get(str(name))


def registered_executors():
    return [dict(name=key, summary=value["summary"])
            for key, value in sorted(EXECUTORS.items())]


def normalize_result(result):
    """把各后端不同写法的状态归一成 running / succeeded / failed。"""
    if not isinstance(result, dict):
        return {"status": STATUS_FAILED, "error": "执行器返回非字典结果"}
    status = _ALIAS.get(str(result.get("status") or "").strip().lower(), STATUS_RUNNING)
    normalized = {"status": status}
    for key in ("video_url", "image_url", "error", "video_item", "raw"):
        if result.get(key):
            normalized[key] = result[key]
    if status == STATUS_FAILED and not normalized.get("error"):
        normalized["error"] = "执行失败"
    return normalized


def _proxy():
    import proxy_runninghub
    return proxy_runninghub


def runninghub_submit(ctx, params):
    """提交 RunningHub 工作流，返回统一句柄。"""
    proxy = _proxy()
    wf = params.get("wf") or ctx["request"].get("workflow") or {}
    nodes = params.get("nodes")
    if nodes is None:
        nodes = (ctx.get("backend_payload") or {}).get("node_info_list") or []
    submit = params.get("submit") or proxy.rh_submit_workflow
    req = ctx["request"]
    rh_base = params.get("rh_base") or req.get("rh_base") or ""
    api_key = params.get("api_key") or req.get("api_key") or ""
    workflow_id = params.get("workflow_id") or wf.get("workflow_id") or ""
    instance_type = params.get("instance_type") or wf.get("instance_type", "default")
    endpoint_type = params.get("endpoint_type") or wf.get("endpoint_type") or "workflow"
    task_id, err = submit(rh_base, api_key, workflow_id, nodes,
                          instance_type, endpoint_type)
    if err:
        raise RuntimeError(err)
    return {"executor": "runninghub", "task_id": task_id,
            "rh_base": rh_base, "api_key": api_key}


def runninghub_poll(handle, params):
    """查询 RunningHub 任务并抽取视频/图片地址。"""
    proxy = _proxy()
    query = params.get("query") or proxy.rh_query_task
    status, results, err = query(handle.get("rh_base") or "",
                                 handle.get("api_key") or "",
                                 handle.get("task_id") or "")
    if str(status).upper() == "FAILED":
        return {"status": STATUS_FAILED, "error": err or "云端任务失败", "raw": results}
    if str(status).upper() != "SUCCESS":
        return {"status": STATUS_RUNNING}
    extract_video = params.get("extract_video") or proxy.ProxyHandler._extract_video_url
    extract_image = params.get("extract_image") or proxy.ProxyHandler._extract_image_url
    return {"status": STATUS_SUCCEEDED,
            "video_url": extract_video(results) or "",
            "image_url": extract_image(results) or "",
            "raw": results}


def comfyui_submit(ctx, params):
    """提交 ComfyUI 工作流，返回 prompt_id 句柄。"""
    proxy = _proxy()
    wf = params.get("workflow")
    if wf is None:
        wf = (ctx.get("backend_payload") or {}).get("workflow")
    if wf is None:
        raise ValueError("comfyui 执行器需要先构建工作流")
    submit = params.get("submit") or proxy.comfy_submit_workflow
    prompt_id, err = submit(wf, extra_workflow=params.get("extra_workflow"))
    if err:
        raise RuntimeError(err)
    return {"executor": "comfyui", "prompt_id": prompt_id}


def comfyui_poll(handle, params):
    """查询 ComfyUI 任务；给了 host 时顺带拼出 /comfy/view 地址。"""
    proxy = _proxy()
    query = params.get("query") or proxy.comfy_query_task
    status, item, err = query(handle.get("prompt_id") or "")
    if status == "failed":
        return {"status": STATUS_FAILED, "error": err or "本地任务失败", "raw": item}
    if status != "success":
        return {"status": STATUS_RUNNING}
    result = {"status": STATUS_SUCCEEDED, "video_item": item or {}, "raw": item}
    host = params.get("host") or ""
    if host and (item or {}).get("filename"):
        builder = params.get("url_builder") or proxy.ProxyHandler._comfy_view_url
        result["video_url"] = builder(host, item)
    return result


def cli_submit(ctx, params):
    """CLI（UPdream / wan3）任务：暂以注入的 submit 包装。"""
    submit = params.get("submit")
    if submit is None:
        raise RuntimeError("CLI 执行器暂未接入 job runner，请注入 submit")
    handle = submit(ctx, params)
    if not isinstance(handle, dict):
        raise RuntimeError("CLI submit 必须返回句柄字典")
    result = {"executor": "cli"}
    result.update(handle)
    return result


def cli_poll(handle, params):
    poll = params.get("poll")
    if poll is None:
        raise RuntimeError("CLI 执行器暂未接入 job runner，请注入 poll")
    return normalize_result(poll(handle, params))


register_executor("runninghub", runninghub_submit, runninghub_poll,
                  summary="RunningHub 云端工作流")
register_executor("comfyui", comfyui_submit, comfyui_poll,
                  summary="本地 ComfyUI 工作流")
register_executor("cli", cli_submit, cli_poll,
                  summary="UPdream CLI（待接入 job runner）")


def execute_submit(ctx, params):
    """流水线步骤：提交任务，句柄写入 meta.handle。"""
    name = params.get("executor") or ctx["routing"].get("executor") or ""
    entry = get_executor(name)
    if entry is None:
        raise ValueError("未知执行器: %s" % name)
    handle = entry["submit"](ctx, params)
    ctx["meta"]["handle"] = handle
    ctx["meta"]["status"] = STATUS_RUNNING
    ctx["routing"]["executor"] = name
    return ctx


def execute_poll(ctx, params):
    """流水线步骤：轮询一次，结果写入 meta.status 与 artifact。"""
    handle = params.get("handle") or ctx["meta"].get("handle") or {}
    name = (params.get("executor") or handle.get("executor")
            or ctx["routing"].get("executor") or "")
    entry = get_executor(name)
    if entry is None:
        raise ValueError("未知执行器: %s" % name)
    result = normalize_result(entry["poll"](handle, params))
    ctx["meta"]["status"] = result["status"]
    if result.get("error"):
        ctx["meta"]["error"] = result["error"]
    if result["status"] == STATUS_SUCCEEDED:
        ctx["artifact"]["video_url"] = result.get("video_url") or ""
        ctx["artifact"]["image_url"] = result.get("image_url") or ""
        if result.get("video_item"):
            ctx["artifact"]["video_item"] = result["video_item"]
    return ctx


register("execute.submit", execute_submit, kind="executor",
         summary="提交任务（RunningHub / ComfyUI / CLI）",
         label="提交任务",
         consumes=["backend_payload", "routing"],
         produces=["meta.handle", "meta.status"],
         fields=[
             field("executor", "执行器", "enum", required=True,
                   options=[{"value": "runninghub", "label": "RunningHub 云端"},
                            {"value": "comfyui", "label": "本地 ComfyUI"},
                            {"value": "cli", "label": "UPdream CLI"}]),
             field("workflow_id", "云端工作流 ID", "text",
                   help_="留空则取工作流绑定里的 ID"),
             field("instance_type", "实例规格", "text",
                   help_="RunningHub 实例类型，留空用工作流默认"),
             field("endpoint_type", "接口类型", "enum", default="workflow",
                   options=[{"value": "workflow", "label": "workflow"},
                            {"value": "ai-app", "label": "ai-app"}]),
         ])
register("execute.poll", execute_poll, kind="executor",
         summary="轮询任务并按状态写回产物",
         label="轮询结果",
         consumes=["meta.handle"],
         produces=["artifact.video_url", "meta.status"],
         fields=[
             field("executor", "执行器", "enum",
                   options=[{"value": "", "label": "沿用提交时的执行器"},
                            {"value": "runninghub", "label": "RunningHub 云端"},
                            {"value": "comfyui", "label": "本地 ComfyUI"},
                            {"value": "cli", "label": "UPdream CLI"}]),
             field("host", "本地访问地址", "text",
                   help_="仅 ComfyUI：用于拼 /comfy/view 视频地址"),
         ])
