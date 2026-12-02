"""UPdream 控制台 / 端口 / ComfyUI 冒烟测试。

用法（在项目根目录）：
    python smoke_test.py             # 测试已在运行的服务
    python smoke_test.py --wait 60   # 先等待服务就绪，最多 60 秒

覆盖范围：
- 8010 控制台只读接口（状态、工作流、端口、模板、设置、诊断、控制台日志）
- 备份导出分类过滤
- 工作流导入分析（不发布）
- RTX 修复（幂等）
- 端口代理与 ComfyUI 连通性
- 关键错误路径
结果同时写入 smoke_report.json。
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8010/api/v2"
ROOT = os.path.dirname(os.path.abspath(__file__))
REPORT_PATH = os.path.join(ROOT, "smoke_report.json")
results = []
warnings = []


def api(path, method="GET", body=None, timeout=20):
    url = BASE + path
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = {"raw": text}
        return exc.code, payload


def fetch(url, timeout=5):
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read()


def check(name, ok, detail="", warn=False):
    if warn:
        warnings.append({"name": name, "detail": str(detail)[:300]})
        print("[WARN] %s - %s" % (name, str(detail)[:160]))
        return
    results.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("[PASS] " if ok else "[FAIL] ") + name + ((" - " + str(detail)[:160]) if not ok else ""))


def wait_ready(timeout):
    deadline = time.time() + max(0, timeout)
    while True:
        try:
            status, body = api("/health", timeout=3)
            if status == 200 and body.get("ok"):
                return True
        except Exception:
            pass
        if time.time() >= deadline:
            return False
        time.sleep(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", type=int, default=0)
    ap.add_argument("--writes", action="store_true", help="额外执行备份导入跳过模式的写测试")
    args = ap.parse_args()
    started = time.time()

    if args.wait:
        ready = wait_ready(args.wait)
        check("8010 控制台就绪", ready, "等待 %s 秒仍未响应" % args.wait)
        if not ready:
            return report(started)

    # ---------- 控制台只读接口 ----------
    status, health = api("/health")
    check("GET /health", status == 200 and health.get("ok") is True, health)
    status, overview = api("/overview")
    check("GET /overview", status == 200 and isinstance(overview, dict), status)
    status, config = api("/config")
    ok = status == 200 and isinstance(config.get("workflow_count"), int) and isinstance(config.get("ports"), list)
    check("GET /config 含 workflow_count/ports", ok, status)
    status, diag = api("/diagnostics", timeout=30)
    ok = status == 200 and isinstance(diag.get("comfyui"), dict) and isinstance(diag.get("llm"), dict)
    check("GET /diagnostics 结构完整", ok, status)
    issues = ((diag.get("config") or {}).get("issues") or [])
    errors = [row for row in issues if row.get("level") == "error"]
    check("诊断配置无 error", not errors, [row.get("code") for row in errors])

    # ---------- 工作流 ----------
    status, wf_resp = api("/workflows")
    workflows = wf_resp.get("workflows") if isinstance(wf_resp, dict) else None
    if workflows is None and isinstance(wf_resp, list):
        workflows = wf_resp
    check("GET /workflows 返回列表", status == 200 and isinstance(workflows, list) and bool(workflows), status)
    if workflows:
        first = workflows[0]
        wf_id = first.get("id") or first.get("workflow_id")
        status, detail = api("/workflows/" + urllib.parse.quote(str(wf_id)))
        check("GET /workflows/<id> 详情", status == 200 and isinstance(detail, dict), status)
    status, _ = api("/workflows/__missing__")
    check("未知工作流返回 404", status == 404, status)
    status, export_one = api("/export/workflow/" + urllib.parse.quote(str(wf_id)) if workflows else "/export/workflow/x")
    check("GET /export/workflow/<id>", status == 200 and isinstance(export_one, dict), status)

    # ---------- 端口 ----------
    status, ports_resp = api("/ports")
    ports = ports_resp.get("ports") if isinstance(ports_resp, dict) else None
    check("GET /ports 返回端口列表", status == 200 and isinstance(ports, list) and bool(ports), status)
    port_ids = [str(p.get("id")) for p in ports or [] if p.get("enabled", True)]
    status, pstatus = api("/ports/status", timeout=30)
    rows = pstatus.get("ports") if isinstance(pstatus, dict) else None
    check("GET /ports/status 返回状态", status == 200 and isinstance(rows, list), status)
    rows = rows or []
    offline = [row.get("id") for row in rows if not row.get("online")]
    check("全部启用端口在线", bool(rows) and not offline, "未监听：%s" % ",".join(str(x) for x in offline))

    # ---------- 模板 / 设置 / LLM / CLI ----------
    status, tpl = api("/templates")
    templates = tpl.get("templates") if isinstance(tpl, dict) else {}
    ok = status == 200 and isinstance(templates, dict) and all(k in templates for k in ("prompt", "upscale", "interp", "long_video"))
    check("GET /templates 四类模板齐全", ok, status)
    status, settings = api("/settings")
    check("GET /settings", status == 200 and isinstance(settings, dict) and bool(settings), status)
    status, endpoints = api("/llm/endpoints")
    check("GET /llm/endpoints", status == 200 and isinstance(endpoints, (dict, list)) and bool(endpoints), status)
    status, cli = api("/cli/models")
    check("GET /cli/models", status == 200 and isinstance(cli, (dict, list)), status)
    status, manifests = api("/migrate/manifests")
    check("GET /migrate/manifests", status == 200 and isinstance(manifests, (dict, list)), status)

    # ---------- 控制台日志 ----------
    status, index = api("/console")
    targets = index.get("targets") if isinstance(index, dict) else None
    keys = {t.get("key") for t in targets or []}
    expected = {"comfy", "proxy"} | set(port_ids)
    ok = status == 200 and expected.issubset(keys)
    check("GET /console 目标齐全", ok, "缺少：%s" % ",".join(sorted(expected - keys)))
    status, proxy_log = api("/console/log?target=proxy&lines=20")
    check("读取代理日志", status == 200 and isinstance(proxy_log.get("text"), str), status)
    status, comfy_log = api("/console/log?target=comfy&lines=20")
    if status == 200 and comfy_log.get("exists"):
        check("读取 ComfyUI 日志", bool(comfy_log.get("text")), "日志文件为空")
    else:
        check("读取 ComfyUI 日志", False, "暂无 comfyui.log（可能由外部启动）", warn=True)
    status, _ = api("/console/log?target=__missing__&lines=10")
    check("未知控制台返回错误", status >= 400, status)

    # ---------- 备份导出 ----------
    status, bundle_wf = api("/export/bundle?include=workflows")
    ok = status == 200 and "workflows" in bundle_wf and "registry" in bundle_wf and "ports" not in bundle_wf
    check("导出仅工作流", ok, status)
    status, bundle_ports = api("/export/bundle?include=ports")
    ok = status == 200 and "ports" in bundle_ports and "workflows" not in bundle_ports
    check("导出仅端口", ok, status)
    status, bundle_all = api("/export/bundle")
    ok = status == 200 and all(k in bundle_all for k in ("workflows", "ports", "templates", "cli"))
    check("导出全部分类", ok, status)

    # ---------- 导入分析（不发布） ----------
    sample = os.path.join(ROOT, "workflows", "library", "comfyui", "h3_standard_v2.json")
    with open(sample, encoding="utf-8") as fp:
        sample_wf = json.load(fp)
    status, analyze = api("/import/analyze", "POST", {
        "workflow": sample_wf, "source": "comfyui", "use_llm": False,
    }, timeout=60)
    report_data = analyze.get("report") if isinstance(analyze, dict) else None
    ok = status == 200 and isinstance(report_data, dict) and bool(report_data)
    check("工作流导入分析（视频）", ok, status)
    status, bad = api("/import/analyze", "POST", {"workflow": "{bad json"}, timeout=20)
    check("坏 JSON 返回 400", status == 400, status)

    # ---------- 备份导入（可选写测试，默认跳过） ----------
    if args.writes:
        cfg_path = os.path.join(ROOT, "workflows.json")
        with open(cfg_path, "rb") as fp:
            before = fp.read()
        status, bundle_all2 = api("/export/bundle", timeout=60)
        check("导出完整备份用于导入测试", status == 200 and "workflows" in bundle_all2, status)
        status, res = api("/import/bundle", "POST",
                          {"bundle": bundle_all2, "overwrite": False}, timeout=180)
        imported = (res.get("imported") or {}) if isinstance(res, dict) else {}
        ok = status == 200 and res.get("ok") is True and imported.get("skipped", 0) >= 1
        check("同 ID 跳过导入", ok, imported)
        with open(cfg_path, "rb") as fp:
            after = fp.read()
        check("跳过模式不修改配置", before == after, "workflows.json 内容发生变化")
        status, _ = api("/import/bundle", "POST", {"bundle": "x"}, timeout=20)
        check("坏备份返回 400", status == 400, status)

    # ---------- RTX 修复 ----------
    status, repair = api("/repair/rtx", "POST", {}, timeout=60)
    steps = repair.get("steps") if isinstance(repair, dict) else None
    check("POST /repair/rtx 修复检查", status == 200 and repair.get("ok") is not False and isinstance(steps, list), status)

    # ---------- 端口代理 / ComfyUI ----------
    for pid in port_ids:
        try:
            code, raw = fetch("http://127.0.0.1:%s/api/status" % pid, timeout=5)
            data = json.loads(raw.decode("utf-8"))
            ok = code == 200 and isinstance(data, dict)
        except Exception as exc:
            ok = False
            data = str(exc)
        check("端口 %s /api/status" % pid, ok, data)
    try:
        code, raw = fetch("http://127.0.0.1:8188/system_stats", timeout=8)
        stats = json.loads(raw.decode("utf-8"))
        ok = code == 200 and isinstance(stats, dict)
    except Exception as exc:
        ok = False
        stats = exc
    if ok:
        check("ComfyUI /system_stats", True, "")
    else:
        check("ComfyUI /system_stats", False, "ComfyUI 尚未就绪：%s" % stats, warn=True)

    # ---------- 静态资源 ----------
    try:
        code, raw = fetch("http://127.0.0.1:8010/", timeout=5)
        ok = code == 200 and b"<html" in raw.lower()
    except Exception as exc:
        ok = False
        raw = exc
    check("控制台首页可访问", ok, "")
    try:
        code, raw = fetch("http://127.0.0.1:8010/static/app.js", timeout=5)
        ok = code == 200 and len(raw) > 10000
    except Exception as exc:
        ok = False
        raw = exc
    check("app.js 可访问", ok, "")

    return report(started)


def report(started):
    passed = sum(1 for row in results if row["ok"])
    failed = [row for row in results if not row["ok"]]
    payload = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "duration_s": round(time.time() - started, 1),
        "passed": passed,
        "failed": len(failed),
        "warnings": warnings,
        "results": results,
    }
    with open(REPORT_PATH, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=2)
    print()
    print("=" * 56)
    print("通过 %d · 失败 %d · 警告 %d · 耗时 %.1fs"
          % (passed, len(failed), len(warnings), payload["duration_s"]))
    for row in failed:
        print("  FAIL: %s -> %s" % (row["name"], row["detail"]))
    print("报告：%s" % REPORT_PATH)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
