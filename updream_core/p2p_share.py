"""公益性 P2P 算力 / 工程共享：无中心、无加密、无计费。

设计要点：
- 完全去中心：节点通过 UDP 广播互相发现，任务直接 HTTP 提交到对端，不经过任何中心服务。
- 仅共享一个工作流：MinimaxH3 UltraFast v8 5 步（comfyui_local_h3_ultrafast4v80）。
- 只做局域网公益交换：不记录账号、不结算费用、不加密内容。
"""

import base64
import ipaddress
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import paths, pipeline_runtime
from .comfy_client import ComfyClient
from .config_store import ConfigStore

WORKFLOW_ID = "comfyui_local_h3_ultrafast4v80"
WORKFLOW_NAME = "MinimaxH3 UltraFast v8 5步（内置）"
MAGIC = "upcomfy-p2p/1"
CONFIG_FILE = os.path.join(paths.DATA_DIR, "p2p_share.json")
HISTORY_DIR = os.path.join(paths.DATA_DIR, "p2p_history")
MAX_RECENT_JOBS = 30
# 共享算力入口：参考图张数、单张与总量上限（CDN 原图常见 10–20MB，不能按 10MB 截断）
MAX_ENTRY_ASSETS = 9
MAX_ENTRY_ASSET_BYTES = 40 * 1024 * 1024
MAX_ENTRY_TOTAL_BYTES = 240 * 1024 * 1024
# 直连 P2P 与公网 IP 探测必须绕过系统代理，否则会拿到代理出口 IP / 连不到对端
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

DEFAULTS = {
    "enabled": False,
    "node_id": "",
    "display_name": "",
    "listen_port": 8097,
    "discovery_port": 8098,
    "announce_interval": 5,
    "peer_timeout": 20,
    "max_queue": 2,
    "share_compute": True,
    "share_project": True,
    "default_seconds": 5,
    "default_ratio": "16:9",
    "default_resolution": "720P",
    "registry_url": "",
    "registry_key": "",
    "public_port": 0,
    "mqtt_enabled": False,
    "mqtt_broker": "broker.emqx.io",
    "mqtt_port": 1883,
    "mqtt_room": "updream-p2p-v1",
    "transfer_mode": "auto",
    "relay_url": "https://qu.ax",
    "tunnel_enabled": False,
    "tunnel_binary": "",
    "entry_port": 8099,
}

_lock = threading.RLock()
_node = None


# ---------------- 配置 ----------------

def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            cfg.update({k: raw[k] for k in raw if k in DEFAULTS})
    except (OSError, json.JSONDecodeError):
        pass
    if not cfg.get("node_id"):
        cfg["node_id"] = uuid.uuid4().hex[:12]
    if not cfg.get("display_name"):
        cfg["display_name"] = "UpComfyUI-" + cfg["node_id"][:4]
    return cfg


def save_config(patch):
    with _lock:
        cfg = load_config()
        for key in DEFAULTS:
            if key in patch and key != "node_id":
                cfg[key] = patch[key]
        cfg["listen_port"] = int(cfg.get("listen_port") or DEFAULTS["listen_port"])
        cfg["discovery_port"] = int(cfg.get("discovery_port") or DEFAULTS["discovery_port"])
        cfg["announce_interval"] = max(2, min(60, int(cfg.get("announce_interval") or 5)))
        cfg["peer_timeout"] = max(8, min(300, int(cfg.get("peer_timeout") or 20)))
        cfg["max_queue"] = max(1, min(8, int(cfg.get("max_queue") or 2)))
        cfg["public_port"] = max(0, min(65535, int(cfg.get("public_port") or 0)))
        cfg["registry_url"] = str(cfg.get("registry_url") or "").strip().rstrip("/")
        cfg["registry_key"] = str(cfg.get("registry_key") or "").strip()[:200]
        cfg["mqtt_enabled"] = bool(cfg.get("mqtt_enabled"))
        cfg["mqtt_broker"] = str(cfg.get("mqtt_broker") or "broker.emqx.io").strip()[:200]
        cfg["mqtt_port"] = max(1, min(65535, int(cfg.get("mqtt_port") or 1883)))
        room = re.sub(r"[^A-Za-z0-9._-]+", "-", str(cfg.get("mqtt_room") or "")).strip("-")
        cfg["mqtt_room"] = (room or "updream-p2p-v1")[:64]
        mode = str(cfg.get("transfer_mode") or "auto").strip().lower()
        cfg["transfer_mode"] = mode if mode in ("auto", "direct", "relay") else "auto"
        cfg["relay_url"] = str(cfg.get("relay_url") or "https://qu.ax").strip()[:300]
        cfg["tunnel_enabled"] = bool(cfg.get("tunnel_enabled"))
        cfg["tunnel_binary"] = str(cfg.get("tunnel_binary") or "").strip()[:500]
        try:
            entry_port = int(cfg.get("entry_port") or 8099)
        except (TypeError, ValueError):
            entry_port = 8099
        cfg["entry_port"] = entry_port if 1024 <= entry_port <= 65535 else 8099
        cfg["display_name"] = str(cfg.get("display_name") or "").strip()[:40] or (
            "UpComfyUI-" + cfg["node_id"][:4])
        paths.ensure_data_dirs()
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_FILE)
        return cfg


# ---------------- 工作流信息 ----------------

def shared_workflow_id(cfg=None):
    """共享工作流固定为内置 UltraFast v8，不支持切换。"""
    return WORKFLOW_ID


def workflow_info(store=None, workflow_id=None):
    """返回共享工作流的元信息；文件缺失时仍返回 id / name。"""
    wf_id = workflow_id or shared_workflow_id()
    fallback_name = WORKFLOW_NAME if wf_id == WORKFLOW_ID else wf_id
    store = store or ConfigStore()
    try:
        data = store.read()
    except Exception:
        return {"id": wf_id, "name": fallback_name, "available": False,
                "file": "", "sha256": "", "size": 0}
    wf = next((w for w in data.get("workflows") or []
               if str(w.get("id")) == wf_id), None)
    if not wf:
        return {"id": wf_id, "name": fallback_name, "available": False,
                "file": "", "sha256": "", "size": 0}
    rel = str(wf.get("workflow_file") or "")
    absolute = paths.resolve(rel) if rel else ""
    result = {"id": wf_id, "name": wf.get("name") or fallback_name,
              "available": bool(absolute and os.path.isfile(absolute)),
              "file": rel, "sha256": "", "size": 0}
    if result["available"]:
        import hashlib
        digest = hashlib.sha256()
        with open(absolute, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 256), b""):
                digest.update(chunk)
        result["sha256"] = digest.hexdigest()
        result["size"] = os.path.getsize(absolute)
    return result


def _job_dir(job_id):
    safe = re.sub(r"[^A-Za-z0-9._-]+", "", str(job_id or ""))[:64] or "job"
    return os.path.join(HISTORY_DIR, safe)


def _save_job_assets(job, assets):
    """任务素材落盘，历史里可以回看；返回元信息列表。"""
    entries = []
    if not assets:
        return entries
    folder = _job_dir(job["id"])
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return entries
    for asset in assets:
        data = (asset or {}).get("data") or b""
        if not data:
            continue
        name = _safe_filename((asset or {}).get("name") or "asset.png")
        base, ext = os.path.splitext(name)
        candidate, index = name, 1
        while os.path.exists(os.path.join(folder, candidate)):
            candidate = "%s-%d%s" % (base, index, ext)
            index += 1
        try:
            with open(os.path.join(folder, candidate), "wb") as f:
                f.write(data)
        except OSError:
            continue
        entries.append({"name": candidate, "size": len(data)})
    return entries


def asset_path(job_id, name):
    """安全解析历史素材文件路径。"""
    folder = os.path.abspath(_job_dir(job_id))
    candidate = os.path.abspath(os.path.join(folder, os.path.basename(str(name or ""))))
    if os.path.dirname(candidate) != folder or not os.path.isfile(candidate):
        return ""
    return candidate


def load_history(limit=MAX_RECENT_JOBS):
    """读取落盘的任务历史，返回（本机执行, 中转提交）。"""
    jobs, relay = [], []
    try:
        names = [name for name in os.listdir(HISTORY_DIR)
                 if os.path.isdir(os.path.join(HISTORY_DIR, name))]
    except OSError:
        return jobs, relay
    records = []
    for name in names:
        try:
            with open(os.path.join(HISTORY_DIR, name, "job.json"), encoding="utf-8") as f:
                record = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(record, dict) and record.get("id"):
            records.append(record)
    records.sort(key=lambda item: float(item.get("created") or 0))
    for record in records[-limit:]:
        (relay if record.get("mode") == "relay" else jobs).append(record)
    return jobs, relay


def _persist_job(job):
    """把任务记录写入历史目录（不含素材二进制）。"""
    if not job or not job.get("id"):
        return
    folder = _job_dir(job["id"])
    try:
        os.makedirs(folder, exist_ok=True)
        record = {key: job.get(key) for key in (
            "id", "status", "prompt", "ratio", "duration", "resolution", "seed",
            "created", "started", "finished", "error", "files", "prompt_id",
            "from", "requester", "remote_job_id", "relay", "target", "mode",
            "asset_files", "asset_errors", "postprocess_error", "workflow")}
        tmp = os.path.join(folder, "job.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(folder, "job.json"))
    except OSError:
        pass



def _shared_files():
    """工程共享只允许下载工作流文件本身。"""
    info = workflow_info()
    return {info["file"]: info} if info.get("available") else {}


# ---------------- 匿名文件中转（qu.ax / filebin，无需注册） ----------------

MAX_ASSET_BYTES = 20 * 1024 * 1024


def _safe_filename(name):
    base = os.path.basename(str(name or "file"))
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip(".-") or "file"
    return base[:80]


def _multipart_file(filename, data):
    boundary = "----updream" + uuid.uuid4().hex
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    body = b"".join([
        ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
         "Content-Type: %s\r\n\r\n" % (boundary, filename, mime)).encode("utf-8"),
        data,
        ("\r\n--%s--\r\n" % boundary).encode("utf-8"),
    ])
    return boundary, body


def relay_upload(data, filename, relay_url, timeout=300):
    """把文件上传到匿名文件站，返回可直接下载的 URL。"""
    base = str(relay_url or "https://qu.ax").rstrip("/")
    host = urllib.parse.urlparse(base).netloc.lower()
    name = uuid.uuid4().hex[:10] + "-" + _safe_filename(filename)
    if "qu.ax" in host:
        boundary, body = _multipart_file(name, data)
        request = urllib.request.Request(
            base + "/upload", data=body, method="POST",
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary,
                     "User-Agent": "updream-p2p/1.0"})
        with _DIRECT_OPENER.open(request, timeout=timeout) as resp:
            payload = json.loads(resp.read(65536).decode("utf-8", "replace"))
        files = payload.get("files") or []
        if payload.get("success") is False or not files:
            raise RuntimeError("文件中转失败：%s" % (payload.get("message") or "未返回文件地址"))
        page_url = str(files[0].get("url") or "")
        if page_url.startswith("/"):
            page_url = base + page_url
        page_request = urllib.request.Request(page_url, headers={"User-Agent": "updream-p2p/1.0"})
        with _DIRECT_OPENER.open(page_request, timeout=timeout) as resp:
            page = resp.read(512 * 1024).decode("utf-8", "replace")
        match = re.search(r'href="(/x/[^"]+)"', page)
        if not match:
            raise RuntimeError("文件中转未返回下载地址")
        return base + match.group(1)
    bin_id = "updream-" + uuid.uuid4().hex[:12]
    url = "%s/%s/%s" % (base, bin_id, urllib.parse.quote(name))
    request = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/octet-stream", "filename": name,
                 "User-Agent": "updream-p2p/1.0"})
    with _DIRECT_OPENER.open(request, timeout=timeout) as resp:
        text = resp.read(65536).decode("utf-8", "replace")
    if text.lstrip().startswith("{"):
        try:
            result = json.loads(text)
        except ValueError as exc:
            raise RuntimeError("文件中转返回异常：%s" % exc)
        if result.get("success") is False or "error" in result:
            raise RuntimeError("文件中转失败：%s" % (result.get("error") or text[:200]))
    return "%s/%s/%s" % (base, bin_id, urllib.parse.quote(name))


def relay_download(url, max_bytes=MAX_ASSET_BYTES, timeout=300):
    """从匿名文件站下载文件，限制大小，防止异常任务撑爆内存。"""
    request = urllib.request.Request(str(url), headers={"User-Agent": "updream-p2p/1.0"})
    with _DIRECT_OPENER.open(request, timeout=timeout) as resp:
        chunks = []
        total = 0
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise RuntimeError("素材超过大小上限（%dMB）" % (max_bytes // (1024 * 1024)))
            chunks.append(chunk)
    return b"".join(chunks)


# ---------------- 节点 ----------------

class P2PNode:
    def __init__(self, config):
        self.config = config
        self.node_id = config["node_id"]
        self.peers = {}
        self.jobs = OrderedDict()
        self._queue = []
        self._queue_lock = threading.Lock()
        self._stop = threading.Event()
        self._http = None
        self._threads = []
        self.registry = {
            "url": self._registry_url(),
            "last_ok": 0,
            "last_at": 0,
            "last_error": "",
            "self_ip": "",
        }
        self.mqtt = {
            "enabled": bool(config.get("mqtt_enabled")),
            "broker": str(config.get("mqtt_broker") or "broker.emqx.io"),
            "port": int(config.get("mqtt_port") or 1883),
            "room": str(config.get("mqtt_room") or "updream-p2p-v1"),
            "connected": False,
            "last_ok": 0,
            "last_error": "",
            "public_ip": "",
        }
        self._mqtt_client = None
        self._public_ip_cache = (0.0, "")
        self.relay = {
            "mode": str(config.get("transfer_mode") or "auto"),
            "url": str(config.get("relay_url") or "https://qu.ax"),
            "enabled": str(config.get("transfer_mode") or "auto") in ("auto", "relay"),
            "last_ok": 0,
            "last_error": "",
        }
        self.relay_jobs = OrderedDict()
        self.tunnel = {
            "enabled": bool(config.get("tunnel_enabled")),
            "url": "",
            "last_error": "",
            "pid": 0,
        }
        self._tunnel_proc = None
        self.entry_server = None
        self.entry = {"port": int(config.get("entry_port") or 8099), "error": ""}
        self._load_history()

    def _load_history(self):
        """启动时恢复最近的任务历史（素材文件单独存放）。"""
        jobs, relay = load_history()
        for record in jobs:
            self.jobs[record["id"]] = record
        for record in relay:
            self.relay_jobs[record["id"]] = record

    # -- 生命周期 --------------------------------------------------

    def start(self):
        mode = str(self.config.get("transfer_mode") or "auto")
        self._threads = [
            threading.Thread(target=self._worker_loop, name="p2p-worker", daemon=True),
        ]
        if mode != "relay":
            P2PHandler.node = self
            try:
                server = ThreadingHTTPServer(("0.0.0.0", int(self.config["listen_port"])),
                                             P2PHandler)
                server.daemon_threads = True
            except OSError as exc:
                raise RuntimeError("P2P 端口 %s 无法监听：%s" % (self.config["listen_port"], exc))
            self._http = server
            self._threads.append(
                threading.Thread(target=server.serve_forever, name="p2p-http", daemon=True))
            self._threads.append(
                threading.Thread(target=self._discovery_loop, name="p2p-discovery", daemon=True))
        if self.registry["url"]:
            self._threads.append(
                threading.Thread(target=self._registry_loop, name="p2p-registry", daemon=True))
        if self.mqtt["enabled"]:
            self._threads.append(
                threading.Thread(target=self._mqtt_loop, name="p2p-mqtt", daemon=True))
        if self.tunnel["enabled"]:
            if mode == "relay":
                self.tunnel["last_error"] = "中转模式不使用公网隧道"
            else:
                self._threads.append(
                    threading.Thread(target=self._tunnel_loop, name="p2p-tunnel", daemon=True))
        for thread in self._threads:
            thread.start()
        start_entry_server(self)

    def stop(self):
        self._stop.set()
        if self._http:
            try:
                self._http.shutdown()
                self._http.server_close()
            except Exception:
                pass
            self._http = None
        proc = self._tunnel_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        self._tunnel_proc = None
        if self.entry_server:
            try:
                self.entry_server.shutdown()
                self.entry_server.server_close()
            except Exception:
                pass
            self.entry_server = None
        self.peers.clear()

    # -- 公网隧道（Cloudflare 免费临时隧道，无需注册） -------------

    def _find_cloudflared(self):
        candidates = []
        configured = str(self.config.get("tunnel_binary") or "").strip()
        if configured:
            candidates.append(configured)
        candidates.append(os.path.join(paths.BASE_DIR, "tools", "cloudflared.exe"))
        candidates.append(os.path.join(paths.BASE_DIR, "runtime", "tools", "cloudflared.exe"))
        found = shutil.which("cloudflared")
        if found:
            candidates.append(found)
        return next((path for path in candidates if path and os.path.isfile(path)), "")

    def _tunnel_loop(self):
        binary = self._find_cloudflared()
        if not binary:
            self.tunnel["last_error"] = "未找到 cloudflared，请把 cloudflared.exe 放到 tools 目录"
            return
        url_re = re.compile(r"https://[A-Za-z0-9-]+\.trycloudflare\.com")
        while not self._stop.is_set():
            proc = None
            try:
                creation = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
                proc = subprocess.Popen(
                    [binary, "tunnel", "--url",
                     "http://127.0.0.1:%d" % int(self.config["listen_port"]),
                     "--no-autoupdate"],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    creationflags=creation)
                self._tunnel_proc = proc
                self.tunnel["pid"] = proc.pid
                self.tunnel["last_error"] = ""
                for raw in iter(proc.stdout.readline, b""):
                    if self._stop.is_set():
                        break
                    line = raw.decode("utf-8", "replace")
                    match = url_re.search(line)
                    if match and match.group(0) != self.tunnel["url"]:
                        self.tunnel["url"] = match.group(0)
                        self.mqtt_publish_now()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
                if self._stop.is_set():
                    return
                self.tunnel["url"] = ""
                self.tunnel["last_error"] = "隧道已退出，30 秒后重试"
            except Exception as exc:  # noqa: BLE001 隧道失败只记录状态
                self.tunnel["last_error"] = "隧道启动失败：%s" % exc
            finally:
                if proc and proc.poll() is None:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                self._tunnel_proc = None
            if self._stop.wait(30):
                return

    # -- 发现 ------------------------------------------------------

    def _broadcast_targets(self):
        targets = {"255.255.255.255"}
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect(("8.8.8.8", 80))
            local_ip = sock.getsockname()[0]
            sock.close()
            parts = local_ip.split(".")
            if len(parts) == 4:
                targets.add(".".join(parts[:3]) + ".255")
        except OSError:
            pass
        return targets

    def _announce_payload(self):
        with self._queue_lock:
            pending = len(self._queue)
        return {
            "magic": MAGIC,
            "node_id": self.node_id,
            "name": self.config.get("display_name") or self.node_id,
            "http_port": int(self.config["listen_port"]),
            "workflow": shared_workflow_id(self.config),
            "share_compute": bool(self.config.get("share_compute")),
            "share_project": bool(self.config.get("share_project")),
            "busy": pending > 0,
            "pending": pending,
            "ts": round(time.time(), 3),
        }

    def _discovery_loop(self):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", int(self.config["discovery_port"])))
            sock.settimeout(2.0)
        except OSError:
            return
        last_send = 0.0
        try:
            while not self._stop.is_set():
                now = time.time()
                if now - last_send >= float(self.config["announce_interval"]):
                    last_send = now
                    payload = json.dumps(self._announce_payload(), ensure_ascii=False).encode("utf-8")
                    for target in self._broadcast_targets():
                        try:
                            sock.sendto(payload, (target, int(self.config["discovery_port"])))
                        except OSError:
                            pass
                try:
                    raw, addr = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                self._on_packet(raw, addr)
        finally:
            sock.close()

    def _on_packet(self, raw, addr):
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(data, dict) or data.get("magic") != MAGIC:
            return
        node_id = str(data.get("node_id") or "")
        if not node_id or node_id == self.node_id:
            return
        port = int(data.get("http_port") or 0)
        if not (0 < port < 65536):
            return
        with _lock:
            self.peers[node_id] = {
                "node_id": node_id,
                "name": str(data.get("name") or node_id),
                "ip": addr[0],
                "http_port": port,
                "workflow": str(data.get("workflow") or ""),
                "share_compute": bool(data.get("share_compute")),
                "share_project": bool(data.get("share_project")),
                "busy": bool(data.get("busy")),
                "pending": int(data.get("pending") or 0),
                "last_seen": time.time(),
            }

    def live_peers(self):
        timeout = float(self.config.get("peer_timeout") or 20)
        now = time.time()
        with _lock:
            stale = [k for k, v in self.peers.items()
                     if now - v["last_seen"] > float(v.get("timeout") or timeout)]
            for key in stale:
                self.peers.pop(key, None)
            return [dict(v, age=round(now - v["last_seen"], 1))
                    for v in self.peers.values()]

    # -- 公网登记（Cloudflare Worker，只登记地址） ------------------

    def _registry_url(self):
        url = str(self.config.get("registry_url") or "").strip().rstrip("/")
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url
        return url

    def _registry_loop(self):
        while not self._stop.is_set():
            self.registry_sync()
            if self._stop.wait(60):
                break

    def registry_sync(self):
        base = self._registry_url()
        if not base:
            return False
        payload = {
            "node_id": self.node_id,
            "name": self.config.get("display_name") or self.node_id,
            "port": int(self.config.get("public_port") or self.config.get("listen_port") or 8097),
            "workflow": shared_workflow_id(self.config),
            "share_compute": bool(self.config.get("share_compute")),
            "share_project": bool(self.config.get("share_project")),
        }
        with self._queue_lock:
            payload["pending"] = len(self._queue)
        payload["busy"] = payload["pending"] > 0
        headers = {"Content-Type": "application/json"}
        key = str(self.config.get("registry_key") or "")
        if key:
            headers["X-P2P-Key"] = key
        request = urllib.request.Request(
            base + "/register", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST", headers=headers)
        now = time.time()
        try:
            with urllib.request.urlopen(request, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            with _lock:
                self.registry["last_at"] = now
                self.registry["last_error"] = str(getattr(exc, "reason", exc))[:200]
            return False
        if not isinstance(data, dict) or not data.get("ok"):
            with _lock:
                self.registry["last_at"] = now
                self.registry["last_error"] = str((data or {}).get("error") or "登记失败")[:200]
            return False
        with _lock:
            self.registry["last_at"] = now
            self.registry["last_ok"] = now
            self.registry["last_error"] = ""
            self.registry["self_ip"] = str(data.get("self_ip") or "")
            for item in data.get("peers") or []:
                self._merge_registry_peer(item)
        return True

    def _merge_registry_peer(self, item):
        if not isinstance(item, dict):
            return
        node_id = str(item.get("node_id") or "")
        if not node_id or node_id == self.node_id:
            return
        port = int(item.get("http_port") or 0)
        ip = str(item.get("ip") or "")
        if not (0 < port < 65536) or not ip:
            return
        if node_id in self.peers and self.peers[node_id].get("via") != "registry":
            return  # 局域网发现优先，延迟更低
        self.peers[node_id] = {
            "node_id": node_id,
            "name": str(item.get("name") or node_id),
            "ip": ip,
            "http_port": port,
            "workflow": str(item.get("workflow") or ""),
            "share_compute": bool(item.get("share_compute")),
            "share_project": bool(item.get("share_project")),
            "busy": bool(item.get("busy")),
            "pending": int(item.get("pending") or 0),
            "last_seen": time.time(),
            "via": "registry",
            "timeout": 150,
        }

    def public_address(self):
        if self.tunnel.get("url"):
            return str(self.tunnel["url"])
        ip = self.registry.get("self_ip") or self.mqtt.get("public_ip") or ""
        if not ip:
            return ""
        port = int(self.config.get("public_port") or self.config.get("listen_port") or 8097)
        host = "[%s]" % ip if ":" in ip else ip
        return "%s:%s" % (host, port)

    # -- 公共 MQTT 发现（免费、无需注册） --------------------------

    def _mqtt_base(self):
        return "updream/p2p/v1/%s" % self.mqtt["room"]

    def _mqtt_topic(self):
        return "%s/%s" % (self._mqtt_base(), self.node_id)

    def _mqtt_inbox_topic(self, node_id=None):
        return "%s/inbox/%s" % (self._mqtt_base(), node_id or self.node_id)

    def _public_ip(self):
        now = time.time()
        cached_at, cached_ip = self._public_ip_cache
        if now - cached_at < (600 if cached_ip else 60):
            return cached_ip
        ipv6_fallback = ""
        for url in ("https://ipinfo.io/ip", "https://myip.ipip.net/json",
                    "https://myip.ipip.net"):
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "updream-p2p/1.0"})
                with _DIRECT_OPENER.open(request, timeout=5) as resp:
                    text = resp.read(4096).decode("utf-8", "replace")
            except (urllib.error.URLError, OSError, ValueError):
                continue
            for raw in re.findall(r"[0-9A-Fa-f][0-9A-Fa-f:.]*[0-9A-Fa-f]", text):
                try:
                    address = ipaddress.ip_address(raw.strip("."))
                except ValueError:
                    continue
                if (address.is_private or address.is_loopback or address.is_link_local
                        or address.is_multicast or address.is_reserved):
                    continue
                if address.version == 4:
                    self._public_ip_cache = (now, str(address))
                    return str(address)
                if not ipv6_fallback:
                    ipv6_fallback = str(address)
        self._public_ip_cache = (now, ipv6_fallback)
        return ipv6_fallback

    def _mqtt_payload(self):
        with self._queue_lock:
            pending = len(self._queue)
        return {
            "node_id": self.node_id,
            "name": self.config.get("display_name") or self.node_id,
            "ip": self._public_ip(),
            "port": int(self.config.get("public_port") or self.config.get("listen_port") or 8097),
            "workflow": shared_workflow_id(self.config),
            "share_compute": bool(self.config.get("share_compute")),
            "share_project": bool(self.config.get("share_project")),
            "busy": pending > 0,
            "pending": pending,
            "relay": bool(self.relay["enabled"]),
            "mode": self.relay["mode"],
            "url": str(self.tunnel.get("url") or ""),
            "ts": int(time.time()),
        }

    def _mqtt_publish(self):
        client = self._mqtt_client
        if not client or not self.mqtt.get("connected"):
            return False
        payload = self._mqtt_payload()
        if not payload["ip"] and not payload.get("relay"):
            self.mqtt["last_error"] = "无法获取公网 IP"
            return False
        try:
            client.publish(self._mqtt_topic(), json.dumps(payload, ensure_ascii=False),
                           qos=0, retain=True)
        except Exception as exc:
            self.mqtt["last_error"] = str(exc)[:200]
            return False
        self.mqtt["last_ok"] = time.time()
        self.mqtt["public_ip"] = payload["ip"]
        self.mqtt["last_error"] = ""
        return True

    def mqtt_publish_now(self):
        return self._mqtt_publish()

    def _merge_mqtt_peer(self, item):
        if not isinstance(item, dict):
            return
        node_id = str(item.get("node_id") or "")
        if not node_id or node_id == self.node_id:
            return
        port = int(item.get("port") or 0)
        ip = str(item.get("ip") or "")
        relay = bool(item.get("relay"))
        if not relay and (not (0 < port < 65536) or not ip):
            return
        with _lock:
            if node_id in self.peers and self.peers[node_id].get("via") != "mqtt":
                return  # 局域网发现优先
            self.peers[node_id] = {
                "node_id": node_id,
                "name": str(item.get("name") or node_id),
                "ip": ip,
                "http_port": port,
                "relay": relay,
                "url": str(item.get("url") or ""),
                "workflow": str(item.get("workflow") or ""),
                "share_compute": bool(item.get("share_compute")),
                "share_project": bool(item.get("share_project")),
                "busy": bool(item.get("busy")),
                "pending": int(item.get("pending") or 0),
                "last_seen": time.time(),
                "via": "mqtt",
                "timeout": 150,
            }

    def _mqtt_loop(self):
        try:
            import paho.mqtt.client as mqtt
        except Exception as exc:
            self.mqtt["last_error"] = "未安装 paho-mqtt：%s" % exc
            return
        base = self._mqtt_base()
        client = mqtt.Client(client_id=self.node_id, clean_session=True)
        self._mqtt_client = client
        client.reconnect_delay_set(min_delay=2, max_delay=30)

        def on_connect(client, userdata, flags, rc, properties=None):
            if int(rc) == 0:
                self.mqtt["connected"] = True
                self.mqtt["last_error"] = ""
                client.subscribe(base + "/+", qos=0)
                client.subscribe(self._mqtt_inbox_topic(), qos=1)
                self._mqtt_publish()
            else:
                self.mqtt["connected"] = False
                self.mqtt["last_error"] = "MQTT 连接失败：%s" % rc

        def on_disconnect(client, userdata, rc, properties=None):
            self.mqtt["connected"] = False
            if rc:
                self.mqtt["last_error"] = "MQTT 已断开：%s" % rc

        def on_message(client, userdata, msg):
            try:
                item = json.loads(msg.payload.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return
            if not isinstance(item, dict):
                return
            if msg.topic == self._mqtt_inbox_topic():
                self._handle_inbox(item)
            elif "/inbox/" not in msg.topic:
                self._merge_mqtt_peer(item)

        client.on_connect = on_connect
        client.on_disconnect = on_disconnect
        client.on_message = on_message

        while not self._stop.is_set():
            try:
                client.connect(self.mqtt["broker"], int(self.mqtt["port"]), 30)
                client.loop_start()
                break
            except Exception as exc:
                self.mqtt["last_error"] = "MQTT 连接失败：%s" % exc
                if self._stop.wait(30):
                    return

        while not self._stop.is_set():
            self._mqtt_publish()
            if self._stop.wait(60):
                break

        try:
            if self.mqtt.get("connected"):
                client.publish(self._mqtt_topic(), b"", qos=0, retain=True)
            client.loop_stop()
            client.disconnect()
        except Exception:
            pass

    # -- 匿名中转任务（不开入站端口） ------------------------------

    def _relay_publish(self, target, message):
        client = self._mqtt_client
        if not client or not self.mqtt.get("connected"):
            raise RuntimeError("公共 MQTT 未连接")
        info = client.publish(self._mqtt_inbox_topic(target),
                              json.dumps(message, ensure_ascii=False), qos=1)
        try:
            info.wait_for_publish(15)
        except Exception as exc:
            raise RuntimeError("任务消息发送失败：%s" % exc)

    def submit_relay(self, target, payload, assets=None):
        prompt = str(payload.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("提示词不能为空")
        if len(prompt) > 4000:
            raise ValueError("提示词过长（上限 4000 字）")
        if not self.mqtt.get("connected"):
            raise ValueError("公共 MQTT 未连接，无法提交中转任务")
        job = {
            "id": uuid.uuid4().hex[:12],
            "status": "preparing",
            "target": target,
            "prompt": prompt,
            "ratio": str(payload.get("ratio") or self.config.get("default_ratio") or "16:9"),
            "duration": int(payload.get("duration") or self.config.get("default_seconds") or 5),
            "resolution": str(payload.get("resolution")
                              or self.config.get("default_resolution") or "720P"),
            "seed": int(payload.get("seed") or 0) or None,
            "created": time.time(),
            "finished": None,
            "error": "",
            "files": [],
            "mode": "relay",
            "asset_files": [],
            "workflow": shared_workflow_id(self.config),
        }
        job["asset_files"] = _save_job_assets(job, assets or [])
        self.relay_jobs[job["id"]] = job
        while len(self.relay_jobs) > MAX_RECENT_JOBS:
            self.relay_jobs.popitem(last=False)
        _persist_job(job)
        threading.Thread(target=self._send_relay_task,
                         args=(job, payload, list(assets or [])), daemon=True).start()
        return job

    def _send_relay_task(self, job, payload, assets):
        try:
            uploaded = []
            for asset in assets[:9]:
                data = (asset or {}).get("data") or b""
                if not data:
                    continue
                name = _safe_filename((asset or {}).get("name") or "asset.png")
                uploaded.append({"name": name,
                                 "url": relay_upload(data, name, self.relay["url"])})
            message = {
                "type": "task",
                "job_id": job["id"],
                "from": self.node_id,
                "from_name": self.config.get("display_name") or self.node_id,
                "workflow": shared_workflow_id(self.config),
                "prompt": job["prompt"],
                "ratio": job["ratio"],
                "duration": job["duration"],
                "resolution": job["resolution"],
                "seed": job["seed"] or 0,
                "assets": uploaded,
                "ts": int(time.time()),
            }
            self._relay_publish(job["target"], message)
            job["status"] = "sent"
            self.relay["last_ok"] = time.time()
            self.relay["last_error"] = ""
            _persist_job(job)
        except Exception as exc:  # noqa: BLE001 中转失败要反馈到页面
            job["status"] = "failed"
            job["error"] = str(exc)
            job["finished"] = time.time()
            self.relay["last_error"] = str(exc)[:200]
            _persist_job(job)

    def _handle_inbox(self, item):
        kind = str(item.get("type") or "")
        if kind == "task":
            threading.Thread(target=self._accept_relay_task, args=(item,), daemon=True).start()
        elif kind == "result":
            self._merge_relay_result(item)

    def _accept_relay_task(self, item):
        requester = str(item.get("from") or "")
        remote_id = str(item.get("job_id") or "")
        if not requester or not remote_id:
            return

        def reject(reason):
            try:
                self._relay_publish(requester, {
                    "type": "result", "job_id": remote_id, "from": self.node_id,
                    "status": "failed", "error": reason, "files": [],
                    "ts": int(time.time()),
                })
            except Exception:
                pass

        if str(item.get("workflow") or "") != shared_workflow_id(self.config):
            reject("工作流不匹配")
            return
        if not self.config.get("share_compute"):
            reject("本节点未开启算力共享")
            return
        assets = []
        try:
            for asset in (item.get("assets") or [])[:9]:
                url = str((asset or {}).get("url") or "")
                if not url.startswith("http"):
                    continue
                data = relay_download(url)
                assets.append({
                    "name": _safe_filename((asset or {}).get("name") or "asset.png"),
                    "data": data,
                })
            self.submit({
                "prompt": item.get("prompt"),
                "ratio": item.get("ratio"),
                "duration": item.get("duration"),
                "resolution": item.get("resolution"),
                "seed": item.get("seed"),
                "from": requester,
                "assets": assets,
                "relay": True,
                "remote_job_id": remote_id,
            })
            self.relay["last_ok"] = time.time()
            self.relay["last_error"] = ""
        except (ValueError, RuntimeError, OSError) as exc:
            reject(str(exc))

    def _merge_relay_result(self, item):
        job = self.relay_jobs.get(str(item.get("job_id") or ""))
        if not job or str(item.get("from") or "") != str(job.get("target") or ""):
            return
        job["status"] = "done" if str(item.get("status")) == "done" else "failed"
        job["error"] = str(item.get("error") or "")
        job["files"] = item.get("files") or []
        job["finished"] = time.time()
        _persist_job(job)

    def _publish_relay_result(self, job):
        requester = str(job.get("requester") or "")
        remote_id = str(job.get("remote_job_id") or "")
        if not requester or not remote_id:
            return
        files = []
        error = job.get("error") or ""
        if job.get("status") == "done":
            try:
                data = ConfigStore().read()
                base = data.get("base") or {}
                url = str((base.get("comfyui") or {}).get("url") or "").strip() \
                    or "http://127.0.0.1:8188"
                client = ComfyClient(url, timeout=120)
                for item in job.get("files") or []:
                    body = client.view(item.get("filename"), item.get("subfolder") or "",
                                       item.get("type") or "output")
                    if isinstance(body, str):
                        body = body.encode("utf-8")
                    link = relay_upload(body, item.get("filename") or "result.bin",
                                        self.relay["url"])
                    files.append({"name": item.get("filename") or "result", "url": link})
            except Exception as exc:  # noqa: BLE001 上传失败要把原因回传
                error = "结果回传失败：%s" % exc
                job["status"] = "failed"
        try:
            self._relay_publish(requester, {
                "type": "result", "job_id": remote_id, "from": self.node_id,
                "status": job.get("status"), "error": error, "files": files,
                "ts": int(time.time()),
            })
            self.relay["last_ok"] = time.time()
            self.relay["last_error"] = ""
        except Exception as exc:  # noqa: BLE001 掉线时只记录状态
            self.relay["last_error"] = str(exc)[:200]

    def network_stats(self):
        peers = self.live_peers()
        return {
            "online": len(peers) + 1,
            "sharing": sum(1 for p in peers if p.get("share_compute"))
                       + (1 if self.config.get("share_compute") else 0),
        }

    def broadcast(self):
        payload = json.dumps(self._announce_payload(), ensure_ascii=False).encode("utf-8")
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for target in self._broadcast_targets():
                try:
                    sock.sendto(payload, (target, int(self.config["discovery_port"])))
                except OSError:
                    pass
            sock.close()
        except OSError:
            pass

    # -- 任务 ------------------------------------------------------

    def submit(self, payload):
        prompt = str(payload.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("提示词不能为空")
        if len(prompt) > 4000:
            raise ValueError("提示词过长（上限 4000 字）")
        if not self.config.get("share_compute"):
            raise ValueError("本节点未开启算力共享")
        with self._queue_lock:
            if len(self._queue) >= int(self.config.get("max_queue") or 2):
                raise ValueError("队列已满，请稍后重试")
            assets = []
            for asset in (payload.get("assets") or [])[:9]:
                if not isinstance(asset, dict):
                    continue
                data = asset.get("data")
                if isinstance(data, str):
                    if data.startswith("data:") and "," in data:
                        data = data.split(",", 1)[1]
                    try:
                        data = base64.b64decode(data, validate=True)
                    except Exception:
                        continue
                if isinstance(data, (bytes, bytearray)) and data:
                    assets.append({"name": _safe_filename(asset.get("name") or "asset.png"),
                                   "data": bytes(data)})
            job = {
                "id": uuid.uuid4().hex[:12],
                "status": "queued",
                "prompt": prompt,
                "ratio": str(payload.get("ratio") or self.config.get("default_ratio") or "16:9"),
                "duration": int(payload.get("duration") or self.config.get("default_seconds") or 5),
                "resolution": str(payload.get("resolution") or self.config.get("default_resolution") or "720P"),
                "seed": int(payload.get("seed") or 0) or None,
                "created": time.time(),
                "started": None,
                "finished": None,
                "error": "",
                "files": [],
                "prompt_id": "",
                "from": str(payload.get("from") or ""),
                "requester": str(payload.get("requester") or ""),
                "remote_job_id": str(payload.get("remote_job_id") or ""),
                "relay": bool(payload.get("relay")),
                "assets": assets,
                "asset_files": [],
                "asset_errors": list(payload.get("asset_errors") or []),
                "workflow": shared_workflow_id(self.config),
            }
            job["asset_files"] = _save_job_assets(job, assets)
            self._queue.append(job)
            self.jobs[job["id"]] = job
            while len(self.jobs) > MAX_RECENT_JOBS:
                self.jobs.popitem(last=False)
            _persist_job(job)
        return job

    def _worker_loop(self):
        while not self._stop.is_set():
            with self._queue_lock:
                job = self._queue.pop(0) if self._queue else None
            if not job:
                time.sleep(0.5)
                continue
            self._execute(job)

    def _execute(self, job):
        job["status"] = "running"
        job["started"] = time.time()
        _persist_job(job)
        try:
            data = ConfigStore().read()
            wf_id = shared_workflow_id(self.config)
            wf = next((w for w in data.get("workflows") or []
                       if str(w.get("id")) == wf_id), None)
            if not wf:
                raise RuntimeError("本机未安装共享工作流：%s" % wf_id)
            rel = str(wf.get("workflow_file") or "")
            absolute = paths.resolve(rel)
            if not os.path.isfile(absolute):
                raise RuntimeError("共享工作流文件不存在：%s" % rel)
            with open(absolute, "r", encoding="utf-8") as f:
                template = json.load(f)
            port_id = ""
            for port in data.get("ports") or []:
                local = (port.get("default_workflow") or {}).get("local")
                if str(local) == wf_id:
                    port_id = str(port.get("id") or "")
                    break
            base = data.get("base") or {}
            url = str((base.get("comfyui") or {}).get("url") or "").strip()
            url = url or str((data.get("settings") or {}).get("comfyui_url") or "").strip()
            url = url or "http://127.0.0.1:8188"
            client = ComfyClient(url, timeout=30)
            image_names = []
            for asset in job.get("assets") or []:
                data_bytes = (asset or {}).get("data") or b""
                if not data_bytes:
                    continue
                info = client.upload_image(data_bytes,
                                           _safe_filename((asset or {}).get("name") or "asset.png"))
                image_names.append(str((info or {}).get("name")
                                       or (asset or {}).get("name") or "asset.png"))
            payload = pipeline_runtime.build_comfy_payload(
                port_id, wf, template, job["prompt"], image_names, [],
                job["ratio"], job["duration"], None, job["resolution"], job["seed"])
            workflow = payload.get("workflow")
            if not workflow:
                raise RuntimeError("未能构建 ComfyUI 工作流")
            post_plan = None
            if str(wf.get("type") or "video") != "image":
                post_plan = _shared_post_plan(wf, job["resolution"],
                                              job["duration"], workflow)
            submitted = client.submit(workflow)
            prompt_id = str((submitted or {}).get("prompt_id") or "")
            if not prompt_id:
                raise RuntimeError("ComfyUI 未返回 prompt_id")
            job["prompt_id"] = prompt_id
            entry = client.wait_history(prompt_id, timeout=1800, interval=2.0)
            job["files"] = _extract_files(entry)
            if post_plan and job["files"]:
                job["files"], post_err = _apply_shared_postprocess(job["files"], post_plan)
                if post_err:
                    job["postprocess_error"] = post_err
            job["status"] = "done"
        except Exception as exc:  # noqa: BLE001 任务失败要回传给对端
            job["status"] = "failed"
            job["error"] = str(exc)
        finally:
            job["finished"] = time.time()
            job["assets"] = []
            _persist_job(job)
            if job.get("relay"):
                self._publish_relay_result(job)

    # -- 快照 ------------------------------------------------------

    def snapshot(self):
        with self._queue_lock:
            pending = len(self._queue)
        jobs = []
        for job in list(self.jobs.values())[-MAX_RECENT_JOBS:][::-1]:
            jobs.append({
                "id": job["id"], "status": job["status"], "prompt": job["prompt"],
                "created": job["created"], "started": job["started"],
                "finished": job["finished"], "error": job["error"],
                "files": job["files"], "prompt_id": job["prompt_id"],
                "ratio": job["ratio"], "duration": job["duration"],
                "resolution": job["resolution"], "seed": job.get("seed"),
                "assets": job.get("asset_files") or [],
                "asset_errors": job.get("asset_errors") or [],
                "postprocess_error": job.get("postprocess_error") or "",
                "workflow": job.get("workflow") or shared_workflow_id(self.config),
                "from": job.get("from") or "", "requester": job.get("requester") or "",
                "relay": bool(job.get("relay")), "target": job.get("target") or "",
                "mode": job.get("mode") or "",
            })
        return {
            "node_id": self.node_id,
            "name": self.config.get("display_name"),
            "listen_port": self.config.get("listen_port"),
            "discovery_port": self.config.get("discovery_port"),
            "share_compute": bool(self.config.get("share_compute")),
            "share_project": bool(self.config.get("share_project")),
            "busy": any(j["status"] == "running" for j in jobs) or pending > 0,
            "pending": pending,
            "public_address": self.public_address(),
            "registry": dict(self.registry),
            "mqtt": dict(self.mqtt),
            "relay": dict(self.relay),
            "tunnel": dict(self.tunnel),
            "entry": dict(self.entry),
            "network": self.network_stats(),
            "jobs": jobs,
        }


def _shared_post_plan(wf, resolution, duration, workflow):
    """共享算力固定启用 RTX 超分 + 2x 插帧，不受全局输出策略关闭影响。"""
    try:
        import proxy_runninghub as post
    except Exception:
        return None
    params = dict(post.COMFY_UPSCALE_DEFAULTS["rtx"])
    params.update(post.comfy_upscale_params("rtx") or {})
    params["sr"] = True
    params["interp"] = True
    if not params.get("multiplier"):
        params["multiplier"] = 2
    plan = {"mode": "rtx", "factor": 2.0,
            "tier": post.comfy_tier(resolution) or "720p",
            "params": params, "fps_factor": 2.0}
    try:
        plan["frames"] = post.comfy_frames(duration)
        plan["fps"] = post.comfy_create_video_fps(workflow)
    except Exception:
        pass
    return plan


def _apply_shared_postprocess(files, plan):
    """对共享算力成片做本地超分/插帧；失败保留原片并返回原因。"""
    if not files or not plan:
        return files, ""
    try:
        import proxy_runninghub as post
    except Exception as exc:  # noqa: BLE001 后处理不可用不影响原片
        return files, "后处理模块不可用：%s" % exc
    try:
        staged, err = post.comfy_upscale_stage_video(files[0])
        if err:
            return files, err
        up_wf, err = post.comfy_build_upscale_workflow(staged, plan)
        if err:
            return files, err
        up_id, err = post.comfy_submit_workflow(up_wf)
        if err:
            return files, err
        deadline = time.time() + 1800
        while time.time() < deadline:
            status, up_item, qerr = post.comfy_query_task(up_id)
            if status == "success" and up_item:
                return [up_item], ""
            if status == "failed":
                return files, qerr or "超分插帧任务失败"
            time.sleep(2)
        return files, "超分插帧任务超时"
    except Exception as exc:  # noqa: BLE001 后处理失败要保住生成结果
        return files, str(exc)


def _extract_files(entry):
    files = []
    for node_output in ((entry or {}).get("outputs") or {}).values():
        if not isinstance(node_output, dict):
            continue
        for key in ("images", "videos", "gifs"):
            for item in node_output.get(key) or []:
                if isinstance(item, dict) and item.get("filename"):
                    files.append({
                        "filename": item.get("filename"),
                        "subfolder": item.get("subfolder") or "",
                        "type": item.get("type") or "output",
                    })
    return files


# ---------------- HTTP 服务 ----------------

class P2PHandler(BaseHTTPRequestHandler):
    node = None
    server_version = "UpComfyP2P/1.0"

    def log_message(self, fmt, *args):
        return

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _send(self, status, body, content_type="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status, payload):
        self._send(status, json.dumps(payload, ensure_ascii=False))

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = urllib.parse.parse_qs(parsed.query)
        node = self.node
        if node is None:
            self._json(503, {"ok": False, "error": "P2P 节点未启动"})
            return
        if path == "/p2p/info":
            self._json(200, {"ok": True, **node.snapshot(),
                             "workflow": workflow_info()})
            return
        if path == "/p2p/peers":
            self._json(200, {"ok": True, "peers": node.live_peers()})
            return
        if path == "/p2p/project":
            info = workflow_info()
            self._json(200, {"ok": True, "node": {"node_id": node.node_id,
                                                  "name": node.config.get("display_name")},
                             "workflow": info,
                             "files": [info] if info.get("available") else []})
            return
        if path == "/p2p/file":
            rel = (query.get("path") or [""])[0]
            allowed = _shared_files()
            if rel not in allowed:
                self._json(403, {"ok": False, "error": "该文件不在共享白名单"})
                return
            absolute = paths.resolve(rel)
            try:
                with open(absolute, "rb") as f:
                    body = f.read()
            except OSError as exc:
                self._json(404, {"ok": False, "error": str(exc)})
                return
            self._send(200, body, "application/json; charset=utf-8")
            return
        if path == "/p2p/jobs":
            self._json(200, {"ok": True, "jobs": node.snapshot()["jobs"]})
            return
        if path.startswith("/p2p/jobs/"):
            job_id = path.split("/")[-1]
            job = node.jobs.get(job_id)
            if not job:
                self._json(404, {"ok": False, "error": "任务不存在"})
                return
            self._json(200, {"ok": True, "job": {
                "id": job["id"], "status": job["status"], "error": job["error"],
                "files": job["files"], "prompt_id": job["prompt_id"],
                "prompt": job["prompt"], "ratio": job.get("ratio"),
                "duration": job.get("duration"), "resolution": job.get("resolution"),
                "seed": job.get("seed"), "assets": job.get("asset_files") or [],
                "created": job["created"], "started": job["started"],
                "finished": job["finished"],
            }})
            return
        if path == "/p2p/view":
            filename = (query.get("filename") or [""])[0]
            subfolder = (query.get("subfolder") or [""])[0]
            folder_type = (query.get("type") or ["output"])[0]
            if not filename:
                self._json(400, {"ok": False, "error": "缺少 filename"})
                return
            try:
                data = ConfigStore().read()
                base = data.get("base") or {}
                url = str((base.get("comfyui") or {}).get("url") or "").strip() \
                    or "http://127.0.0.1:8188"
                body = ComfyClient(url, timeout=60).view(filename, subfolder, folder_type)
            except Exception as exc:  # noqa: BLE001 代理失败直接回传
                self._json(502, {"ok": False, "error": str(exc)})
                return
            if isinstance(body, str):
                body = body.encode("utf-8")
            mime = "application/octet-stream"
            lower = filename.lower()
            for suffix, kind in ((".mp4", "video/mp4"), (".webm", "video/webm"),
                                 (".png", "image/png"), (".jpg", "image/jpeg"),
                                 (".jpeg", "image/jpeg"), (".webp", "image/webp"),
                                 (".gif", "image/gif")):
                if lower.endswith(suffix):
                    mime = kind
                    break
            self._send(200, body, mime)
            return
        self._json(404, {"ok": False, "error": "未知路径：%s" % path})

    def do_POST(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        node = self.node
        if node is None:
            self._json(503, {"ok": False, "error": "P2P 节点未启动"})
            return
        if path != "/p2p/jobs":
            self._json(404, {"ok": False, "error": "未知路径：%s" % path})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("请求体必须是 JSON 对象")
            job = node.submit(payload)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._json(400, {"ok": False, "error": str(exc)})
            return
        self._json(200, {"ok": True, "job": {"id": job["id"], "status": job["status"]},
                         "node": {"node_id": node.node_id,
                                  "name": node.config.get("display_name")}})


# ---------------- 单例入口 ----------------

def current():
    with _lock:
        return _node


def ensure_started():
    """按配置启动（若已启用）；8010 控制台启动时调用。"""
    with _lock:
        global _node
        cfg = load_config()
        if not cfg.get("enabled"):
            return None
        if _node is not None:
            return _node
        node = P2PNode(cfg)
        try:
            node.start()
        except RuntimeError:
            return None
        _node = node
        return node


def restart(cfg):
    global _node
    stop()
    with _lock:
        if not cfg.get("enabled"):
            return None
        node = P2PNode(cfg)
        node.start()
        _node = node
        return node


def stop():
    global _node
    with _lock:
        node = _node
        _node = None
    if node:
        node.stop()


def status():
    cfg = load_config()
    node = current()
    snap = node.snapshot() if node else None
    hist_jobs, hist_relay = ([], [])
    if node is None:
        hist_jobs, hist_relay = load_history()
    payload = {
        "ok": True,
        "config": cfg,
        "running": bool(node),
        "listen_port": (node.config.get("listen_port") if node else cfg.get("listen_port")),
        "discovery_port": cfg.get("discovery_port"),
        "node": snap if snap else ({"jobs": hist_jobs[::-1], "busy": False, "pending": 0}
                                   if hist_jobs else None),
        "peers": node.live_peers() if node else [],
        "workflow": workflow_info(),
        "registry": (snap.get("registry") if snap else {
            "url": cfg.get("registry_url") or "",
            "last_ok": 0, "last_at": 0, "last_error": "", "self_ip": "",
        }),
        "mqtt": (snap.get("mqtt") if snap else {
            "enabled": bool(cfg.get("mqtt_enabled")),
            "broker": cfg.get("mqtt_broker") or "broker.emqx.io",
            "port": cfg.get("mqtt_port") or 1883,
            "room": cfg.get("mqtt_room") or "updream-p2p-v1",
            "connected": False, "last_ok": 0, "last_error": "", "public_ip": "",
        }),
        "relay": (snap.get("relay") if snap else {
            "mode": cfg.get("transfer_mode") or "auto",
            "url": cfg.get("relay_url") or "https://qu.ax",
            "enabled": str(cfg.get("transfer_mode") or "auto") in ("auto", "relay"),
            "last_ok": 0, "last_error": "",
        }),
        "tunnel": (snap.get("tunnel") if snap else {
            "enabled": bool(cfg.get("tunnel_enabled")),
            "url": "", "last_error": "", "pid": 0,
        }),
        "entry": (snap.get("entry") if snap else {
            "port": int(cfg.get("entry_port") or 8099), "error": "共享未开启",
        }),
        "network": (snap.get("network") if snap else {"online": 0, "sharing": 0}),
        "relay_jobs": (list(node.relay_jobs.values())[::-1] if node else hist_relay[::-1]),
        "public_address": node.public_address() if node else "",
        "limits": {"max_queue": cfg.get("max_queue"), "workflow_id": shared_workflow_id(cfg)},
    }
    return payload


def _peer_base(peer):
    url = str(peer.get("url") or "").strip()
    if url.startswith("http"):
        return url.rstrip("/")
    host = str(peer.get("ip") or "")
    if ":" in host and not host.startswith("["):
        host = "[%s]" % host
    return "http://%s:%s" % (host, peer["http_port"])


def submit_to_peer(peer, payload):
    url = _peer_base(peer) + "/p2p/jobs"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with _DIRECT_OPENER.open(request, timeout=180) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError("无法连接节点 %s：%s" % (peer.get("name") or peer.get("ip"),
                                                getattr(exc, "reason", exc)))


def fetch_peer(peer, path, timeout=20):
    url = _peer_base(peer) + path
    try:
        with _DIRECT_OPENER.open(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError("无法连接节点 %s：%s" % (peer.get("name") or peer.get("ip"),
                                                getattr(exc, "reason", exc)))


def fetch_peer_bytes(peer, path, timeout=60):
    url = _peer_base(peer) + path
    try:
        with _DIRECT_OPENER.open(url, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.URLError as exc:
        raise RuntimeError("无法连接节点 %s：%s" % (peer.get("name") or peer.get("ip"),
                                                getattr(exc, "reason", exc)))


# ---------------- 共享算力入口端口（UPdream 可直接选择） ----------------

ENTRY_JOBS = {}
_ENTRY_LOCK = threading.Lock()
_ENTRY_ADMIN_BASE = "http://127.0.0.1:8010"


def _entry_media(url, index):
    """把 UPdream 传来的参考图地址转成字节；支持 data URL 与 http(s)。"""
    if url.startswith("data:"):
        header, _, payload = url.partition(",")
        raw = base64.b64decode(payload, validate=False)
        if len(raw) > MAX_ENTRY_ASSET_BYTES:
            raise ValueError("超过 %.0fMB" % (MAX_ENTRY_ASSET_BYTES / 1024 / 1024))
        mime = header[5:].split(";")[0] or "image/png"
        ext = mimetypes.guess_extension(mime) or ".png"
        return raw, "ref-%d%s" % (index + 1, ext)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36",
        "Referer": "https://www.bilibili.com/",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    last_error = None
    for _attempt in range(2):
        try:
            request = urllib.request.Request(url, headers=headers)
            with _DIRECT_OPENER.open(request, timeout=30) as resp:
                declared = 0
                try:
                    declared = int(resp.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    declared = 0
                if declared > MAX_ENTRY_ASSET_BYTES:
                    raise ValueError("超过 %.0fMB" % (MAX_ENTRY_ASSET_BYTES / 1024 / 1024))
                raw = resp.read(MAX_ENTRY_ASSET_BYTES + 1)
            if len(raw) > MAX_ENTRY_ASSET_BYTES:
                raise ValueError("超过 %.0fMB" % (MAX_ENTRY_ASSET_BYTES / 1024 / 1024))
            name = os.path.basename(urllib.parse.urlparse(url).path) or ("ref-%d.png" % (index + 1))
            return raw, _safe_filename(name)
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001 网络错误重试一次后给出原因
            last_error = exc
            time.sleep(0.3)
    raise ValueError("下载失败：%s" % last_error)


def _entry_payload(body):
    content = body.get("content") or []
    prompt_parts, assets, asset_errors = [], [], []
    total_bytes = 0
    for item in content:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if isinstance(text, str) and text.strip():
            prompt_parts.append(text.strip())
        url = item.get("image_url")
        if isinstance(url, dict):
            url = url.get("url")
        if not (isinstance(url, str) and url):
            continue
        index = len(assets) + len(asset_errors)
        label = "参考图 %d" % (index + 1)
        if len(assets) >= MAX_ENTRY_ASSETS:
            asset_errors.append({"index": index + 1, "name": label,
                                 "reason": "超过 %d 张上限" % MAX_ENTRY_ASSETS})
            continue
        try:
            raw, name = _entry_media(url, index)
        except Exception as exc:  # noqa: BLE001 单张失败不影响其余素材
            asset_errors.append({"index": index + 1, "name": label, "reason": str(exc)})
            continue
        if not raw:
            asset_errors.append({"index": index + 1, "name": label, "reason": "内容为空"})
            continue
        if total_bytes + len(raw) > MAX_ENTRY_TOTAL_BYTES:
            asset_errors.append({"index": index + 1, "name": label,
                                 "reason": "素材总量超过 %.0fMB"
                                           % (MAX_ENTRY_TOTAL_BYTES / 1024 / 1024)})
            continue
        total_bytes += len(raw)
        assets.append({"name": name, "data": raw})
    prompt = "\n".join(prompt_parts).strip() or str(body.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("缺少提示词")
    if len(prompt) > 4000:
        raise ValueError("提示词过长（上限 4000 字）")
    try:
        duration = int(body.get("duration") or 5)
    except (TypeError, ValueError):
        duration = 5
    try:
        seed = int(body.get("seed") or 0)
    except (TypeError, ValueError):
        seed = 0
    return {
        "prompt": prompt,
        "ratio": str(body.get("ratio") or body.get("aspect_ratio") or "16:9"),
        "duration": max(1, min(duration, 30)),
        "resolution": str(body.get("resolution") or "720P"),
        "seed": seed,
        "assets": assets,
        "asset_errors": asset_errors,
    }


def _entry_submit(body):
    node = current()
    if not node:
        raise ValueError("共享算力未开启，请先在算力共享页开启开关")
    payload = _entry_payload(body)
    peer = next((item for item in node.live_peers() if item.get("share_compute")), None)
    if peer:
        try:
            remote_payload = dict(payload)
            remote_payload["assets"] = [
                {"name": item["name"],
                 "data": base64.b64encode(item["data"]).decode("ascii")}
                for item in payload.get("assets") or []]
            result = submit_to_peer(peer, remote_payload) or {}
            remote = result.get("job") or {}
            task_id = str(remote.get("id") or "")
            if not task_id:
                raise RuntimeError("对端未返回任务号")
            with _ENTRY_LOCK:
                ENTRY_JOBS[task_id] = {"peer": peer}
            return {"id": task_id, "status": "running"}
        except Exception:
            pass
    job = node.submit(payload)
    return {"id": job["id"], "status": "queued"}


def _entry_file_url(file, peer):
    if file.get("url"):
        return str(file["url"])
    if not file.get("filename"):
        return ""
    query = urllib.parse.urlencode({
        "filename": file.get("filename") or "",
        "subfolder": file.get("subfolder") or "",
        "type": file.get("type") or "output",
    })
    if peer:
        return _peer_base(peer) + "/p2p/view?" + query
    return _ENTRY_ADMIN_BASE + "/api/v2/p2p/view?" + query


def _entry_status(task_id, job, peer):
    status = str(job.get("status") or "")
    if status in ("done", "succeeded"):
        file = (job.get("files") or [{}])[0]
        url = _entry_file_url(file, peer)
        name = str(file.get("filename") or file.get("name") or "").lower()
        content = {"image_url": url} if name.endswith(
            (".png", ".jpg", ".jpeg", ".webp", ".gif")) else {"video_url": url}
        return {"id": task_id, "status": "succeeded", "content": content}
    if status == "failed":
        return {"id": task_id, "status": "failed",
                "error": job.get("error") or "生成失败"}
    return {"id": task_id, "status": "running"}


def _entry_query(task_id):
    with _ENTRY_LOCK:
        entry = dict(ENTRY_JOBS.get(task_id) or {})
    peer = entry.get("peer")
    if peer:
        try:
            result = fetch_peer(peer, "/p2p/jobs/" + urllib.parse.quote(task_id))
        except Exception:
            return {"id": task_id, "status": "running"}
        return _entry_status(task_id, (result or {}).get("job") or {}, peer)
    node = current()
    job = None
    if node:
        job = node.jobs.get(task_id) or node.relay_jobs.get(task_id)
    if job is None:
        jobs, relay = load_history()
        job = next((item for item in jobs + relay if item.get("id") == task_id), None)
    if job is None:
        raise ValueError("任务不存在：%s" % task_id)
    return _entry_status(task_id, job, None)


class _EntryHandler(BaseHTTPRequestHandler):
    server_version = "UpComfyP2P/1.0"

    def log_message(self, fmt, *args):
        return

    def _send(self, code, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        if path.endswith("/contents/generations/tasks"):
            try:
                result = _entry_submit(self._read())
            except Exception as exc:  # noqa: BLE001 入口错误要原样返回给 UPdream
                self._send(400, {"error": str(exc)})
                return
            self._send(200, result)
            return
        self._send(404, {"error": "Not Found"})

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/")
        if path in ("", "/", "/health"):
            self._send(200, {"ok": True, "mode": "p2p-share"})
            return
        if path in ("/models", "/v1/models"):
            self._send(200, {"object": "list",
                             "data": [{"id": "p2p-share", "object": "model"}]})
            return
        if "/contents/generations/tasks/" in path:
            task_id = path.rsplit("/", 1)[-1]
            try:
                result = _entry_query(task_id)
            except Exception as exc:  # noqa: BLE001
                self._send(404, {"error": str(exc)})
                return
            self._send(200, result)
            return
        self._send(404, {"error": "Not Found"})


def start_entry_server(node):
    port = int(node.config.get("entry_port") or 8099)
    if port == int(node.config.get("listen_port") or 0):
        node.entry["error"] = "入口端口不能与 P2P 监听端口相同"
        return
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), _EntryHandler)
        server.daemon_threads = True
    except OSError as exc:
        node.entry["error"] = "入口端口 %s 无法监听：%s" % (port, exc)
        return
    node.entry_server = server
    node.entry = {"port": port, "error": ""}
    threading.Thread(target=server.serve_forever, name="p2p-entry",
                     daemon=True).start()
