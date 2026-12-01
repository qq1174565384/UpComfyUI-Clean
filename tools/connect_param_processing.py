# -*- coding: utf-8 -*-
"""把所有端口的参数处理接上：建流水线 -> 绑定端口 -> 打开正式执行。

用法：
    python tools/connect_param_processing.py --dry-run   # 只看计划
    python tools/connect_param_processing.py             # 写入配置
"""

import json
import shutil
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8010/api/v2"
APPLY = "--apply" in sys.argv or "--dry-run" not in sys.argv


def call(path, body=None):
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def rules(video, image_ports=False):
    items = [
        {"slot": "prompt", "enabled": True, "ops": [
            {"op": "trim", "enabled": True, "params": {}},
        ]},
        {"slot": "reference_images", "enabled": True, "ops": [
            {"op": "limit", "enabled": True, "params": {"max": 9}},
        ]},
    ]
    if video:
        items.insert(1, {"slot": "ratio", "enabled": True, "ops": [
            {"op": "default", "enabled": True, "params": {"value": "16:9"}},
        ]})
        items.append({"slot": "duration", "enabled": True, "ops": [
            {"op": "clamp", "enabled": True, "params": {"min": 1, "max": 30}},
            {"op": "default", "enabled": True, "params": {"value": 5}},
        ]})
    return items


def build_pipeline(pid, name, desc, video, backend):
    steps = [
        {"id": "ingest", "name": "入参解析", "type": "ingest.request",
         "kind": "adapter", "enabled": True, "when": {}, "on_error": "abort",
         "params": {}},
        {"id": "param-rules", "name": "参数处理", "type": "process.param_rules",
         "kind": "processor", "enabled": True, "when": {}, "on_error": "fallback",
         "params": {"rules": rules(video)}},
        {"id": "model", "name": "选择模型", "type": "route.model",
         "kind": "adapter", "enabled": True, "when": {}, "on_error": "fallback",
         "params": {}},
    ]
    if backend == "cloud":
        steps.append({"id": "cloud", "name": "云端参数构建", "type": "emit.cloud_nodes",
                      "kind": "adapter", "enabled": True, "when": {},
                      "on_error": "abort", "params": {}})
    elif backend == "local":
        steps.append({"id": "comfy", "name": "本地工作流构建",
                      "type": "emit.comfy_workflow", "kind": "adapter",
                      "enabled": True, "when": {}, "on_error": "abort",
                      "params": {}})
    return {"id": pid, "name": name, "description": desc, "builtin": False,
            "steps": steps}


PIPELINES = [
    build_pipeline("video_cloud_v1", "参数处理 · 云端",
                   "云端视频端口共用：提示词去空白、比例默认、时长钳制、参考图上限",
                   True, "cloud"),
    build_pipeline("video_local_v1", "参数处理 · 本地",
                   "本地 ComfyUI 视频端口共用：提示词去空白、比例默认、时长钳制、参考图上限",
                   True, "local"),
    build_pipeline("video_cli_v1", "参数处理 · CLI",
                   "Updream CLI 视频端口共用：提示词去空白、比例默认、时长钳制",
                   True, None),
    build_pipeline("image_cloud_v1", "图像处理 · 云端",
                   "云端图片端口共用：提示词去空白、参考图上限",
                   False, "cloud"),
    build_pipeline("image_local_v1", "图像处理 · 本地",
                   "本地 ComfyUI 图片端口共用：提示词去空白、参考图上限",
                   False, "local"),
]

PIPELINE_BY_BACKEND = {
    ("video", "cloud"): "video_cloud_v1",
    ("video", "local"): "video_local_v1",
    ("video", "cli"): "video_cli_v1",
    ("image", "cloud"): "image_cloud_v1",
    ("image", "local"): "image_local_v1",
    ("image", "cli"): "image_local_v1",
}


def port_backend(port):
    backends = port.get("backends") or {}
    if backends.get("cloud"):
        return "cloud"
    if backends.get("cli"):
        return "cli"
    return "local"


def main():
    ports = call("/ports")["ports"]
    plan = []
    for port in ports:
        media = "image" if port.get("type") == "image" else "video"
        backend = port_backend(port)
        pipeline_id = PIPELINE_BY_BACKEND[(media, backend)]
        plan.append((str(port["id"]), port.get("label") or "", media, backend, pipeline_id))

    print("端口 -> 流水线：")
    for row in plan:
        print("  %-5s %-46s %-5s %-5s -> %s" % row)

    if not APPLY:
        print("\n[dry-run] 未写入；去掉 --dry-run 或加 --apply 执行")
        return

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = ROOT / "backups" / ("param-processing-" + stamp)
    backup_dir.mkdir(parents=True, exist_ok=True)
    for name in ("pipelines.json", "workflows.json"):
        src = ROOT / "data" / name
        if src.exists():
            shutil.copy2(src, backup_dir / name)
    print("\n已备份到", backup_dir)

    for item in PIPELINES:
        result = call("/pipelines/save", item)
        print("  保存流水线 %-16s warnings=%s" % (item["id"], result.get("warnings")))

    for port_id, _label, _media, _backend, pipeline_id in plan:
        call("/pipelines/bind", {"port": port_id, "pipeline": pipeline_id})
    print("  已绑定 %d 个端口" % len(plan))

    runtime = call("/pipelines/runtime", {
        "mode": "active",
        "backends": ["cloud", "local"],
        "ports": [],
    })
    print("  运行时:", runtime.get("runtime"))

    data = call("/pipelines")
    print("\n校验：")
    print("  runtime =", data["runtime"])
    print("  bindings =", json.dumps(data["bindings"], ensure_ascii=False))
    for pid in [item["id"] for item in PIPELINES]:
        item = next((x for x in data["pipelines"] if x["id"] == pid), None)
        if not item:
            print("  [FAIL] 流水线缺失", pid)
            continue
        rules_step = next((s for s in item["steps"]
                           if s["type"] == "process.param_rules"), None)
        count = sum(len(rule.get("ops") or [])
                    for rule in ((rules_step or {}).get("params") or {}).get("rules") or [])
        print("  %-16s steps=%d 参数处理动作=%d" % (pid, len(item["steps"]), count))


if __name__ == "__main__":
    main()
