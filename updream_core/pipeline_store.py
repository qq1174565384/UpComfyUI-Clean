# -*- coding: utf-8 -*-
"""流水线配置读写与校验。

存储位置：data/pipelines.json
结构：{"version": 1, "pipelines": [...], "bindings": {"8000": "default_v1"}}

内置流水线 default_v1 由代码生成（不可修改、不可删除），用户改动请复制后另存。
"""

import json
import os
import re
import threading

from . import paths, pipeline, pipeline_executors, pipeline_graph, pipeline_steps  # noqa: F401 触发步骤注册

SCHEMA = "upcomfy.pipelines"
VERSION = 1
BUILTIN_ID = pipeline.PIPELINE_ID
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,39}$")

_LOCK = threading.Lock()
_PATH = os.path.join(paths.DATA_DIR, "pipelines.json")


def _builtin():
    return {
        "id": BUILTIN_ID,
        "name": "默认流水线",
        "description": "与现有执行顺序等价的参考实现；不可修改，请复制后编辑",
        "builtin": True,
        "steps": pipeline.default_pipeline_v1(),
    }


def _normalize(doc):
    if not isinstance(doc, dict):
        doc = {}
    items = [item for item in (doc.get("pipelines") or []) if isinstance(item, dict)]
    if not any(item.get("id") == BUILTIN_ID for item in items):
        items.insert(0, _builtin())
    bindings = {str(key): str(value) for key, value in (doc.get("bindings") or {}).items()
                if str(value or "").strip()}
    return {"version": VERSION, "pipelines": items, "bindings": bindings}


def load():
    try:
        with open(_PATH, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, json.JSONDecodeError):
        # 首次运行使用随包默认参数链路，缺失时退回仅含内置流水线
        try:
            with open(paths.DEFAULT_PIPELINES_FILE, "r", encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, json.JSONDecodeError):
            doc = {}
    return _normalize(doc)


def _write(doc):
    tmp = _PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, _PATH)


def catalog():
    """已注册步骤清单，按类别排序供编辑器分组展示。"""
    order = {kind: index for index, kind in enumerate(pipeline.KINDS)}
    items = sorted(pipeline.registered(),
                   key=lambda item: (order.get(item["kind"], 9), item["type"]))
    return [{"type": item["type"], "kind": item["kind"], "summary": item["summary"],
             "label": item.get("label") or item["type"],
             "fields": item.get("fields") or [],
             "consumes": item.get("consumes") or [],
             "produces": item.get("produces") or [],
             "network": bool(item.get("network", True))}
            for item in items]


def payload():
    doc = load()
    return {
        "ok": True,
        "version": doc["version"],
        "pipelines": doc["pipelines"],
        "bindings": doc["bindings"],
        "builtin_id": BUILTIN_ID,
        "catalog": catalog(),
        "kinds": list(pipeline.KINDS),
        "policies": list(pipeline.POLICIES),
        "graph_default": pipeline_graph.default_graph(),
    }


def _clean_step(raw, index, errors):
    if not isinstance(raw, dict):
        errors.append("第 %d 步必须是对象" % (index + 1))
        return None
    type_name = str(raw.get("type") or "").strip()
    entry = pipeline.get(type_name)
    if entry is None:
        errors.append("第 %d 步类型未注册：%s" % (index + 1, type_name or "（空）"))
        return None
    step_id = str(raw.get("id") or type_name.replace(".", "-")).strip()
    if not ID_PATTERN.match(step_id):
        errors.append("第 %d 步 id 非法：%s" % (index + 1, step_id or "（空）"))
        step_id = type_name
    on_error = str(raw.get("on_error") or "abort").strip()
    if on_error not in pipeline.POLICIES:
        errors.append("第 %d 步失败策略非法：%s" % (index + 1, on_error))
        on_error = "abort"
    when = raw.get("when")
    if when is not None and not isinstance(when, dict):
        errors.append("第 %d 步 when 必须是对象" % (index + 1))
        when = {}
    when = {str(key).strip(): value for key, value in (when or {}).items()
            if str(key).strip()}
    params = raw.get("params")
    if params is not None and not isinstance(params, dict):
        errors.append("第 %d 步 params 必须是对象" % (index + 1))
        params = {}
    enabled = raw.get("enabled", True)
    enabled = not (enabled is False or str(enabled).strip().lower() == "false")
    return {
        "id": step_id,
        "name": str(raw.get("name") or "").strip()[:40],
        "type": type_name,
        "kind": entry["kind"],
        "enabled": enabled,
        "when": when or {},
        "on_error": on_error,
        "params": params or {},
    }


def validate(item):
    """返回 (清理后的流水线, 错误列表, 提示列表)。"""
    errors, warnings = [], []
    if not isinstance(item, dict):
        return None, ["流水线必须是 JSON 对象"], []
    pipeline_id = str(item.get("id") or "").strip()
    if not ID_PATTERN.match(pipeline_id):
        errors.append("id 只能用小写字母/数字/下划线/短横线，且不超过 40 字符")
    if pipeline_id == BUILTIN_ID:
        errors.append("内置流水线不可修改，请复制后另存")
    name = str(item.get("name") or "").strip()
    if not name:
        errors.append("名称不能为空")
    elif len(name) > 40:
        errors.append("名称不能超过 40 字符")
    raw_steps = item.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        errors.append("至少需要一个步骤")
        raw_steps = []
    if len(raw_steps) > 40:
        errors.append("步骤不能超过 40 个")
    steps, seen = [], set()
    for index, raw in enumerate(raw_steps[:40]):
        step = _clean_step(raw, index, errors)
        if step is None:
            continue
        if step["id"] in seen:
            errors.append("步骤 id 重复：%s" % step["id"])
        seen.add(step["id"])
        steps.append(step)
    kinds = [step["kind"] for step in steps]
    if steps and "adapter" not in kinds:
        warnings.append("没有 adapter 步骤：入参与出参可能无法转换")
    if steps and "executor" not in kinds:
        warnings.append("没有 executor 步骤：不会真正提交任务")
    clean = {
        "id": pipeline_id,
        "name": name,
        "description": str(item.get("description") or "").strip()[:200],
        "builtin": False,
        "steps": steps,
    }
    return clean, errors, warnings


def save_pipeline(item):
    """新增或更新一条流水线；返回 {ok, pipeline?, errors?, warnings?}。"""
    clean, errors, warnings = validate(item)
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings}
    with _LOCK:
        doc = load()
        items = [entry for entry in doc["pipelines"]
                 if entry.get("id") != clean["id"]]
        items.append(clean)
        items.sort(key=lambda entry: (entry.get("id") != BUILTIN_ID,
                                      str(entry.get("name") or "")))
        doc["pipelines"] = items
        _write(doc)
    return {"ok": True, "pipeline": clean, "warnings": warnings}


def delete_pipeline(pipeline_id):
    pipeline_id = str(pipeline_id or "").strip()
    if not pipeline_id:
        return {"ok": False, "errors": ["缺少 id"]}
    if pipeline_id == BUILTIN_ID:
        return {"ok": False, "errors": ["内置流水线不可删除"]}
    with _LOCK:
        doc = load()
        bound = [port for port, pid in doc["bindings"].items() if pid == pipeline_id]
        if bound:
            return {"ok": False,
                    "errors": ["流水线仍被端口绑定：%s" % "、".join(sorted(bound))]}
        before = len(doc["pipelines"])
        doc["pipelines"] = [entry for entry in doc["pipelines"]
                            if entry.get("id") != pipeline_id]
        if len(doc["pipelines"]) == before:
            return {"ok": False, "errors": ["流水线不存在：%s" % pipeline_id]}
        _write(doc)
    return {"ok": True, "id": pipeline_id}


def bind_port(port_id, pipeline_id):
    """端口绑定流水线；pipeline_id 为空表示解绑。"""
    port_id = str(port_id or "").strip()
    pipeline_id = str(pipeline_id or "").strip()
    if not port_id.isdigit():
        return {"ok": False, "errors": ["端口号必须是数字"]}
    with _LOCK:
        doc = load()
        if pipeline_id:
            if not any(entry.get("id") == pipeline_id for entry in doc["pipelines"]):
                return {"ok": False, "errors": ["流水线不存在：%s" % pipeline_id]}
            doc["bindings"][port_id] = pipeline_id
        else:
            doc["bindings"].pop(port_id, None)
        _write(doc)
    return {"ok": True, "port": port_id, "pipeline": pipeline_id}
