# -*- coding: utf-8 -*-
"""UpComfy 通用生成流水线：统一上下文、步骤契约与线性执行器。

阶段 1 只抽接口：12 个端口仍走 proxy_runninghub 的原有执行路径，本模块
把「入参解析 -> 左中间件 -> 处理链 -> 右中间件 -> 执行 -> 后处理」
各段输入输出固化成同构上下文，供后续编辑器和等价性校验复用。

约定：
- 上下文按段命名，步骤只增补自己负责的那一段，不整体重写；
- 步骤是 (ctx, params) -> ctx 的函数，禁止联网之外的隐式全局副作用；
- 步骤类型必须先在注册表登记，编辑器只能从注册表里选。
"""

import time

SCHEMA = "upcomfy.pipeline.context"
VERSION = 1
PIPELINE_ID = "default_v1"

# adapter：入参/出参标准转换；processor：生成前参数处理；
# executor：提交与轮询；post：生成后处理（合并/超分/插帧）
KINDS = ("adapter", "processor", "executor", "post")

# abort：中止整条流水线；fallback：保留步骤前上下文继续；skip：跳过并继续
POLICIES = ("abort", "fallback", "skip")


class PipelineError(RuntimeError):
    """步骤按 abort 策略中止时抛出。"""


def new_context(port_id=None, body=None, workflow=None, backend="", media="video"):
    """建立一份空的 UpComfy 标准上下文。"""
    return {
        "request": {
            "port_id": port_id,
            "body": body or {},
            "workflow": workflow or {},
            "backend": backend,
            "media": media,
            "ratio": "",
            "duration": None,
            "resolution": "",
            "megapixels": None,
            "port_config": {},
            "models": {},
            "selected_models": {},
        },
        "input": {
            "prompt_raw": "",
            "images": [],
            "videos": [],
            "audios": [],
            "media": [],
        },
        "prompt": {
            "final": None,
            "template": "",
            "seed": None,
            "enhanced": False,
        },
        "routing": {
            "backend": backend,
            "workflow_id": "",
            "model": {},
            "model_key": "",
            "model_source": "none",
        },
        "media": {"images": [], "videos": [], "audios": [],
                  "image_names": [], "audio_names": [], "ingested": False},
        "artifact": {"video_url": "", "files": []},
        "backend_payload": {},
        "meta": {
            "pipeline": {"id": PIPELINE_ID, "version": VERSION},
            "cache_key": "",
            "trace": [],
        },
    }


def prompt_text(ctx):
    """当前生效的提示词：被处理链改写后的优先，否则用原文。"""
    final = (ctx.get("prompt") or {}).get("final")
    if final is None:
        return (ctx.get("input") or {}).get("prompt_raw") or ""
    return final


def resolve(ctx, path, default=None):
    """按 "routing.backend" 形式取上下文里的值。"""
    cur = ctx
    for part in str(path).split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def matches(ctx, cond):
    """when 条件：{路径: 期望值}，期望值为列表时按 in 判断；空条件恒真。"""
    if not cond:
        return True
    for path, expected in cond.items():
        actual = resolve(ctx, path)
        if isinstance(expected, (list, tuple, set)):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


_REGISTRY = {}


def field(key, label, type_="text", default=None, options=None, help_="",
          required=False):
    """步骤参数的表单字段描述（供编辑器自动生成表单）。"""
    item = {"key": str(key), "label": str(label), "type": type_,
            "help": help_, "required": bool(required)}
    if default is not None:
        item["default"] = default
    if options:
        item["options"] = list(options)
    return item


def register(type_name, handler, kind="processor", async_=False, summary="",
             label="", fields=None, consumes=None, produces=None, network=True):
    """登记一个步骤类型（进程内注册表，供流水线与编辑器选择）。

    network=False 表示纯计算步骤，试跑（dry-run）时可以直接执行。
    """
    if kind not in KINDS:
        raise ValueError("未知步骤类别: %s" % kind)
    _REGISTRY[str(type_name)] = {
        "type": str(type_name),
        "handler": handler,
        "kind": kind,
        "async": bool(async_),
        "summary": summary,
        "label": str(label or summary or type_name)[:20],
        "fields": list(fields or []),
        "consumes": list(consumes or []),
        "produces": list(produces or []),
        "network": bool(network),
    }
    return str(type_name)


def get(type_name):
    return _REGISTRY.get(str(type_name))


def registered():
    """返回已登记步骤的只读摘要，供编辑器/自检使用。"""
    return [dict(item) for _, item in sorted(_REGISTRY.items())]


def run_step(step, ctx):
    entry = get((step or {}).get("type"))
    if entry is None:
        raise PipelineError("未注册的步骤类型: %s" % (step or {}).get("type"))
    params = (step or {}).get("params") or {}
    return entry["handler"](ctx, params) or ctx


def run_pipeline(ctx, steps, logger=None):
    """按顺序执行步骤；把每步结果写进 meta.trace。"""
    trace = ctx.setdefault("meta", {}).setdefault("trace", [])
    for step in steps or []:
        sid = step.get("id") or step.get("type")
        entry = get(step.get("type"))
        kind = (entry or {}).get("kind") or step.get("kind") or ""
        if step.get("enabled") is False:
            trace.append({"step": sid, "type": step.get("type"), "kind": kind,
                          "skipped": "disabled", "ok": True, "ms": 0.0, "error": ""})
            continue
        if not matches(ctx, step.get("when")):
            trace.append({"step": sid, "type": step.get("type"), "kind": kind,
                          "skipped": "when", "ok": True, "ms": 0.0, "error": ""})
            continue
        started = time.time()
        error = ""
        try:
            ctx = run_step(step, ctx)
        except Exception as exc:  # noqa: BLE001 - 步骤失败按策略处理
            error = "%s: %s" % (type(exc).__name__, exc)
        elapsed = round((time.time() - started) * 1000, 2)
        trace.append({"step": sid, "type": step.get("type"), "kind": kind,
                      "ok": not error, "ms": elapsed, "error": error})
        if error:
            if logger:
                logger("[Pipeline] 步骤失败 %s | %s | 策略 %s"
                       % (sid, error, step.get("on_error") or "abort"))
            policy = step.get("on_error") or "abort"
            if policy in ("fallback", "skip"):
                continue
            raise PipelineError("步骤 %s 失败: %s" % (sid, error))
    return ctx


def default_pipeline_v1():
    """等价于当前硬编码顺序的默认流水线（阶段 1 仅覆盖可纯函数化的段）。"""
    return [
        {"id": "ingest", "name": "入参解析", "type": "ingest.request",
         "kind": "adapter", "on_error": "abort"},
        {"id": "model", "name": "模型选择", "type": "route.model",
         "kind": "adapter", "on_error": "fallback"},
        {"id": "cloud", "name": "云端参数构建", "type": "emit.cloud_nodes",
         "kind": "adapter", "when": {"request.backend": "cloud"},
         "on_error": "abort"},
        {"id": "comfy", "name": "本地工作流构建", "type": "emit.comfy_workflow",
         "kind": "adapter", "when": {"request.backend": "local"},
         "on_error": "abort"},
    ]
