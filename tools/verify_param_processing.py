# -*- coding: utf-8 -*-
"""校验每个端口的参数处理：能拿到处理结果、能正常构建后端参数。

用法：python tools/verify_param_processing.py
"""

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import proxy_runninghub as proxy  # noqa: E402
from updream_core import pipeline  # noqa: E402

BASE = "http://127.0.0.1:8010/api/v2"
RAW_PROMPT = "  一只橘猫在窗台上晒太阳  "

fails = []
checks = 0


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ok(name, cond, detail=""):
    global checks
    checks += 1
    if not cond:
        fails.append("%s | %s" % (name, detail))


def build_payload(port, catalog, wf, proc, images):
    backend = str((wf or {}).get("backend") or "")
    media = "image" if port.get("type") == "image" else "video"
    if backend == "runninghub":
        return proxy.rh_build_node_info_list(
            wf.get("mapping") or {}, proc["prompt"], images, [], [],
            proc["ratio"], proc["duration"], proc["megapixels"],
            proc["resolution"], wf=wf, seed=42,
            policy=proxy.get_output_policy())
    wf_file = wf.get("workflow_file") or ""
    path = Path(wf_file)
    if not path.is_absolute():
        path = ROOT / wf_file
    template = json.loads(path.read_text(encoding="utf-8"))
    return proxy.comfy_build_workflow(
        template, wf, proc["prompt"], [] if media == "image" else [],
        [], proc["ratio"], proc["duration"], proc["megapixels"],
        proc["resolution"], seed=42)


def main():
    data = get("/pipelines")
    bindings = data.get("bindings") or {}
    runtime = data.get("runtime") or {}
    print("runtime:", runtime)
    ok("运行模式为正式执行", runtime.get("mode") == "active", runtime)

    ports = get("/ports")["ports"]
    for port in ports:
        pid = str(port["id"])
        label = port.get("label") or ""
        media = "image" if port.get("type") == "image" else "video"
        bound = bindings.get(pid, "")
        ok("%s 已绑定流水线" % pid, bool(bound), "未绑定")
        if not bound:
            continue

        cat = get("/mapping/catalog?port=" + pid)
        mode = str(cat.get("mode") or "")
        wf = dict(cat.get("workflow") or {})
        wf["mapping"] = cat.get("mapping") or {}
        backend = str(wf.get("backend") or "")
        images = ["https://example.com/a.png"]

        proc = proxy.pipeline_process_request(pid, wf, {
            "prompt": RAW_PROMPT, "ratio": "16:9",
            "duration": 99 if media == "video" else None,
            "resolution": "1k" if media == "image" else "720p",
            "megapixels": None, "images": images * 3,
            "videos": [], "audios": [],
        }, label="verify-" + pid)
        ok("%s 参数处理已生效" % pid, bool(proc and proc.get("applied")),
           "bound=%s backend=%s" % (bound, backend))
        if not proc:
            continue
        ok("%s 提示词去空白" % pid, proc["prompt"] == RAW_PROMPT.strip(),
           repr(proc["prompt"]))
        if media == "video":
            ok("%s 时长钳制到 30" % pid, proc["duration"] == 30, proc["duration"])
        ok("%s 参考图上限 9" % pid, len(proc["images"]) == 3, len(proc["images"]))

        merged = proxy.pipeline_merge_transforms(wf, proc["transforms"])
        if mode == "cli":
            ok("%s CLI 端口参数处理生效" % pid, bool(proc.get("pipeline_id")), "")
            print("%-5s %-44s %-6s %-6s %s" % (
                pid, label[:40], media, "cli", bound))
            continue
        try:
            payload = build_payload(port, cat, merged, proc, images)
            built = True
            detail = ""
        except Exception as exc:  # noqa: BLE001
            built = False
            payload = None
            detail = "%s: %s" % (type(exc).__name__, exc)
        ok("%s 处理后能构建后端参数" % pid, built, detail)
        if built:
            text = json.dumps(payload, ensure_ascii=False)
            ok("%s 后端参数使用处理后的提示词" % pid,
               RAW_PROMPT.strip() in text, "未在构建结果里找到处理后的提示词")
        print("%-5s %-44s %-6s %-6s %s" % (
            pid, label[:40], media, backend or "-", bound))

    print("\n校验 %d 项，失败 %d 项" % (checks, len(fails)))
    for item in fails:
        print("  [FAIL]", item)
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
