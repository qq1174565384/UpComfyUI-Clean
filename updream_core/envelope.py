"""标准输出信封：把各后端结果投影到 outputs.envelope。

只增不改：调用方原有的 id / status / content / error / created / data 等键保持不变，
信封作为额外键 envelope 附加，供标准层统一解析。
"""

SCHEMA = "updream.output.envelope"
VERSION = 1

_STATUS_MAP = {
    "success": "succeeded",
    "succeeded": "succeeded",
    "failed": "failed",
    "error": "failed",
    "running": "running",
    "queued": "running",
    "pending": "running",
}


def normalize_status(value):
    text = str(value or "").strip().lower()
    return _STATUS_MAP.get(text, text or "running")


def media_of(payload):
    """按旧响应结构推断媒体类型：content.video_url / content.image_url / data[]。"""
    payload = payload or {}
    content = payload.get("content")
    if isinstance(content, dict):
        if content.get("video_url"):
            return "video"
        if content.get("image_url"):
            return "image"
    if isinstance(payload.get("data"), list) and payload.get("data"):
        return "image"
    return ""


def _media_items(media, content=None, data=None):
    items = []
    content = content if isinstance(content, dict) else {}
    if media == "video" and content.get("video_url"):
        items.append({"url": str(content["video_url"])})
    elif media == "image" and content.get("image_url"):
        items.append({"url": str(content["image_url"])})
    if media == "image" and isinstance(data, list):
        for entry in data:
            if not isinstance(entry, dict):
                continue
            url = entry.get("url")
            if url:
                items.append({"url": str(url)})
    return items


def _normalize_error(error):
    if not error:
        return None
    if isinstance(error, dict):
        message = error.get("message") or error.get("error") or ""
        out = dict(error)
        out["message"] = str(message)
        return out
    return {"message": str(error)}


def build(media, status, task_id="", content=None, error=None, progress=None,
          data=None, raw=None):
    envelope = {
        "schema": SCHEMA,
        "version": VERSION,
        "status": normalize_status(status),
        "media": media or "",
        "items": _media_items(media, content, data),
        "task_id": str(task_id or ""),
    }
    normalized_error = _normalize_error(error)
    if normalized_error:
        envelope["error"] = normalized_error
    if isinstance(progress, dict) and progress:
        envelope["progress"] = dict(progress)
    if raw is not None:
        envelope["raw"] = raw
    return envelope


def attach(payload, media=None, status=None, raw=None):
    """返回带 envelope 的新字典；旧键不变，已有信封不覆盖。

    status 优先级：显式参数 > payload.status > 有 error 视为 failed > running。
    """
    if not isinstance(payload, dict):
        return payload
    if isinstance(payload.get("envelope"), dict):
        return payload
    content = payload.get("content") if isinstance(payload.get("content"), dict) else {}
    data = payload.get("data") if isinstance(payload.get("data"), list) else None
    resolved_media = media or media_of(payload)
    if status is None:
        status = payload.get("status")
        if not status:
            status = "failed" if payload.get("error") else "running"
    task_id = payload.get("id") or payload.get("taskId") or payload.get("task_id") or ""
    out = dict(payload)
    out["envelope"] = build(
        resolved_media, status, task_id=task_id, content=content,
        error=payload.get("error"), progress=payload.get("progress"),
        data=data, raw=raw)
    return out
