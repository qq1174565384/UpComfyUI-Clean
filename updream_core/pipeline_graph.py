# -*- coding: utf-8 -*-
"""流水线图模型：借鉴 ComfyUI 的节点 + 链接结构。

阶段 1 只做模型与兼容执行：
- 节点：{id, type, params, inputs, outputs}
- 链接：inputs 里的 [源节点, 输出序号] 表示依赖
- 执行：拓扑排序后逐节点调用现有步骤处理器，行为与线性流水线一致
- 后续阶段可在节点处理器里直接读取 params["__inputs__"] 获得上游产物

图只是现有步骤的另一种描述，不改变外部端口行为。
"""

from . import pipeline

GRAPH_VERSION = 1
_STEP_KEYS = ("id", "type", "name", "kind", "params", "enabled", "when",
              "on_error")


class GraphError(ValueError):
    """图校验或执行失败。"""


def descriptor(type_name):
    """返回节点类型描述（输入/输出路径、字段、是否联网）。"""
    entry = pipeline.get(type_name)
    if entry is None:
        return None
    return {
        "class_type": entry["type"],
        "label": entry.get("label"),
        "kind": entry.get("kind"),
        "network": bool(entry.get("network")),
        "inputs": list(entry.get("consumes") or []),
        "outputs": list(entry.get("produces") or []),
        "fields": list(entry.get("fields") or []),
    }


def _step_of(node):
    step = {key: node[key] for key in _STEP_KEYS if key in node}
    step["type"] = node.get("type")
    step["params"] = dict(node.get("params") or {})
    return step


def graph_from_steps(steps, graph_id="default_v1", name="默认流水线"):
    """把线性步骤转成图：按 consumes/produces 路径自动连边。"""
    nodes = {}
    produced = {}
    for index, step in enumerate(steps or [], 1):
        type_name = str(step.get("type") or "")
        entry = pipeline.get(type_name) or {}
        node_id = str(step.get("id") or "n%d" % index)
        if node_id in nodes:
            node_id = "%s_%d" % (node_id, index)
        inputs = {}
        for path in entry.get("consumes") or []:
            source = produced.get(path)
            if source and source[0] != node_id:
                inputs[path] = [source[0], source[1]]
        node = _step_of(dict(step, id=node_id, type=type_name))
        node["inputs"] = inputs
        node["outputs"] = list(entry.get("produces") or [])
        nodes[node_id] = node
        for out_index, path in enumerate(node["outputs"]):
            produced[path] = (node_id, out_index)
    return {"id": graph_id, "name": name, "version": GRAPH_VERSION,
            "nodes": nodes}


def default_graph():
    return graph_from_steps(pipeline.default_pipeline_v1(),
                            graph_id=pipeline.PIPELINE_ID,
                            name="默认流水线")


def graph_edges(graph):
    """展开为 [源节点, 输出序号, 目标节点, 输入路径] 列表。"""
    edges = []
    for node_id, node in (graph.get("nodes") or {}).items():
        for path, link in (node.get("inputs") or {}).items():
            if isinstance(link, (list, tuple)) and len(link) == 2:
                edges.append([str(link[0]), link[1], node_id, path])
    return edges


def _dependencies(graph, node_id):
    deps = []
    for link in ((graph.get("nodes") or {}).get(node_id) or {}).get("inputs", {}).values():
        if isinstance(link, (list, tuple)) and len(link) == 2:
            deps.append(str(link[0]))
    return deps


def topological_order(graph):
    """稳定拓扑排序；发现环时抛 GraphError。"""
    nodes = graph.get("nodes") or {}
    indegree = {node_id: 0 for node_id in nodes}
    downstream = {node_id: [] for node_id in nodes}
    for node_id in nodes:
        for dep in _dependencies(graph, node_id):
            if dep not in nodes:
                continue
            indegree[node_id] += 1
            downstream[dep].append(node_id)
    ready = [node_id for node_id in nodes if indegree[node_id] == 0]
    order = []
    while ready:
        node_id = ready.pop(0)
        order.append(node_id)
        for target in downstream[node_id]:
            indegree[target] -= 1
            if indegree[target] == 0:
                ready.append(target)
    if len(order) != len(nodes):
        cycle = [node_id for node_id in nodes if indegree[node_id] > 0]
        raise GraphError("流水线存在环: %s" % ", ".join(cycle))
    return order


def validate_graph(graph):
    """校验节点、链接与拓扑；返回 {ok, errors, warnings}。"""
    errors = []
    warnings = []
    nodes = graph.get("nodes")
    if not isinstance(nodes, dict) or not nodes:
        return {"ok": False, "errors": ["图为空"], "warnings": []}
    for node_id, node in nodes.items():
        if str(node.get("id") or "") != str(node_id):
            errors.append("节点 id 不一致: %s" % node_id)
        type_name = node.get("type")
        entry = pipeline.get(type_name)
        if entry is None:
            errors.append("未注册的节点类型: %s" % type_name)
            continue
        outputs = node.get("outputs")
        if outputs is None:
            outputs = list(entry.get("produces") or [])
        for path, link in (node.get("inputs") or {}).items():
            if not isinstance(link, (list, tuple)) or len(link) != 2:
                continue  # 字面量输入
            source, index = str(link[0]), link[1]
            if source not in nodes:
                errors.append("%s 的输入 %s 引用了不存在的节点 %s"
                              % (node_id, path, source))
                continue
            source_outputs = (nodes[source].get("outputs")
                              if nodes[source].get("outputs") is not None
                              else list((pipeline.get(nodes[source].get("type")) or {})
                                        .get("produces") or []))
            if not isinstance(index, int) or index < 0 or index >= len(source_outputs):
                errors.append("%s 的输入 %s 输出序号越界: %r"
                              % (node_id, path, index))
            elif nodes[source].get("type") and path not in (entry.get("consumes") or []):
                warnings.append("%s 未声明读取 %s" % (node_id, path))
    try:
        order = topological_order(graph)
        if len(order) != len(nodes):
            errors.append("拓扑排序未覆盖全部节点")
    except GraphError as exc:
        errors.append(str(exc))
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def _resolve_input(value, outputs):
    if isinstance(value, (list, tuple)) and len(value) == 2:
        source, index = str(value[0]), value[1]
        if source in outputs and isinstance(index, int):
            values = outputs[source]
            if 0 <= index < len(values):
                return values[index]
            return None
    return value


def run_graph(ctx, graph, logger=None):
    """按拓扑顺序执行图；节点间链接值写入 params["__inputs__"]。"""
    result = validate_graph(graph)
    if not result["ok"]:
        raise GraphError("图校验失败: %s" % "; ".join(result["errors"]))
    outputs = {}
    for node_id in topological_order(graph):
        node = graph["nodes"][node_id]
        resolved = {}
        for path, link in (node.get("inputs") or {}).items():
            resolved[path] = _resolve_input(link, outputs)
        step = _step_of(node)
        if resolved:
            step["params"]["__inputs__"] = resolved
        pipeline.run_pipeline(ctx, [step], logger=logger)
        node_outputs = [pipeline.resolve(ctx, path) for path in node.get("outputs") or []]
        outputs[node_id] = node_outputs
    ctx.setdefault("meta", {})["graph"] = {
        "id": graph.get("id") or "",
        "version": graph.get("version") or GRAPH_VERSION,
        "outputs": outputs,
    }
    return ctx
