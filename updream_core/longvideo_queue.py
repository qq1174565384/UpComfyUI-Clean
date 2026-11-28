"""长视频任务队列：提交到指定业务端口，后台轮询状态，持久化到 data/longvideo_tasks.json。"""

import json
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime

from . import paths

TASKS_FILE = os.path.join(paths.DATA_DIR, "longvideo_tasks.json")
POLL_INTERVAL = 2.0
TASK_TIMEOUT = 2 * 60 * 60
MAX_TASKS = 100

_LOCK = threading.RLock()
_TASKS = None
_WORKER = None
_WAKE = threading.Event()


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _load():
    global _TASKS
    if _TASKS is not None:
        return
    tasks = []
    try:
        with open(TASKS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            tasks = [item for item in data if isinstance(item, dict)]
    except Exception:
        tasks = []
    _TASKS = tasks[:MAX_TASKS]


def _save():
    os.makedirs(os.path.dirname(TASKS_FILE), exist_ok=True)
    tmp = TASKS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(_TASKS, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, TASKS_FILE)


def _update(task_id, **fields):
    with _LOCK:
        _load()
        for task in _TASKS:
            if task.get("id") == task_id:
                task.update(fields)
                task["updated_at"] = _now()
                _save()
                return dict(task)
    return None


def _get(task_id):
    with _LOCK:
        _load()
        for task in _TASKS:
            if task.get("id") == task_id:
                return dict(task)
    return None


def _http_json(url, payload=None, timeout=30):
    body = None
    headers = {}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        try:
            parsed = json.loads(detail)
            detail = parsed.get("error") or parsed.get("message") or detail
        except Exception:
            pass
        raise RuntimeError("端口返回 HTTP %s：%s" % (exc.code, detail))
    except urllib.error.URLError as exc:
        raise RuntimeError("无法连接端口：%s" % exc.reason)
    except Exception as exc:
        raise RuntimeError("请求端口失败：%s" % exc)


def _task_url(port, task_id=""):
    base = "http://127.0.0.1:%s/contents/generations/tasks" % port
    return base if not task_id else base + "/" + str(task_id)


def _next_task():
    with _LOCK:
        _load()
        for task in _TASKS:
            status = task.get("status")
            if status == "queued" or (status == "running" and task.get("remote_id")):
                return dict(task)
    return None


def _run_task(task):
    task_id = task["id"]
    port = task["port"]
    remote_id = task.get("remote_id") or ""
    if not remote_id:
        _update(task_id, status="running", stage="提交中", started_at=_now())
        payload = {
            "content": [{"type": "text", "text": task.get("prompt") or ""}],
            "ratio": task.get("ratio") or "16:9",
            "duration": int(task.get("duration") or 5),
        }
        result = _http_json(_task_url(port), payload, timeout=60)
        remote_id = str((result or {}).get("id") or "").strip()
        if not remote_id:
            raise RuntimeError("端口未返回任务 ID：%s" % json.dumps(
                result, ensure_ascii=False)[:300])
        _update(task_id, remote_id=remote_id,
                stage=(result or {}).get("status") or "运行中")

    started = time.time()
    while time.time() - started < TASK_TIMEOUT:
        current = _get(task_id) or {}
        if current.get("status") == "canceled":
            return
        data = _http_json(_task_url(port, remote_id), timeout=30) or {}
        status = str(data.get("status") or "").lower()
        content = data.get("content") or {}
        progress = data.get("progress") if isinstance(data.get("progress"), dict) else {}
        stage = data.get("stage") or status or "运行中"
        if status in ("succeeded", "success", "completed", "done"):
            video_url = content.get("video_url") or data.get("video_url") or ""
            if video_url.startswith("/"):
                video_url = "http://127.0.0.1:%s%s" % (port, video_url)
            _update(task_id, status="succeeded", stage="完成", video_url=video_url,
                    progress=progress, finished_at=_now())
            return
        if status in ("failed", "error", "canceled"):
            error = data.get("error") or content.get("error") or "端口任务失败"
            if isinstance(error, dict):
                error = error.get("message") or json.dumps(error, ensure_ascii=False)
            _update(task_id, status="failed", stage="失败", error=str(error)[:500],
                    progress=progress, finished_at=_now())
            return
        _update(task_id, status="running", stage=stage, progress=progress)
        time.sleep(POLL_INTERVAL)
    _update(task_id, status="failed", stage="超时",
            error="等待端口任务超时（%d 分钟）" % (TASK_TIMEOUT // 60),
            finished_at=_now())


def _worker_loop():
    while True:
        task = _next_task()
        if not task:
            _WAKE.wait(1.0)
            _WAKE.clear()
            continue
        try:
            _run_task(task)
        except Exception as exc:
            _update(task["id"], status="failed", stage="失败",
                    error=str(exc)[:500], finished_at=_now())


def _ensure_worker():
    global _WORKER
    if _WORKER and _WORKER.is_alive():
        return
    _WORKER = threading.Thread(target=_worker_loop, name="longvideo-queue", daemon=True)
    _WORKER.start()


def submit(port, port_label, prompt, duration=5, ratio="16:9"):
    prompt = str(prompt or "").strip()
    if not prompt:
        raise ValueError("画面描述不能为空")
    task = {
        "id": "lv-" + uuid.uuid4().hex[:10],
        "port": str(port),
        "port_label": str(port_label or ""),
        "prompt": prompt,
        "duration": int(duration or 5),
        "ratio": ratio or "16:9",
        "status": "queued",
        "stage": "等待中",
        "progress": {},
        "remote_id": "",
        "video_url": "",
        "error": "",
        "created_at": _now(),
        "updated_at": _now(),
        "started_at": "",
        "finished_at": "",
    }
    with _LOCK:
        _load()
        _TASKS.insert(0, task)
        del _TASKS[MAX_TASKS:]
        _save()
    _ensure_worker()
    _WAKE.set()
    return dict(task)


def list_tasks():
    with _LOCK:
        _load()
        tasks = [dict(item) for item in _TASKS]
    counts = {"queued": 0, "running": 0, "succeeded": 0, "failed": 0, "canceled": 0}
    for item in tasks:
        status = item.get("status")
        if status in counts:
            counts[status] += 1
    return {"ok": True, "tasks": tasks, "counts": counts}


def cancel(task_id):
    task = _get(task_id)
    if not task:
        raise ValueError("任务不存在")
    if task.get("status") in ("succeeded", "failed", "canceled"):
        return dict(task)
    return _update(task_id, status="canceled", stage="已取消", finished_at=_now(),
                   error=("已停止跟踪，端口上的任务可能仍在运行"
                          if task.get("remote_id") else ""))


def clear_finished():
    with _LOCK:
        _load()
        keep = [t for t in _TASKS if t.get("status") in ("queued", "running")]
        removed = len(_TASKS) - len(keep)
        _TASKS[:] = keep
        _save()
    return removed
