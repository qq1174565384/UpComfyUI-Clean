#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""updream_comfyUI MCP 服务（stdio）

作用：
  1. 每次 Agent 启动 MCP 时，自动拉起 8000/8002/8004/8006 四个代理端口；
  2. 把 UPdream 中转能力包装成 MCP 工具，供 Agent 直接调用；
  3. 云端工具从环境变量 RUNNINGHUB_API_KEY 读取 Key，绝不落盘。

MCP 客户端配置见 mcp_config.example.json，接入说明见 AGENTS.md。
"""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
PROXY = os.path.join(ROOT, "proxy_runninghub.py")
LOG_DIR = os.path.join(ROOT, "data", "logs")
SERVER_NAME = "updream-comfyui"
SERVER_VERSION = "1.0.0"

# 端口 -> (workflow-id, 说明)
PORTS = {
    8000: ("runninghub_speed_h3_v2", "云端视频"),
    8002: ("runninghub_gptimage2_lowcost", "云端图片"),
    8004: ("comfyui_local_ph3_image", "本地图片"),
    8006: ("comfyui_local_h3_v2", "本地视频"),
}

_children = {}
_started = False


def _log(msg):
    sys.stderr.write("[updream-mcp] %s\n" % msg)
    sys.stderr.flush()


def _port_open(port, timeout=0.35):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _start_port(port, workflow_id):
    if _port_open(port):
        return True
    if port in _children and _children[port].poll() is None:
        pass
    else:
        os.makedirs(LOG_DIR, exist_ok=True)
        log_path = os.path.join(LOG_DIR, "mcp_%d.log" % port)
        log = open(log_path, "ab", buffering=0)
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        env = dict(os.environ)
        env.setdefault("PYTHONIOENCODING", "utf-8")
        try:
            proc = subprocess.Popen(
                [sys.executable, PROXY, "--port", str(port), "--workflow-id", workflow_id],
                cwd=ROOT, stdout=log, stderr=log, env=env, **kwargs
            )
        except Exception as exc:
            _log("启动 %d 失败: %s" % (port, exc))
            return False
        _children[port] = proc
        _log("已启动端口 %d (pid=%s)" % (port, proc.pid))
    deadline = time.time() + 15
    while time.time() < deadline:
        if _port_open(port):
            return True
        time.sleep(0.3)
    return False


def ensure_services():
    global _started
    result = {}
    for port, (wf, label) in PORTS.items():
        result[port] = {"ok": _start_port(port, wf), "label": label}
    _started = all(v["ok"] for v in result.values())
    return result


def _http(port, method, path, payload=None, key="local", timeout=60):
    url = "http://127.0.0.1:%d%s" % (port, path)
    headers = {"Authorization": "Bearer %s" % key, "Content-Type": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            body = {"error": raw}
        body.setdefault("http_status", exc.code)
        return body
    except Exception as exc:
        return {"error": "%s: %s" % (type(exc).__name__, exc)}


def _cloud_key():
    return (os.environ.get("RUNNINGHUB_API_KEY") or "").strip()


def _key_for(cloud):
    if not cloud:
        return "local"
    key = _cloud_key()
    if not key:
        raise RuntimeError(
            "缺少 RUNNINGHUB_API_KEY。请向用户索取 RunningHub API Key，"
            "写入 MCP 配置的 env（RUNNINGHUB_API_KEY）后重启 MCP；不要写进任何文件。"
        )
    return key


def _text(value, is_error=False):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": value}], "isError": is_error}


TOOLS = [
    {
        "name": "updream_info",
        "description": "说明 updream_comfyUI 是什么、各端口分别做什么、本地和云端的区别。首次接手项目时先调用。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "updream_status",
        "description": "启动并检查 8000/8002/8004/8006 四个代理端口、ComfyUI 8188 状态、当前视频模式和超分方案。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "start_services",
        "description": "确保四个代理端口已启动（MCP 通常会自动做，可手动调用）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "stop_services",
        "description": "停止由本 MCP 进程启动的代理端口；外部启动的端口不受影响。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "set_video_mode",
        "description": "切换视频模式，8000 与 8006 共用。可选 standard / ultrafast4v80 / pika_ref2va / pika_ref2va_user_mp / pika_taomate / updream_wan3.0（仅 8000，走本机 updream CLI）。",
        "inputSchema": {
            "type": "object",
            "properties": {"mode": {"type": "string", "enum": ["standard", "ultrafast4v80", "pika_ref2va", "pika_ref2va_user_mp", "pika_taomate", "updream_wan3.0"]}},
            "required": ["mode"],
        },
    },
    {
        "name": "set_upscale",
        "description": "切换云端超分方案。off 关闭；rtx 快；seedvr2 质量好但慢；relayvsr 折中。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["off", "rtx", "seedvr2", "relayvsr"]},
                "sr": {"type": "boolean", "description": "RTX 超分开关"},
                "interp": {"type": "boolean", "description": "RTX 补帧开关"},
            },
            "required": ["mode"],
        },
    },
    {
        "name": "submit_video",
        "description": "提交视频任务。images 至少 1 个 http(s) URL；cloud=true 走 8000（计费），false 走 8006（免费但串行）。返回任务 id。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "images": {"type": "array", "items": {"type": "string"}},
                "audios": {"type": "array", "items": {"type": "string"}},
                "ratio": {"type": "string", "description": "默认 16:9"},
                "duration": {"type": "number", "description": "秒，默认 5"},
                "resolution": {"type": "string", "description": "480p / 720p"},
                "megapixels": {"type": "number"},
                "cloud": {"type": "boolean", "description": "默认 true"},
            },
            "required": ["prompt", "images"],
        },
    },
    {
        "name": "get_video_task",
        "description": "查询一次视频任务状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "cloud": {"type": "boolean", "description": "默认 true"},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "wait_video",
        "description": "轮询视频任务直到成功/失败/超时，默认最多 600 秒；长任务可传 timeout_s 到 7200。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "cloud": {"type": "boolean", "description": "默认 true"},
                "timeout_s": {"type": "number", "description": "默认 600，最大 7200"},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "generate_image",
        "description": "生成或编辑图片。cloud=true 走 8002（计费），false 走 8004（免费）。images 为空则文生图，否则图片编辑。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "images": {"type": "array", "items": {"type": "string"}},
                "size": {"type": "string", "description": "如 1024x1024"},
                "resolution": {"type": "string", "description": "1k / 2k / 4k"},
                "cloud": {"type": "boolean", "description": "默认 true"},
            },
            "required": ["prompt"],
        },
    },
]


def _mode_state():
    data = _http(8000, "GET", "/api/status", key="local", timeout=10)
    if "error" in data:
        return data
    return {
        "video_mode": data.get("video_mode"),
        "upscale": data.get("local_upscale"),
        "upscale_params": data.get("local_upscale_params"),
        "cloud_deploy": data.get("cloud_deploy"),
    }


def call_tool(name, args):
    if name == "updream_info":
        return _text(
            "updream_comfyUI 是一个本机 HTTP 代理，把 UPdream 的请求转给三种后端：\n"
            "- 云端视频/图片（如 8000 / 8022 / 8002）：RunningHub，按次计费，可并发；\n"
            "- 本地视频/图片（如 8006 / 8008 / 8004 / 8012 / 8014 / 8016 / 8020）：本机 ComfyUI，免费，串行；\n"
            "- 云端视频端口可选 updream_wan3 模式，走本机 updream CLI。\n"
            "视频是异步（提交拿 id 再轮询），图片是同步。\n"
            "云端需要真实 RunningHub Key；本地 Key 任意。\n"
            "端口与绑定工作流以 workflows.json / 8010 控制台为准。\n"
            "MCP 默认只自动拉起 8000/8002/8004/8006 四个基础端口，但不会启动 ComfyUI；"
            "其余端口和 ComfyUI 请运行 start_all.bat。\n\n"
            "在 UPdream 客户端里建 API 渠道（Agent 自己操作，不要让用户手动填）：\n"
            "- 云端视频：Seedance(火山方舟) / video / Seedance 2.5 / Endpoint sed2 / http://127.0.0.1:8000 / 真实 RunningHub Key\n"
            "- 云端图片：OpenAI Images API / image / GPT Image 2 / Endpoint 留空 / http://127.0.0.1:8002 / 真实 RunningHub Key\n"
            "- 本地视频：Seedance(火山方舟) / video / Seedance 2.5 / Endpoint sed2 / http://127.0.0.1:8006 / 任意非空\n"
            "- 本地图片：OpenAI Images API / image / GPT Image 2 / Endpoint 留空 / http://127.0.0.1:8004 / 任意非空\n"
            "其余端口按同样规则另建渠道，地址换成对应端口。\n"
            "地址只填到端口；建完在生成页选中对应渠道，否则不生效。"
        )

    if name in ("updream_status", "start_services"):
        states = ensure_services()
        status = {}
        for port, info in states.items():
            if info["ok"]:
                status[port] = _http(port, "GET", "/api/status", key="local", timeout=10)
            else:
                status[port] = {"error": "端口未启动"}
        comfy = _http(8006, "GET", "/api/comfyui", key="local", timeout=10) if states[8006]["ok"] else {"error": "8006 未启动"}
        return _text({"ports": status, "comfyui": comfy, "cloud_key_present": bool(_cloud_key())})

    if name == "stop_services":
        stopped = []
        for port, proc in list(_children.items()):
            if proc.poll() is None:
                try:
                    proc.terminate()
                    stopped.append(port)
                except Exception:
                    pass
        _children.clear()
        return _text({"stopped": stopped, "note": "只停止本 MCP 启动的端口"})

    if name == "set_video_mode":
        ensure_services()
        result = _http(8000, "POST", "/api/video-mode", {"mode": args["mode"]}, key="local", timeout=15)
        return _text(result, is_error=not result.get("ok", False))

    if name == "set_upscale":
        ensure_services()
        params = {}
        if "sr" in args:
            params["sr"] = bool(args["sr"])
        if "interp" in args:
            params["interp"] = bool(args["interp"])
        payload = {"mode": args["mode"]}
        if params:
            payload["params"] = params
        result = _http(8000, "POST", "/api/local-upscale", payload, key="local", timeout=15)
        return _text(result, is_error=not result.get("ok", False))

    if name == "submit_video":
        ensure_services()
        cloud = args.get("cloud", True)
        key = _key_for(cloud)
        port = 8000 if cloud else 8006
        content = [{"type": "text", "text": args["prompt"]}]
        for url in args.get("images") or []:
            content.append({"type": "image_url", "image_url": {"url": url}})
        for url in args.get("audios") or []:
            content.append({"type": "audio_url", "audio_url": {"url": url}})
        body = {
            "content": content,
            "ratio": args.get("ratio", "16:9"),
            "duration": args.get("duration", 5),
        }
        if args.get("resolution"):
            body["resolution"] = args["resolution"]
        if args.get("megapixels"):
            body["megapixels"] = args["megapixels"]
        result = _http(port, "POST", "/api/v3/contents/generations/tasks", body, key=key, timeout=60)
        return _text({"port": port, "result": result}, is_error="error" in result)

    if name == "get_video_task":
        cloud = args.get("cloud", True)
        port = 8000 if cloud else 8006
        result = _http(port, "GET", "/api/v3/contents/generations/tasks/%s" % args["task_id"], key=_key_for(cloud), timeout=20)
        return _text(result, is_error="error" in result)

    if name == "wait_video":
        cloud = args.get("cloud", True)
        port = 8000 if cloud else 8006
        key = _key_for(cloud)
        deadline = time.time() + max(10, min(float(args.get("timeout_s", 600)), 7200))
        last = {}
        while time.time() < deadline:
            last = _http(port, "GET", "/api/v3/contents/generations/tasks/%s" % args["task_id"], key=key, timeout=20)
            state = str(last.get("status") or "").lower()
            if state in ("succeeded", "failed"):
                return _text(last, is_error=(state == "failed"))
            time.sleep(3)
        return _text({"status": "timeout", "last": last}, is_error=True)

    if name == "generate_image":
        ensure_services()
        cloud = args.get("cloud", True)
        key = _key_for(cloud)
        port = 8002 if cloud else 8004
        images = args.get("images") or []
        path = "/v1/images/edits" if images else "/v1/images/generations"
        body = {"prompt": args["prompt"]}
        if images:
            body["image"] = images
        if args.get("size"):
            body["size"] = args["size"]
        if args.get("resolution"):
            body["resolution"] = args["resolution"]
        result = _http(port, "POST", path, body, key=key, timeout=900)
        return _text({"port": port, "result": result}, is_error="error" in result)

    raise KeyError("未知工具: %s" % name)


def handle(msg):
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0", "id": msg_id,
            "result": {
                "protocolVersion": params.get("protocolVersion") or "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            result = call_tool(name, args)
        except Exception as exc:
            result = _text("%s: %s" % (type(exc).__name__, exc), is_error=True)
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}
    if msg_id is None:
        return None
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": "Method not found: %s" % method}}


def main():
    _log("启动，项目根目录: %s" % ROOT)
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            _log("忽略非法 JSON: %s" % exc)
            continue
        try:
            resp = handle(msg)
        except Exception as exc:
            _log("处理失败: %s" % exc)
            if msg.get("id") is not None:
                resp = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32603, "message": str(exc)}}
            else:
                resp = None
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
