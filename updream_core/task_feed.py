"""任务队列聚合：把 ComfyUI、算力共享、Tela 与长视频队列统一成前端卡片。

所有来源都做降级处理：任何一个来源不可用或解析失败，只跳过该来源，不影响整页。
ComfyUI 的 /history 响应较大，解析结果短时缓存，避免每次刷新都全量解析。
"""

import json
import os
import re
import time
from datetime import datetime
from urllib.parse import urlencode

from . import comfy_client, longvideo_queue, p2p_share, paths

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif", ".tif", ".tiff")
VIDEO_EXTS = (".mp4", ".webm", ".mov", ".mkv", ".gif", ".m4v")
COMFY_HISTORY_LIMIT = 40
COMFY_CACHE_SECONDS = 8.0

_STATUS_LABEL = {
    "queued": "排队中",
    "running": "执行中",
    "succeeded": "已完成",
    "failed": "失败",
    "canceled": "已取消",
}

_COMFY_CACHE = {"url": "", "ts": 0.0, "items": []}


def _media_kind(name):
    lower = str(name or "").lower()
    if lower.endswith(VIDEO_EXTS):
        return "video"
    if lower.endswith(IMAGE_EXTS):
        return "image"
    return "file"


def _epoch(value):
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        try:
            return datetime.fromisoformat(text).timestamp()
        except ValueError:
            pass
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
            try:
                return datetime.strptime(text, fmt).timestamp()
            except ValueError:
                continue
    return 0.0


def _read_json(path, limit=512 * 1024):
    try:
        if os.path.getsize(path) > limit:
            return None
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _read_text(path, limit=8192):
    try:
        with open(path, "rb") as f:
            raw = f.read(limit)
        return raw.decode("utf-8", "replace").strip()
    except OSError:
        return ""


def _view_url(filename, subfolder="", folder_type="output", width=0):
    query = urlencode({
        "filename": filename,
        "subfolder": subfolder or "",
        "type": folder_type or "output",
    })
    url = "/api/v2/p2p/view?" + query
    if width:
        url += "&w=%d" % width
    return url


def _p2p_asset_url(job_id, name, width=0):
    query = urlencode({"job": job_id, "name": name})
    url = "/api/v2/p2p/asset?" + query
    if width:
        url += "&w=%d" % width
    return url


def _tela_asset_url(task_id, name, width=0):
    query = urlencode({"source": "tela", "task": task_id, "name": name})
    url = "/api/v2/tasks/asset?" + query
    if width:
        url += "&w=%d" % width
    return url


def _elapsed_seconds(created, finished, status):
    """生成耗时：完成态取 finished-created，执行中取当前时间-created。"""
    try:
        created = float(created or 0)
        finished = float(finished or 0)
    except (TypeError, ValueError):
        return 0.0
    if created <= 0:
        return 0.0
    if finished >= created > 0:
        return finished - created
    if status == "running":
        return max(0.0, time.time() - created)
    return 0.0


def _item(source, source_label, item_id, status, prompt, **extra):
    status = status if status in _STATUS_LABEL else "running"
    data = {
        "source": source,
        "source_label": source_label,
        "id": str(item_id or ""),
        "status": status,
        "status_label": _STATUS_LABEL[status],
        "prompt": prompt or "",
        "created": 0.0,
        "finished": 0.0,
        "elapsed": 0.0,
        "params": [],
        "refs": [],
        "outputs": [],
        "meta": [],
        "error": "",
    }
    data.update(extra)
    if not data.get("refs"):
        data["refs"] = []
    if not data.get("outputs"):
        data["outputs"] = []
    params = data.get("params") or []
    data["params"] = [str(text) for text in params if str(text).strip()][:12]
    elapsed = data.get("elapsed")
    if not isinstance(elapsed, (int, float)) or elapsed <= 0:
        elapsed = _elapsed_seconds(data.get("created"), data.get("finished"), status)
    data["elapsed"] = round(float(elapsed or 0), 1)
    return data


# ---------------- ComfyUI ----------------

def _comfy_nodes(entry):
    prompt = (entry or {}).get("prompt")
    if isinstance(prompt, dict):
        return prompt
    if isinstance(prompt, (list, tuple)) and len(prompt) >= 3 and isinstance(prompt[2], dict):
        return prompt[2]
    return {}


def _comfy_prompt_text(nodes):
    candidates = []
    for node in (nodes or {}).values():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        class_type = str(node.get("class_type") or "").lower()
        for key in ("text", "prompt", "positive_prompt"):
            value = inputs.get(key)
            if isinstance(value, str) and value.strip():
                text = value.strip()
                priority = 0 if ("clip" in class_type and key == "text") else (
                    1 if key == "prompt" else 2)
                candidates.append((priority, -len(text), text))
        value = inputs.get("value")
        if isinstance(value, str) and len(value.strip()) >= 16:
            candidates.append((3, -len(value.strip()), value.strip()))
    if not candidates:
        return ""
    candidates.sort()
    text = candidates[0][2]
    return text if len(text) <= 1200 else text[:1200] + "…"


def _comfy_refs(nodes):
    refs, seen = [], set()
    for node in (nodes or {}).values():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for value in inputs.values():
            values = value if isinstance(value, list) else [value]
            for entry in values:
                if not isinstance(entry, str) or len(entry) > 260:
                    continue
                name = entry.strip().replace("\\", "/")
                if not name or _media_kind(name) != "image":
                    continue
                base = name.rsplit("/", 1)[-1]
                subfolder = name[:-len(base)].strip("/")
                key = (base, subfolder)
                if key in seen:
                    continue
                seen.add(key)
                refs.append({
                    "name": base,
                    "kind": "image",
                    "full": _view_url(base, subfolder, "input"),
                    "thumb": _view_url(base, subfolder, "input", 160),
                })
    return refs[:12]


def _comfy_output_files(entry):
    outputs = (entry or {}).get("outputs")
    if not isinstance(outputs, dict):
        return []
    files = []
    for out in outputs.values():
        if not isinstance(out, dict):
            continue
        for key in ("videos", "images", "gifs", "audio", "h3_video", "files"):
            values = out.get(key)
            if not isinstance(values, list):
                continue
            for item in values:
                if isinstance(item, dict) and item.get("filename"):
                    folder_type = str(item.get("type") or "output")
                    # 上传素材也会出现在 outputs 里（type=input），不属于生成结果
                    if folder_type == "input":
                        continue
                    files.append({
                        "filename": str(item.get("filename")),
                        "subfolder": str(item.get("subfolder") or ""),
                        "type": folder_type,
                    })
        for item in out.get("longforge") or []:
            if not isinstance(item, dict):
                continue
            preview = item.get("preview") or ((item.get("head") or {}).get("preview") or {}).get("file")
            if not preview:
                continue
            rel = str(preview).replace("\\", "/")
            lower = rel.lower()
            marker = "/comfyui/output/"
            if marker in lower:
                rel = rel[lower.index(marker) + len(marker):]
            elif lower.startswith("comfyui/output/"):
                rel = rel[len("comfyui/output/"):]
            rel = rel.lstrip("/")
            name = rel.rsplit("/", 1)[-1]
            if name:
                files.append({
                    "filename": name,
                    "subfolder": rel[:-len(name)].strip("/"),
                    "type": "output",
                })
    # 同一文件可能同时出现在预览节点与保存节点，优先保留 output
    merged = {}
    for item in files:
        key = (item["filename"], item["subfolder"])
        if key not in merged or item["type"] == "output":
            merged[key] = item
    return list(merged.values())[:8]


def _comfy_outputs(entry):
    outputs = []
    for file in _comfy_output_files(entry):
        kind = _media_kind(file["filename"])
        full = _view_url(file["filename"], file["subfolder"], file["type"])
        outputs.append({
            "name": file["filename"],
            "kind": kind,
            "url": full,
            "thumb": (_view_url(file["filename"], file["subfolder"], file["type"], 640)
                      if kind == "image" else ""),
        })
    return outputs


def _num_text(value):
    if isinstance(value, bool):
        return ""
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return ("%.3f" % value).rstrip("0").rstrip(".")
    return str(value)


def _comfy_duration(nodes):
    """PrimitiveFloat -> ComfyMathExpression(含 24fps 换算) 的秒数。"""
    consumers = {}
    for node in (nodes or {}).values():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for value in inputs.values():
            if isinstance(value, list) and len(value) == 2:
                consumers.setdefault(str(value[0]), []).append((node, inputs))
    for node_id, node in (nodes or {}).items():
        if not isinstance(node, dict) or node.get("class_type") != "PrimitiveFloat":
            continue
        inputs = node.get("inputs")
        value = (inputs or {}).get("value") if isinstance(inputs, dict) else None
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        for consumer, consumer_inputs in consumers.get(str(node_id), []):
            expression = str(consumer_inputs.get("expression") or "")
            if (consumer.get("class_type") == "ComfyMathExpression"
                    and "24" in expression):
                return value
    return None


def _comfy_params(nodes):
    """从 API 工作流节点提取生成参数（尺寸、步数、种子、模型等）。"""
    if not isinstance(nodes, dict):
        return []
    width = height = None
    aspect = None
    megapixels = None
    found = {}
    for node in nodes.values():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        if width is None and isinstance(inputs.get("width"), (int, float)) \
                and not isinstance(inputs.get("width"), bool):
            width = inputs["width"]
        if height is None and isinstance(inputs.get("height"), (int, float)) \
                and not isinstance(inputs.get("height"), bool):
            height = inputs["height"]
        if aspect is None and isinstance(inputs.get("aspect_ratio"), str):
            aspect = inputs["aspect_ratio"]
            if isinstance(inputs.get("megapixels"), (int, float)):
                megapixels = inputs["megapixels"]
        for key, label in (("steps", "步数"), ("noise_seed", "种子"), ("seed", "种子"),
                           ("sampler_name", "采样"), ("scheduler", "调度"),
                           ("fps", "FPS"), ("length", "帧数"), ("frames", "帧数"),
                           ("duration", "时长"), ("ref_image_size", "参考图尺寸")):
            if label in found:
                continue
            value = inputs.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)) or (
                    isinstance(value, str) and 0 < len(value) <= 24):
                found[label] = _num_text(value)
        unet = inputs.get("unet_name")
        if isinstance(unet, str) and "模型" not in found:
            found["模型"] = os.path.splitext(os.path.basename(unet))[0]
        shift_video = inputs.get("shift_video")
        shift_audio = inputs.get("shift_audio")
        if "shift" not in found and isinstance(shift_video, (int, float)) \
                and isinstance(shift_audio, (int, float)):
            found["shift"] = "%s / %s" % (
                _num_text(shift_video), _num_text(shift_audio))
        if str(node.get("class_type") or "") == "BlockSparseAttention":
            selection = inputs.get("selection")
            keep = inputs.get("selection.keep_percent")
            if isinstance(selection, str):
                suffix = " %s%%" % _num_text(keep) if isinstance(keep, (int, float)) else ""
                found.setdefault("稀疏注意力", selection + suffix)

    params = []
    if width and height:
        params.append("%s×%s" % (_num_text(width), _num_text(height)))
    elif aspect:
        ratio = aspect.split(" ")[0]
        mp = " · %sMP" % _num_text(megapixels) if isinstance(megapixels, (int, float)) else ""
        params.append(ratio + mp)
    duration = _comfy_duration(nodes)
    if duration is not None and "时长" not in found:
        found["时长"] = "%ss" % _num_text(duration)
    for label in ("帧数", "FPS", "时长", "步数", "种子", "采样", "调度",
                  "模型", "shift", "稀疏注意力", "参考图尺寸"):
        if label in found:
            params.append("%s %s" % (label, found[label]))
    return params[:10]


def _comfy_timestamps(entry):
    stamps = []
    status = (entry or {}).get("status")
    if not isinstance(status, dict):
        return 0.0, 0.0
    for message in status.get("messages") or []:
        if not isinstance(message, (list, tuple)) or len(message) < 2:
            continue
        payload = message[1]
        if not isinstance(payload, dict):
            continue
        stamp = payload.get("timestamp")
        if isinstance(stamp, (int, float)) and stamp > 0:
            stamps.append(stamp / 1000.0 if stamp > 10 ** 12 else float(stamp))
    if not stamps:
        return 0.0, 0.0
    return min(stamps), max(stamps)


def _comfy_status(entry):
    status = (entry or {}).get("status")
    if not isinstance(status, dict):
        return "succeeded", ""
    label = str(status.get("status_str") or "").lower()
    error = ""
    for message in status.get("messages") or []:
        if not isinstance(message, (list, tuple)) or not message:
            continue
        if message[0] not in ("execution_error", "execution_interrupted"):
            continue
        payload = message[1] if len(message) > 1 and isinstance(message[1], dict) else {}
        error = str(payload.get("exception_message") or payload.get("exception_type") or "")
    if label == "error":
        return "failed", error or "ComfyUI 执行出错"
    if label == "interrupted":
        return "canceled", error
    if status.get("completed") or label == "success":
        return "succeeded", ""
    return "running", ""


def _comfy_history_item(prompt_id, entry):
    nodes = _comfy_nodes(entry)
    status, error = _comfy_status(entry)
    created, finished = _comfy_timestamps(entry)
    params = _comfy_params(nodes)
    if not created:
        created = finished
    return _item(
        "comfy", "ComfyUI", prompt_id, status, _comfy_prompt_text(nodes),
        created=created, finished=finished, refs=_comfy_refs(nodes),
        outputs=_comfy_outputs(entry), params=params, meta=[], error=error,
        prompt_id=prompt_id,
    )


def _comfy_queue_item(row, status, index):
    if not isinstance(row, (list, tuple)) or len(row) < 3:
        return None
    prompt_id = str(row[1] or "")
    nodes = row[2] if isinstance(row[2], dict) else {}
    params = _comfy_params(nodes)
    meta = []
    if status == "queued":
        meta.append("队列第 %d 位" % (index + 1))
    created = 0.0
    extra = row[3] if len(row) > 3 and isinstance(row[3], dict) else {}
    stamp = extra.get("create_time")
    if isinstance(stamp, (int, float)) and stamp > 0:
        created = stamp / 1000.0 if stamp > 10 ** 12 else float(stamp)
    return _item(
        "comfy", "ComfyUI", prompt_id, status, _comfy_prompt_text(nodes),
        created=created, finished=0, refs=_comfy_refs(nodes),
        outputs=[], params=params, meta=meta, prompt_id=prompt_id,
    )


def _comfy_items(url):
    if not url:
        return []
    now = time.time()
    if (_COMFY_CACHE["url"] == url
            and now - _COMFY_CACHE["ts"] < COMFY_CACHE_SECONDS):
        return [dict(item) for item in _COMFY_CACHE["items"]]
    client = comfy_client.ComfyClient(url, timeout=8)
    items = []
    try:
        history = client.history_list(COMFY_HISTORY_LIMIT, timeout=10)
        if not isinstance(history, dict):
            history = {}
        for prompt_id, entry in history.items():
            if not isinstance(entry, dict):
                continue
            try:
                item = _comfy_history_item(prompt_id, entry)
            except Exception:
                continue
            if item:
                items.append(item)
    except Exception:
        pass
    try:
        queue = client.queue(timeout=5) or {}
        for index, row in enumerate(queue.get("queue_running") or []):
            item = _comfy_queue_item(row, "running", index)
            if item:
                items.append(item)
        for index, row in enumerate(queue.get("queue_pending") or []):
            item = _comfy_queue_item(row, "queued", index)
            if item:
                items.append(item)
    except Exception:
        pass
    _COMFY_CACHE.update({"url": url, "ts": now, "items": items})
    return [dict(item) for item in items]


# ---------------- 算力共享 ----------------

def _p2p_items():
    payload = p2p_share.status() or {}
    node = payload.get("node") or {}
    jobs = list(node.get("jobs") or []) + list(payload.get("relay_jobs") or [])
    items, seen = [], set()
    for job in jobs:
        if not isinstance(job, dict) or not job.get("id") or job["id"] in seen:
            continue
        seen.add(job["id"])
        status = str(job.get("status") or "")
        if status == "done":
            status = "succeeded"
        elif status in ("sent", "preparing"):
            status = "running"
        meta = []
        params = []
        if job.get("ratio"):
            params.append("比例 %s" % job["ratio"])
        if job.get("duration"):
            params.append("时长 %ss" % job["duration"])
        if job.get("resolution"):
            params.append(str(job["resolution"]))
        if job.get("seed"):
            params.append("种子 %s" % job["seed"])
        if job.get("mode") == "relay" or job.get("target"):
            meta.append("中转 · %s" % (job.get("target") or "对方节点"))
        elif job.get("from"):
            meta.append("来自 %s" % job["from"])
        else:
            meta.append("本机执行")
        refs = []
        for asset in (job.get("assets") or job.get("asset_files") or []):
            name = str((asset or {}).get("name") or "")
            if not name:
                continue
            kind = _media_kind(name)
            refs.append({
                "name": name,
                "kind": kind,
                "full": _p2p_asset_url(job["id"], name),
                "thumb": (_p2p_asset_url(job["id"], name, 160)
                          if kind == "image" else ""),
            })
        outputs = []
        for file in (job.get("files") or []):
            if not isinstance(file, dict):
                continue
            if file.get("url"):
                name = str(file.get("name") or file.get("filename") or "结果")
                kind = _media_kind(name)
                outputs.append({"name": name, "kind": kind,
                                "url": str(file["url"]), "thumb": ""})
                continue
            filename = str(file.get("filename") or "")
            if not filename:
                continue
            kind = _media_kind(filename)
            outputs.append({
                "name": filename,
                "kind": kind,
                "url": _view_url(filename, file.get("subfolder") or "",
                                 file.get("type") or "output"),
                "thumb": (_view_url(filename, file.get("subfolder") or "",
                                    file.get("type") or "output", 640)
                          if kind == "image" else ""),
            })
        items.append(_item(
            "p2p", "算力共享", job["id"], status, job.get("prompt") or "",
            created=_epoch(job.get("created")), finished=_epoch(job.get("finished")),
            refs=refs, outputs=outputs, params=params, meta=meta,
            error=str(job.get("error") or ""),
            prompt_id=job.get("prompt_id") or "",
        ))
    return items


# ---------------- Tela ----------------

_TELA_LOG_CACHE = {"offset": 0, "map": {}}


def _tela_commands():
    """增量读取代理日志里的 Tela 启动命令（task_id -> 命令行）。"""
    path = os.path.join(paths.LOG_DIR, "runninghub_proxy.log")
    try:
        size = os.path.getsize(path)
    except OSError:
        return _TELA_LOG_CACHE["map"]
    cache = _TELA_LOG_CACHE
    if size < cache["offset"]:
        cache["offset"] = 0
        cache["map"] = {}
    try:
        with open(path, "rb") as f:
            f.seek(cache["offset"])
            raw = f.read()
    except OSError:
        return cache["map"]
    end = raw.rfind(b"\n")
    if end < 0:
        return cache["map"]
    chunk = raw[:end + 1]
    cache["offset"] += len(chunk)
    for line in chunk.decode("utf-8", "replace").splitlines():
        if " | 命令: " not in line:
            continue
        match = re.search(r"\[Tela\]\s+(tela[0-9a-fA-F]+)\s+\|\s+命令:\s+(.*)", line)
        if match:
            cache["map"][match.group(1)] = match.group(2).strip()
    return cache["map"]


def _tela_command_params(command):
    params = []
    if not command:
        return params
    size = re.search(r"--size\s+(\S+)", command)
    if size:
        params.append("尺寸 %s" % size.group(1).replace("x", "×"))
    frames = re.search(r"--frames\s+(\d+)", command)
    if frames:
        params.append("帧数 %s" % frames.group(1))
    steps = re.search(r"--steps\s+(\d+)", command)
    if steps:
        params.append("步数 %s" % steps.group(1))
    refs = re.findall(r"--ref\s+\S+", command)
    if refs:
        params.append("参考图 %d" % len(refs))
    audio = re.search(r"--audio\s+(\S+)", command)
    if audio:
        mode = {"generate": "生成", "none": "无"}.get(audio.group(1), audio.group(1))
        params.append("音频 %s" % mode)
    checkpoint = re.search(r"--checkpoint\s+(\S+)", command)
    if checkpoint:
        params.append("模型 %s" % os.path.splitext(
            os.path.basename(checkpoint.group(1)))[0])
    return params[:8]


def _tela_items(port_map=None, limit=24):
    root = paths.LONG_VIDEO_DIR
    if not os.path.isdir(root):
        return []
    candidates = []
    try:
        for name in os.listdir(root):
            if not re.fullmatch(r"tela[0-9a-fA-F]+", name):
                continue
            folder = os.path.join(root, name)
            if not os.path.isdir(folder):
                continue
            try:
                mtime = os.path.getmtime(folder)
            except OSError:
                mtime = 0
            candidates.append((mtime, name))
    except OSError:
        return []
    candidates.sort(reverse=True)
    commands = _tela_commands()
    items = []
    for mtime, task_id in candidates[:limit]:
        folder = os.path.join(root, task_id)
        state = _read_json(os.path.join(folder, "state.json"))
        if not state:
            continue
        prompt_path = os.path.join(folder, "prompt.txt")
        prompt = _read_text(prompt_path)
        try:
            created = os.path.getmtime(prompt_path)
        except OSError:
            created = mtime
        status = str(state.get("status") or "running")
        if status not in ("succeeded", "failed", "canceled"):
            status = "running"
        refs = []
        ref_dir = os.path.join(folder, "refs")
        try:
            names = sorted(name for name in os.listdir(ref_dir)
                           if _media_kind(name) == "image"
                           and os.path.isfile(os.path.join(ref_dir, name)))
        except OSError:
            names = []
        for name in names[:12]:
            refs.append({
                "name": name,
                "kind": "image",
                "full": _tela_asset_url(task_id, name),
                "thumb": _tela_asset_url(task_id, name, 160),
            })
        outputs = []
        result_url = str(state.get("result_url") or "")
        result_file = os.path.join(root, "results", task_id + ".mp4")
        if status == "succeeded" and (result_url or os.path.isfile(result_file)):
            if not result_url:
                port = (port_map or {}).get(str(state.get("workflow") or ""))
                if port:
                    result_url = "http://127.0.0.1:%s/files/longvideo/%s.mp4" % (port, task_id)
            if result_url:
                outputs.append({"name": task_id + ".mp4", "kind": "video",
                                "url": result_url, "thumb": ""})
        done = state.get("done")
        total = state.get("total")
        params = _tela_command_params(commands.get(task_id))
        if not params and state.get("workflow"):
            params.append("工作流 %s" % state["workflow"])
        meta = []
        if status == "running" and isinstance(done, (int, float)) \
                and isinstance(total, (int, float)) and total:
            meta.append("进度 %d/%d" % (int(done), int(total)))
        if state.get("stage"):
            meta.append(str(state["stage"]))
        finished = 0.0
        if status != "running":
            try:
                finished = os.path.getmtime(os.path.join(folder, "state.json"))
            except OSError:
                finished = 0.0
        items.append(_item(
            "tela", "Tela", task_id, status, prompt,
            created=created, finished=finished, refs=refs, outputs=outputs,
            params=params, meta=meta, error=str(state.get("error") or ""),
        ))
    return items


# ---------------- 长视频队列 ----------------

def _longvideo_items():
    try:
        data = longvideo_queue.list_tasks() or {}
    except Exception:
        return []
    items = []
    for task in data.get("tasks") or []:
        if not isinstance(task, dict) or not task.get("id"):
            continue
        status = str(task.get("status") or "")
        if status not in _STATUS_LABEL:
            status = "running"
        meta = []
        params = []
        if task.get("port"):
            meta.append("端口 %s" % task["port"])
        if task.get("port_label"):
            meta.append(str(task["port_label"]))
        if task.get("duration"):
            params.append("时长 %ss" % task["duration"])
        if task.get("ratio"):
            params.append("比例 %s" % task["ratio"])
        if task.get("stage"):
            meta.append(str(task["stage"]))
        outputs = []
        url = str(task.get("video_url") or "")
        if url and status == "succeeded":
            outputs.append({"name": task["id"] + ".mp4", "kind": "video",
                            "url": url, "thumb": ""})
        items.append(_item(
            "longvideo", "长视频", task["id"], status, task.get("prompt") or "",
            created=_epoch(task.get("created_at")),
            finished=_epoch(task.get("finished_at")),
            outputs=outputs, params=params, meta=meta,
            error=str(task.get("error") or ""),
        ))
    return items


# ---------------- 聚合 ----------------

def collect(comfy_url, port_map=None, limit=100):
    sources = {}
    errors = {}
    for key, loader in (
        ("comfy", lambda: _comfy_items(comfy_url)),
        ("p2p", _p2p_items),
        ("tela", lambda: _tela_items(port_map)),
        ("longvideo", _longvideo_items),
    ):
        try:
            sources[key] = loader()
        except Exception as exc:
            sources[key] = []
            errors[key] = str(exc)

    # P2P 任务本身就跑在 ComfyUI 上，按 prompt_id 去掉重复卡片
    p2p_prompt_ids = {item.get("prompt_id") for item in sources.get("p2p", [])
                      if item.get("prompt_id")}
    comfy_items = [item for item in sources.get("comfy", [])
                   if not item.get("prompt_id") or item["prompt_id"] not in p2p_prompt_ids]

    items = []
    for subset in (comfy_items, sources.get("p2p", []),
                   sources.get("tela", []), sources.get("longvideo", [])):
        items.extend(subset)

    try:
        limit = max(1, min(int(limit or 100), 300))
    except (TypeError, ValueError):
        limit = 100

    items.sort(key=lambda item: (
        0 if item.get("status") in ("queued", "running") else 1,
        -(item.get("created") or 0),
    ))
    counts = {"queued": 0, "running": 0, "succeeded": 0, "failed": 0, "canceled": 0}
    for item in items:
        if item.get("status") in counts:
            counts[item["status"]] += 1
    return {
        "ok": True,
        "items": items[:limit],
        "total": len(items),
        "counts": counts,
        "errors": errors,
        "updated": time.time(),
    }
