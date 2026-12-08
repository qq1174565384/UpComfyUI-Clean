"""ComfyUI HTTP 客户端：只依赖标准库，支持探测、队列、提交与上传。"""

import json
import mimetypes
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid


class ComfyError(Exception):
    pass


class ComfyClient:
    def __init__(self, base_url, timeout=10):
        self.base_url = (base_url or "").rstrip("/")
        self.timeout = timeout

    def _url(self, path):
        return self.base_url + path

    def _request(self, path, data=None, headers=None, timeout=None, method=None):
        if not self.base_url:
            raise ComfyError("未配置 ComfyUI 地址")
        request = urllib.request.Request(
            self._url(path), data=data, headers=headers or {}, method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as resp:
                raw = resp.read()
                content_type = resp.headers.get("Content-Type", "")
                if "application/json" in content_type:
                    return json.loads(raw.decode("utf-8"))
                return raw
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:800]
            raise ComfyError("ComfyUI HTTP %s：%s" % (exc.code, detail))
        except urllib.error.URLError as exc:
            raise ComfyError("无法连接 ComfyUI（%s）：%s" % (self.base_url, exc.reason))
        except (TimeoutError, OSError) as exc:
            raise ComfyError("ComfyUI 请求失败：%s" % exc)

    def _get_json(self, path, timeout=None):
        return self._request(path, timeout=timeout)

    def system_stats(self, timeout=None):
        return self._get_json("/system_stats", timeout=timeout)

    def free_memory(self, timeout=None):
        """释放 ComfyUI 显存：卸载模型并清理缓存。"""
        body = json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8")
        return self._request("/free", data=body,
                             headers={"Content-Type": "application/json"},
                             timeout=timeout or 15, method="POST")

    def object_info(self, class_type=None, timeout=None):
        path = "/object_info"
        if class_type:
            path += "/" + urllib.parse.quote(class_type)
        return self._get_json(path, timeout=timeout)

    def queue(self, timeout=None):
        return self._get_json("/queue", timeout=timeout)

    def history(self, prompt_id, timeout=None):
        return self._get_json("/history/" + urllib.parse.quote(str(prompt_id)),
                              timeout=timeout)

    def history_list(self, max_items=40, timeout=None):
        """最近完成的任务列表（新的在前），max_items 由 ComfyUI 侧截断。"""
        return self._get_json("/history?max_items=%d" % max(1, int(max_items)),
                              timeout=timeout)

    def submit(self, prompt, client_id=None, extra_data=None, timeout=None):
        payload = {
            "prompt": prompt,
            "client_id": client_id or ("updream_" + uuid.uuid4().hex[:12]),
        }
        if extra_data:
            payload["extra_data"] = extra_data
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        result = self._request("/prompt", data=body, headers={
            "Content-Type": "application/json",
        }, timeout=timeout or 30)
        if isinstance(result, dict) and result.get("error"):
            raise ComfyError("ComfyUI 拒绝工作流：%s" % json.dumps(
                result.get("error"), ensure_ascii=False))
        return result

    def upload_image(self, data, filename, subfolder="", overwrite=True, timeout=None):
        boundary = "----UpdreamBoundary" + uuid.uuid4().hex
        parts = []
        for name, value in (("subfolder", subfolder),
                            ("overwrite", "true" if overwrite else "false")):
            parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                          % (boundary, name, value)).encode("utf-8"))
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"image\"; "
                      "filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
                      % (boundary, filename, mime)).encode("utf-8"))
        parts.append(data)
        parts.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
        body = b"".join(parts)
        return self._request(
            "/upload/image", data=body,
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
            timeout=timeout or 60,
        )

    def view(self, filename, subfolder="", folder_type="output", timeout=None):
        query = urllib.parse.urlencode({
            "filename": filename, "subfolder": subfolder, "type": folder_type,
        })
        return self._request("/view?" + query, timeout=timeout or 60)

    def wait_history(self, prompt_id, timeout=300, interval=1.0, on_tick=None):
        deadline = time.time() + timeout
        while time.time() < deadline:
            history = self.history(prompt_id)
            entry = (history or {}).get(prompt_id)
            if entry:
                status = entry.get("status") or {}
                if status.get("completed") or status.get("status_str") in ("success", "error"):
                    return entry
            if on_tick:
                on_tick()
            time.sleep(interval)
        raise ComfyError("等待 ComfyUI 任务超时（%ss）" % timeout)


def probe(base_url, timeout=3):
    """控制台用的轻量探测：版本、显卡、队列长度。"""
    client = ComfyClient(base_url, timeout=timeout)
    result = {
        "url": base_url,
        "ok": False,
        "version": "",
        "devices": [],
        "queue_running": None,
        "queue_pending": None,
        "error": "",
        "latency_ms": None,
    }
    started = time.time()
    try:
        stats = client.system_stats()
        result["latency_ms"] = int((time.time() - started) * 1000)
        system = (stats or {}).get("system") or {}
        result["version"] = system.get("comfyui_version") or ""
        for device in (stats or {}).get("devices") or []:
            result["devices"].append({
                "name": device.get("name", ""),
                "type": device.get("type", ""),
                "vram_total": device.get("vram_total"),
                "vram_free": device.get("vram_free"),
            })
        result["ok"] = True
        try:
            queue = client.queue(timeout=timeout)
            result["queue_running"] = len((queue or {}).get("queue_running") or [])
            result["queue_pending"] = len((queue or {}).get("queue_pending") or [])
        except ComfyError:
            pass
    except ComfyError as exc:
        result["error"] = str(exc)
    return result
