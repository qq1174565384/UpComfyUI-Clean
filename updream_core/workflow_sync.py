"""ComfyUI 工作流自动发现：UI→API 转换、增量扫描、自动入库、自动建端口。

设计原则：
- 只处理 user/default/workflows 下的 JSON；已处理过的文件按内容 sha1 跳过。
- UI 格式优先用节点自带的 widget 元数据转换；缺少元数据时退回 /object_info 顺序。
- 转换不了的工作流不猜：复制到「待导出目录」，并提示用户导出 API JSON 到收件目录。
- 自动导入只做规则映射，不调用 LLM，避免启动时等待与额外费用。
"""

import hashlib
import json
import os
import re
import shutil
import threading
import time

from . import config_store, paths, port_process, rtx_repair, schema, updream_client, workflow_import

INBOX_DIR = os.path.join(paths.DATA_DIR, "workflow_inbox")
NEED_API_DIR = os.path.join(paths.DATA_DIR, "workflow_need_api")
STATE_FILE = os.path.join(paths.DATA_DIR, "workflow_scan_state.json")
INBOX_README = "请把 API 格式 JSON 放到这里.txt"

CONTROL_VALUES = {"fixed", "increment", "decrement", "randomize"}
FRONTEND_ONLY = {"Note", "MarkdownNote", "Reroute", "PrimitiveNode"}
NON_EXPORTABLE = {"SetNode", "GetNode"}
PORT_CANDIDATES = [str(n) for n in range(8024, 8100, 2)]

_LOCK = threading.RLock()
_MISSING = object()


class _ConvertError(Exception):
    pass


# ---------------- UI → API 转换 ----------------


def _links_map(raw):
    links = {}
    for item in raw.get("links") or []:
        if isinstance(item, dict):
            link_id = item.get("id")
            origin = item.get("origin_id")
            origin_slot = item.get("origin_slot")
            target = item.get("target_id")
            target_slot = item.get("target_slot")
        elif isinstance(item, (list, tuple)) and len(item) >= 5:
            link_id, origin, origin_slot, target, target_slot = item[:5]
        else:
            continue
        if link_id is None or origin is None:
            continue
        links[str(link_id)] = {
            "origin": str(origin),
            "origin_slot": int(origin_slot or 0),
            "target": str(target),
            "target_slot": int(target_slot or 0),
        }
    return links


def _resolve_link(link_id, by_id, links, depth=0):
    """把连线解析成 [节点 id, 输出槽]；Reroute 透传，Primitive 直接取字面值。"""
    link = links.get(str(link_id))
    if not link or depth > 10:
        return None
    origin = by_id.get(link["origin"])
    if origin is None:
        return None
    node_type = origin.get("type")
    if origin.get("mode") == 4:
        return _resolve_bypass(origin, link, by_id, links, depth)
    if node_type == "Reroute":
        for inp in origin.get("inputs") or []:
            if isinstance(inp, dict) and inp.get("link") is not None:
                return _resolve_link(inp["link"], by_id, links, depth + 1)
        return None
    if node_type == "PrimitiveNode":
        values = origin.get("widgets_values")
        if isinstance(values, list) and values:
            return values[0]
        return None
    return [link["origin"], link["origin_slot"]]


def _resolve_bypass(origin, link, by_id, links, depth):
    """bypass 节点不导出：把同类型的上游输入直接透传给下游。"""
    outputs = origin.get("outputs") or []
    slot = link["origin_slot"]
    out_type = ""
    if 0 <= slot < len(outputs) and isinstance(outputs[slot], dict):
        out_type = str(outputs[slot].get("type") or "")
    candidates = []
    for inp in origin.get("inputs") or []:
        if not isinstance(inp, dict) or inp.get("link") is None:
            continue
        inp_type = str(inp.get("type") or "")
        if out_type and inp_type and inp_type != out_type:
            continue
        candidates.append(inp)
    for name in ("model", "clip", "vae", "conditioning", "positive", "image",
                 "latent", "samples", "audio", "pixels", "noise", "guider",
                 "sampler", "sigmas"):
        for inp in candidates:
            if str(inp.get("name") or "").lower() == name:
                return _resolve_link(inp["link"], by_id, links, depth + 1)
    if len(candidates) == 1:
        return _resolve_link(candidates[0]["link"], by_id, links, depth + 1)
    if not candidates:
        return None
    raise _ConvertError(
        "节点 %s（%s）处于 bypass，且无法确定透传的上游输入；请在 ComfyUI 里导出 API 格式" % (
            origin.get("id"), origin.get("type")))


def _spec_parts(spec):
    block = (spec or {}).get("input") or {}
    return block.get("required") or {}, block.get("optional") or {}


def _spec_is_widget(rule):
    if isinstance(rule, str):
        return rule in ("INT", "FLOAT", "STRING", "BOOLEAN")
    if isinstance(rule, list):
        if not rule:
            return False
        if len(rule) >= 2 and isinstance(rule[1], dict):
            return not rule[1].get("forceInput")
        return True
    return False


def _prune_inputs(api_inputs, spec):
    """丢掉前端专用字段（如 LoadImage 的 upload），保留点号组合输入。"""
    if not spec:
        return
    required, optional = _spec_parts(spec)
    allowed = set(required) | set(optional)
    for key in list(api_inputs):
        if key in allowed or "." in key:
            continue
        api_inputs.pop(key, None)


def _convert_node(node, by_id, links, spec):
    inputs = node.get("inputs") or []
    widgets = node.get("widgets_values")
    widget_list = widgets if isinstance(widgets, list) else None
    widget_dict = widgets if isinstance(widgets, dict) else None
    has_meta = any(isinstance(i, dict) and i.get("widget") for i in inputs)
    out = {}
    consumed = 0

    for inp in inputs:
        if not isinstance(inp, dict):
            continue
        name = str(inp.get("name") or "").strip()
        if not name:
            continue
        link = inp.get("link")
        meta = inp.get("widget")
        if link is not None:
            value = _resolve_link(link, by_id, links)
            if value is not None:
                out[name] = value
        if not meta:
            continue
        raw_value = _MISSING
        if widget_dict is not None:
            raw_value = widget_dict.get(name, _MISSING)
            if raw_value is _MISSING and isinstance(meta, dict):
                raw_value = meta.get("value", _MISSING)
        elif widget_list is not None and consumed < len(widget_list):
            raw_value = widget_list[consumed]
            consumed += 1
            if (name in ("seed", "noise_seed")
                    and consumed < len(widget_list)
                    and isinstance(widget_list[consumed], str)
                    and widget_list[consumed] in CONTROL_VALUES):
                consumed += 1  # control_after_generate 不是 API 字段
        if name in out:
            continue
        if raw_value is not _MISSING:
            out[name] = raw_value

    if not has_meta and spec and widget_list:
        required, optional = _spec_parts(spec)
        index = 0
        for name, rule in list(required.items()) + list(optional.items()):
            if name in out or not _spec_is_widget(rule):
                continue
            if index >= len(widget_list):
                break
            out[name] = widget_list[index]
            index += 1
            if (name in ("seed", "noise_seed")
                    and index < len(widget_list)
                    and isinstance(widget_list[index], str)
                    and widget_list[index] in CONTROL_VALUES):
                index += 1
    _prune_inputs(out, spec)
    return out


def convert_ui_to_api(raw, object_info=None):
    """把 ComfyUI UI 工作流转换成 API 格式；返回 {ok, workflow, error, warnings}。"""
    result = {"ok": False, "workflow": None, "error": "", "warnings": [], "node_count": 0}
    nodes = raw.get("nodes") if isinstance(raw, dict) else None
    if not isinstance(nodes, list) or not nodes:
        result["error"] = "UI 工作流里没有 nodes"
        return result
    object_info = object_info or {}
    links = _links_map(raw)
    by_id = {str(n.get("id")): n for n in nodes if isinstance(n, dict)}
    api = {}

    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id"))
        node_type = node.get("type")
        if not node_type or node_type in ("Note", "MarkdownNote", "Reroute", "PrimitiveNode"):
            continue
        if node_type in NON_EXPORTABLE:
            result["error"] = "包含 Set/Get 节点（%s），暂不支持自动转换；请在 ComfyUI 里导出 API 格式" % node_type
            return result
        mode = node.get("mode", 0)
        if mode == 2:
            result["warnings"].append("节点 %s（%s）已静音，已跳过" % (node_id, node_type))
            continue
        if mode == 4:
            continue  # bypass 不导出，下游连线会透传到上游
        spec = object_info.get(node_type)
        try:
            inputs = _convert_node(node, by_id, links, spec)
        except _ConvertError as exc:
            result["error"] = str(exc)
            return result
        api[node_id] = {
            "class_type": node_type,
            "inputs": inputs,
            "_meta": {"title": str((node.get("properties") or {}).get("Node name for S&R")
                                   or node_type)},
        }

    if not api:
        result["error"] = "转换后没有任何可提交的节点"
        return result

    # 连线指向被跳过的节点时，API 会直接执行失败，这里提前报出来
    for node_id, node in api.items():
        for key, value in node["inputs"].items():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                if value[0] not in api:
                    result["error"] = "节点 %s 的输入 %s 指向已跳过/不存在的节点 %s" % (
                        node_id, key, value[0])
                    return result

    result.update({"ok": True, "workflow": api, "node_count": len(api)})
    return result


# ---------------- 扫描状态 ----------------


def _state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("files"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"version": 1, "files": {}, "last_scan": ""}


def _save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)


def _sha1(data):
    return hashlib.sha1(data).hexdigest()


def _canonical(payload):
    try:
        return _sha1(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError):
        return ""


def _safe_name(text, limit=60):
    base = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff._-]+", "_", str(text or "")).strip("._")
    return (base or "workflow")[:limit]


def _display_name(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    stem = stem.strip() or "ComfyUI 工作流"
    if re.match(r"^[0-9a-fA-F-]{16,}$", stem):
        return "ComfyUI 工作流 %s" % stem.replace("-", "")[:8]
    return stem[:80]


def _workflow_id(key):
    slug = _safe_name(os.path.splitext(os.path.basename(key))[0], 40)
    return "auto_%s_%s" % (slug, _sha1(key.encode("utf-8"))[:6])


def _existing_hashes(data):
    """已入库工作流文件的内容指纹，用于避免重复导入。"""
    hashes = {}
    for wf in data.get("workflows") or []:
        rel = wf.get("workflow_file")
        if not rel:
            continue
        absolute = paths.resolve(rel)
        try:
            with open(absolute, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        digest = _canonical(payload)
        if digest:
            hashes[digest] = wf.get("id")
    return hashes


def _has_sampler(payload):
    if not isinstance(payload, dict):
        return False
    nodes = payload.get("prompt") if isinstance(payload.get("prompt"), dict) else payload
    for node in nodes.values():
        if not isinstance(node, dict):
            continue
        cls = str(node.get("class_type") or "")
        if "Sampler" in cls or "Guider" in cls:
            return True
    return False


def _comfy_files(data):
    root = rtx_repair._comfy_paths(data)["workflows"]
    files = []
    if not os.path.isdir(root):
        return files
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if not name.lower().endswith(".json"):
                continue
            absolute = os.path.join(dirpath, name)
            rel = os.path.relpath(absolute, root).replace("\\", "/")
            files.append(("comfy:" + rel, absolute))
    return files


def _inbox_files():
    if not os.path.isdir(INBOX_DIR):
        return []
    return [("inbox:" + name, os.path.join(INBOX_DIR, name))
            for name in os.listdir(INBOX_DIR)
            if name.lower().endswith(".json") and os.path.isfile(os.path.join(INBOX_DIR, name))]


def _copy_need_api(path, label):
    os.makedirs(NEED_API_DIR, exist_ok=True)
    target = os.path.join(NEED_API_DIR, _safe_name(label, 80) + ".json")
    if os.path.abspath(path) != os.path.abspath(target):
        try:
            shutil.copy2(path, target)
        except OSError:
            pass
    readme = os.path.join(NEED_API_DIR, INBOX_README)
    if not os.path.exists(readme):
        with open(readme, "w", encoding="utf-8") as f:
            f.write("这些工作流无法自动转换成 API 格式。\n\n"
                    "请在 ComfyUI 里打开对应工作流，使用「导出（API）」/ Save (API Format)\n"
                    "保存成 JSON，然后放到下面的收件目录，控制台会自动导入：\n\n%s\n" % INBOX_DIR)


def _move_inbox(path, sub):
    target_dir = os.path.join(INBOX_DIR, sub)
    os.makedirs(target_dir, exist_ok=True)
    name = os.path.basename(path)
    target = os.path.join(target_dir, name)
    if os.path.exists(target):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = os.path.join(target_dir, "%s_%s" % (stamp, name))
    try:
        shutil.move(path, target)
    except OSError:
        pass


# ---------------- 入库与端口 ----------------


def _publish(store, key, path, payload, report, name):
    workflow_id = _workflow_id(key)
    rel_path = "workflows/library/comfyui/%s.json" % workflow_id
    absolute = os.path.join(paths.BASE_DIR, "workflows", "library", "comfyui",
                            workflow_id + ".json")
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    with open(absolute, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    entry = workflow_import.build_workflow_entry(
        report, name, workflow_id, rel_path,
        tags=["auto-import", "comfyui"], backend="comfyui")
    entry["description"] = "启动/探测时自动从 ComfyUI 转换导入"
    entry["import_source"] = key

    def mutator(config):
        workflows = config.setdefault("workflows", [])
        for index, item in enumerate(workflows):
            if item.get("id") == workflow_id:
                workflows[index] = entry
                break
        else:
            workflows.append(entry)
        registry = config.setdefault("registry", {})
        reg = schema.workflow_registry_entry(entry)
        reg["archived"] = False
        reg["tags"] = ["auto-import", "comfyui"]
        reg["source"] = "comfyui"
        reg["backends"]["local"]["validation"] = {
            "static": "auto", "live": "untested", "checked_at": schema.now_iso()}
        registry[workflow_id] = reg
        return True

    store.mutate(mutator)
    return {"id": workflow_id, "name": name, "file": rel_path}


def _ensure_port(store, workflow, name):
    workflow_id = workflow["id"]
    media_type = workflow.get("type") or "video"
    data = store.read()
    for port in data.get("ports") or []:
        if (port.get("default_workflow") or {}).get("local") == workflow_id:
            return str(port.get("id"))
    used = {str(p.get("id")) for p in data.get("ports") or []}
    port_id = next((pid for pid in PORT_CANDIDATES if pid not in used), "")
    if not port_id:
        port_id = next((str(n) for n in range(8200, 9000) if str(n) not in used), "8200")
    label = ("[本地] %s" % name)[:60]
    port = {
        "id": port_id,
        "label": label,
        "enabled": True,
        "type": media_type,
        "protocol": "seedance_async" if media_type == "video" else "openai_images",
        "backends": {"local": True, "cloud": False, "cli": False, "local_concurrency": 1},
        "default_workflow": {"local": workflow_id, "cloud": "", "cli": ""},
        "updream_client": {"api_base": "http://127.0.0.1:%s" % port_id},
    }
    schema._normalize_port(port, data.get("workflows") or [])
    store.upsert_port(port)

    def mutator(config):
        mapping = config.setdefault("settings", {}).setdefault("port_workflows", {})
        mapping[port_id] = workflow_id
        return True
    store.mutate(mutator)
    return port_id


# ---------------- 主流程 ----------------


def scan(import_new=True, bind_ports=True, sync_updream=True, start_ports=True,
         use_llm=False, source="manual"):
    with _LOCK:
        os.makedirs(INBOX_DIR, exist_ok=True)
        store = config_store.ConfigStore()
        data = store.read()
        state = _state()
        result = {
            "ok": True,
            "source": source,
            "scanned": 0,
            "imported": [],
            "skipped": [],
            "failed": [],
            "ports": [],
            "inbox": INBOX_DIR,
            "need_api_dir": NEED_API_DIR,
            "comfy_dir": rtx_repair._comfy_paths(data)["workflows"],
            "started_at": schema.now_iso(),
        }
        files = _comfy_files(data) + _inbox_files()
        result["scanned"] = len(files)
        if not files:
            state["last_scan"] = schema.now_iso()
            _save_state(state)
            return result

        settings = data.get("settings") or {}
        base = data.get("base") or {}
        comfy_url = ((base.get("comfyui") or {}).get("url") or "").strip()
        object_info = None
        if comfy_url:
            object_info, _err = workflow_import.fetch_object_info(comfy_url, timeout=5)
        analysis_url = comfy_url if object_info else ""
        llm_config = None
        if use_llm:
            llm_config = {
                "base_url": (base.get("llm") or {}).get("base_url") or "",
                "api_key": (base.get("llm") or {}).get("api_key") or "",
                "model": (base.get("llm") or {}).get("model") or "",
                "endpoint_id": (base.get("llm") or {}).get("endpoint_id") or "",
            }
        known = _existing_hashes(data)
        seen_hashes = set(known.keys())

        for key, path in files:
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if size > 8 * 1024 * 1024:
                continue
            try:
                with open(path, "rb") as f:
                    raw_bytes = f.read()
                text = raw_bytes.decode("utf-8-sig")
                raw = json.loads(text)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                result["failed"].append({"file": key, "error": "读取失败：%s" % exc})
                continue
            digest = _sha1(raw_bytes)
            previous = state["files"].get(key) or {}
            if previous.get("sha1") == digest and previous.get("status") in (
                    "imported", "skipped", "failed"):
                if previous.get("status") == "failed":
                    result["failed"].append({"file": key,
                                             "error": previous.get("error") or "上次转换失败",
                                             "workflow_id": ""})
                continue
            if not import_new:
                result["skipped"].append({"file": key, "reason": "仅检测，未导入"})
                continue

            warnings = []
            label = os.path.splitext(os.path.basename(path))[0]
            if workflow_import.is_ui_format(raw):
                converted = convert_ui_to_api(raw, object_info)
                if not converted["ok"]:
                    _record_failed(state, key, digest, path, label, converted["error"])
                    result["failed"].append({"file": key, "error": converted["error"]})
                    continue
                payload = converted["workflow"]
                warnings = converted["warnings"]
            else:
                payload = raw

            fingerprint = _canonical(payload)
            if fingerprint and fingerprint in seen_hashes:
                _record_skip(state, key, digest, "内容已存在于工作流库")
                result["skipped"].append({"file": key, "reason": "已存在于工作流库"})
                continue

            report = workflow_import.analyze(
                payload, "", analysis_url, object_info=object_info,
                llm_config=llm_config, use_llm=bool(llm_config))
            if not report.get("ok"):
                code = (report.get("error") or {}).get("code") or ""
                message = (report.get("error") or {}).get("message") or "解析失败"
                if code == "E_NOT_WORKFLOW":
                    _record_skip(state, key, digest, message)
                    result["skipped"].append({"file": key, "reason": message})
                else:
                    _record_failed(state, key, digest, path, label, message)
                    result["failed"].append({"file": key, "error": message})
                continue

            mapping = report.get("mapping") or {}
            if not mapping.get("prompt_node"):
                if not _has_sampler(payload):
                    reason = "不是提示词生成类工作流（超分/插帧/后处理）"
                    _record_skip(state, key, digest, reason)
                    result["skipped"].append({"file": key, "reason": reason})
                else:
                    message = "未识别到提示词节点，需在 ComfyUI 里导出 API 格式"
                    _record_failed(state, key, digest, path, label, message)
                    result["failed"].append({"file": key, "error": message})
                continue

            if fingerprint:
                seen_hashes.add(fingerprint)
            name = _display_name(path)
            published = _publish(store, key, path, payload, report, name)
            published["warnings"] = warnings
            result["imported"].append(published)

            if bind_ports:
                try:
                    port_id = _ensure_port(store, {
                        "id": published["id"], "type": report.get("media_type") or "video",
                    }, name)
                    result["ports"].append({"id": port_id, "workflow_id": published["id"]})
                    if sync_updream:
                        current = store.read()
                        port_cfg = next(
                            (item for item in (current.get("ports") or [])
                             if str(item.get("id")) == str(port_id)), {})
                        synced = updream_client.upsert_api_config(
                            port_id, name, report.get("media_type") or "video",
                            settings=settings,
                            api_key=updream_client.port_api_key(
                                port_cfg, current.get("base") or {}))
                        if synced.get("ok"):
                            result.setdefault("updream", []).append(synced)
                    if start_ports:
                        threading.Thread(target=port_process.start_port,
                                         args=(port_id,), daemon=True).start()
                except Exception as exc:  # 端口/客户端异常不应中断导入
                    result.setdefault("warnings", []).append(
                        "端口创建失败 %s：%s" % (published["id"], exc))

            _record_imported(state, key, digest, published["id"])
            if key.startswith("inbox:"):
                _move_inbox(path, "imported")

        state["last_scan"] = schema.now_iso()
        _save_state(state)
        return result


def _record_imported(state, key, digest, workflow_id):
    state["files"][key] = {"sha1": digest, "status": "imported",
                           "workflow_id": workflow_id, "updated_at": schema.now_iso()}


def _record_skip(state, key, digest, reason):
    state["files"][key] = {"sha1": digest, "status": "skipped",
                           "reason": reason, "updated_at": schema.now_iso()}


def _record_failed(state, key, digest, path, label, error):
    state["files"][key] = {"sha1": digest, "status": "failed", "error": error,
                           "updated_at": schema.now_iso()}
    _copy_need_api(path, label)


def status():
    state = _state()
    files = []
    for key, item in (state.get("files") or {}).items():
        row = {"file": key}
        row.update(item or {})
        files.append(row)
    files.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
    return {
        "ok": True,
        "last_scan": state.get("last_scan") or "",
        "inbox": INBOX_DIR,
        "need_api_dir": NEED_API_DIR,
        "files": files[:80],
        "imported": len([f for f in files if f.get("status") == "imported"]),
        "failed": len([f for f in files if f.get("status") == "failed"]),
        "skipped": len([f for f in files if f.get("status") == "skipped"]),
    }