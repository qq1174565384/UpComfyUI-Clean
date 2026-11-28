"""首次运行初始化：选 ComfyUI 目录、Updream 客户端、LLM，并跑完整条流水线。

流程：校验目录 → 保存底座 → 保存 LLM 端点 → 跑 RTX 修复 → 扫描/导入工作流
→ 建端口并同步 Updream → 可选启动 Updream 客户端。
LLM 无法从 Updream 客户端自动获取，必须由用户填写地址、模型与 Key。
"""

import os

from . import paths, rtx_repair, schema, updream_client, workflow_sync


def _comfy_check(raw_path):
    raw_path = str(raw_path or "").strip().strip('"').strip("'") \
        or "ComfyUI_windows_portable"
    absolute = paths.resolve(raw_path)
    launcher = os.path.join(absolute, "run_nvidia_gpu.bat")
    main_py = os.path.join(absolute, "ComfyUI", "main.py")
    embedded = os.path.join(absolute, "python_embeded", "python.exe")
    checks = [
        {"name": "目录存在", "ok": os.path.isdir(absolute), "detail": absolute},
        {"name": "启动文件 / ComfyUI 目录",
         "ok": os.path.isfile(launcher) or os.path.isfile(main_py) or os.path.isfile(embedded),
         "detail": launcher if os.path.isfile(launcher) else (
             main_py if os.path.isfile(main_py) else embedded)},
    ]
    ok = all(item["ok"] for item in checks) and os.path.isdir(absolute)
    return {"ok": ok, "raw": raw_path, "absolute": absolute, "checks": checks}


def status(store):
    data = store.read()
    settings = data.get("settings") or {}
    base = data.get("base") or {}
    comfy = base.get("comfyui") or {}
    llm = base.get("llm") or {}
    check = _comfy_check(comfy.get("dir"))
    llm_ok = bool(str(llm.get("base_url") or "").strip()
                  and str(llm.get("model") or "").strip())
    ports = len(data.get("ports") or [])
    configured = bool(settings.get("setup_done")) or (
        check["ok"] and llm_ok and ports > 0)
    client = updream_client.status(settings)
    return {
        "ok": True,
        "configured": configured,
        "setup_done": bool(settings.get("setup_done")),
        "comfyui": {
            "dir": paths.relative(check["absolute"]),
            "url": comfy.get("url") or "",
            "host": comfy.get("host") or "127.0.0.1",
            "port": comfy.get("port") or 8188,
            "valid": check["ok"],
            "checks": check["checks"],
        },
        "llm": {
            "configured": llm_ok,
            "base_url": llm.get("base_url") or "",
            "model": llm.get("model") or "",
            "api_key_set": bool(llm.get("api_key")),
        },
        "updream": client,
        "ports": ports,
        "workflows": len(data.get("workflows") or []),
        "inbox": workflow_sync.INBOX_DIR,
        "need_api_dir": workflow_sync.NEED_API_DIR,
    }


def _step(key, label, status_text, detail):
    return {"key": key, "label": label, "status": status_text, "detail": detail}


def apply(store, body):
    body = body or {}
    steps = []

    check = _comfy_check(body.get("comfy_dir"))
    if not check["ok"]:
        steps.append(_step("comfyui", "ComfyUI 目录", "error",
                           "未找到有效的 ComfyUI 目录：%s" % check["absolute"]))
        return {"ok": False, "steps": steps, "status": status(store)}
    steps.append(_step("comfyui", "ComfyUI 目录", "ok", check["absolute"]))

    data = store.read()
    current = (data.get("base") or {}).get("comfyui") or {}
    host = str(body.get("comfy_host") or current.get("host") or "127.0.0.1").strip()
    try:
        port = int(body.get("comfy_port") or current.get("port") or 8188)
    except (TypeError, ValueError):
        port = 8188
    url = str(body.get("comfy_url") or "").strip() or "http://%s:%d" % (host, port)
    store.update_base("comfyui", {
        "dir": paths.relative(check["absolute"]), "host": host, "port": port, "url": url,
        "wait": current.get("wait") or 900,
    })
    steps.append(_step("base", "保存 ComfyUI 底座", "ok", url))

    llm = body.get("llm") or {}
    base_url = str(llm.get("base_url") or "").strip()
    model = str(llm.get("model") or "").strip()
    api_key = llm.get("api_key")
    if base_url:
        endpoint_id = "upcomfyui"

        def mutator(config):
            settings = config.setdefault("settings", {})
            rows = settings.setdefault("llm_endpoints", [])
            target = None
            for row in rows:
                if isinstance(row, dict) and row.get("id") == endpoint_id:
                    target = row
                    break
            if target is None:
                target = {"id": endpoint_id}
                rows.append(target)
            target["name"] = "UpComfyUI LLM"
            target["kind"] = "openai"
            target["base_url"] = base_url
            if api_key == "__CLEAR__":
                target["api_key"] = ""
            elif isinstance(api_key, str) and api_key.strip():
                target["api_key"] = api_key.strip()
            base_llm = config.setdefault("base", {}).setdefault("llm", {})
            base_llm["endpoint_id"] = endpoint_id
            base_llm["engine"] = "lmstudio"
            base_llm["base_url"] = base_url
            base_llm["timeout"] = 300
            if model:
                base_llm["model"] = model
            if api_key == "__CLEAR__":
                base_llm["api_key"] = ""
            elif isinstance(api_key, str) and api_key.strip():
                base_llm["api_key"] = api_key.strip()
            return True

        store.mutate(mutator)
        steps.append(_step("llm", "保存 LLM 配置", "ok",
                           "%s · %s" % (base_url, model or "沿用现有模型")))
    else:
        steps.append(_step("llm", "LLM 配置", "skipped",
                           "未填写 LLM 地址；可稍后在「运行状态 → LLM」补充"))

    updream_path = str(body.get("updream_path") or "").strip()
    settings_update = {
        "setup_done": True,
        "setup_completed_at": schema.now_iso(),
        "auto_scan_on_start": bool(body.get("auto_scan_on_start", True)),
    }
    # 留空表示沿用已保存的客户端路径，避免重跑初始化把之前的配置清空
    if updream_path:
        settings_update["updream_client_path"] = paths.store(updream_path)
    store.update_settings(settings_update)
    client = updream_client.status(store.read().get("settings") or {})
    if updream_path:
        steps.append(_step("updream", "Updream 客户端", "ok" if client["exe_exists"] else "warning",
                           client["exe"] or "路径不存在：%s" % updream_path))
    else:
        steps.append(_step("updream", "Updream 客户端", "skipped",
                           "未选择客户端；只影响自动启动与端口同步"))

    repair = rtx_repair.repair(store.read())
    failed = [s for s in repair.get("steps") or [] if s.get("status") == "error"]
    steps.append(_step("rtx", "RTX 超分/补帧",
                       "error" if failed else "ok",
                       "；".join(s.get("detail") or "" for s in (failed or repair.get("steps") or []))
                       or repair.get("package", "")))

    scan_result = None
    if body.get("auto_import", True):
        scan_result = workflow_sync.scan(
            import_new=True,
            bind_ports=bool(body.get("auto_bind", True)),
            sync_updream=bool(body.get("sync_updream", True)),
            start_ports=bool(body.get("start_ports", True)),
            source="setup")
        steps.append(_step(
            "workflows", "扫描并导入工作流",
            "error" if scan_result.get("failed") else "ok",
            "扫描 %d 个，导入 %d 个，跳过 %d 个，待导出 %d 个" % (
                scan_result.get("scanned", 0),
                len(scan_result.get("imported") or []),
                len(scan_result.get("skipped") or []),
                len(scan_result.get("failed") or []))))
        if scan_result.get("failed"):
            steps.append(_step(
                "need_api", "需要手动导出 API",
                "warning",
                "转换失败的工作流已放到 %s；请把 ComfyUI「导出（API）」的 JSON 放进 %s" % (
                    workflow_sync.NEED_API_DIR, workflow_sync.INBOX_DIR)))
    else:
        steps.append(_step("workflows", "扫描并导入工作流", "skipped", "已关闭自动导入"))

    launch = None
    if body.get("launch_updream"):
        launch = updream_client.launch(store.read().get("settings") or {}, updream_path)
        steps.append(_step("client", "启动 Updream 客户端",
                           "ok" if launch.get("ok") else "warning",
                           launch.get("exe") or launch.get("error") or ""))

    ok = all(step["status"] != "error" for step in steps)
    return {"ok": ok, "steps": steps, "scan": scan_result, "launch": launch,
            "status": status(store)}