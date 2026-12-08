"""ComfyUI 工作流一键修复：检查工作流文件、模型与自定义节点，自动下载/部署。"""

import copy
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

from . import paths, workflow_import, workflow_repo

# ComfyUI Manager 的模型/节点清单（jsDelivr 优先，GitHub 代理兜底）
MODEL_LIST_URLS = (
    "https://cdn.jsdelivr.net/gh/ltdrdata/ComfyUI-Manager@main/model-list.json",
    "https://ghproxy.net/https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main/model-list.json",
)
NODE_MAP_URLS = (
    "https://cdn.jsdelivr.net/gh/ltdrdata/ComfyUI-Manager@main/extension-node-map.json",
    "https://ghproxy.net/https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main/extension-node-map.json",
)
MANAGER_MODEL_CACHE = os.path.join(paths.CACHE_DIR, "comfy_manager_model_list.json")
MANAGER_NODE_CACHE = os.path.join(paths.CACHE_DIR, "comfy_manager_node_map.json")
MODEL_SOURCES_FILE = os.path.join(paths.DATA_DIR, "model_sources.json")

# 常见模型输入 → (下载目录, 本地查找目录)
MODEL_INPUTS = {
    "ckpt_name": ("checkpoints", ("checkpoints",)),
    "unet_name": ("diffusion_models", ("diffusion_models", "unet")),
    "model_name": ("diffusion_models", ("diffusion_models", "unet", "checkpoints")),
    "vae_name": ("vae", ("vae",)),
    "clip_name": ("text_encoders", ("text_encoders", "clip")),
    "clip_name1": ("text_encoders", ("text_encoders", "clip")),
    "clip_name2": ("text_encoders", ("text_encoders", "clip")),
    "lora_name": ("loras", ("loras",)),
    "control_net_name": ("controlnet", ("controlnet", "t2i_adapter")),
    "upscale_model_name": ("upscale_models", ("upscale_models",)),
    "style_model_name": ("style_models", ("style_models",)),
    "clip_vision_name": ("clip_vision", ("clip_vision",)),
    "gligen_name": ("gligen", ("gligen",)),
    "hypernetwork_name": ("hypernetworks", ("hypernetworks",)),
}

_JOB_LOCK = threading.Lock()
_JOBS = {}
_ACTIVE_JOB_ID = ""
_CACHE_LOCK = threading.Lock()


def _creation_flags():
    return 0x08000000 if os.name == "nt" else 0


def _comfy_paths(data):
    comfy = ((data or {}).get("base") or {}).get("comfyui") or {}
    portable = paths.resolve(comfy.get("dir") or "ComfyUI_windows_portable")
    root = os.path.join(portable, "ComfyUI")
    return {
        "portable": portable,
        "root": root,
        "url": str(comfy.get("url") or "http://127.0.0.1:8188").strip().rstrip("/"),
        "python": os.path.join(portable, "python_embeded", "python.exe"),
        "custom_nodes": os.path.join(root, "custom_nodes"),
        "models": os.path.join(root, "models"),
    }


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _download_json(urls, cache_path, timeout=90):
    cached = _read_json(cache_path)
    if isinstance(cached, dict) and cached:
        return cached
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    for url in urls:
        tmp = cache_path + ".tmp"
        try:
            proc = subprocess.run(
                ["curl.exe", "-sL", "--fail", "--max-time", str(timeout),
                 "--retry", "2", "-o", tmp, url],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=_creation_flags(), timeout=timeout + 20)
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0 and os.path.exists(tmp):
            data = _read_json(tmp)
            if isinstance(data, dict) and data:
                os.replace(tmp, cache_path)
                return data
        try:
            os.remove(tmp)
        except OSError:
            pass
    return {}


def _model_source_map():
    """文件名 → 下载信息；来源：data/model_sources.json。"""
    raw = _read_json(MODEL_SOURCES_FILE) or {}
    models = raw.get("models") if isinstance(raw.get("models"), dict) else raw
    result = {}
    for name, value in (models or {}).items():
        key = os.path.basename(str(name)).lower()
        if isinstance(value, str):
            result[key] = {"url": value, "directory": ""}
        elif isinstance(value, dict) and value.get("url"):
            result[key] = {"url": str(value["url"]),
                           "directory": str(value.get("directory") or "")}
    return result


def _manager_model_map():
    raw = _download_json(MODEL_LIST_URLS, MANAGER_MODEL_CACHE)
    result = {}
    for item in raw.get("models") or []:
        if not isinstance(item, dict):
            continue
        filename = os.path.basename(str(item.get("filename") or "")).lower()
        url = str(item.get("url") or "")
        if not filename or not url:
            continue
        result.setdefault(filename, {
            "url": url,
            "directory": str(item.get("save_path") or ""),
        })
    return result


def _ui_model_map(entry):
    ui_file = paths.resolve((entry or {}).get("ui_file") or "")
    if not ui_file or not os.path.isfile(ui_file):
        return {}
    raw = _read_json(ui_file) or {}
    models = ((raw.get("properties") or {}).get("models") or [])
    result = {}
    for item in models:
        if not isinstance(item, dict):
            continue
        name = os.path.basename(str(item.get("name") or "")).lower()
        url = str(item.get("url") or "")
        if name and url:
            result[name] = {"url": url,
                            "directory": str(item.get("directory") or "")}
    return result


def _entry_source_map(entry):
    raw = (entry or {}).get("model_sources") or {}
    result = {}
    if isinstance(raw, dict):
        for name, value in raw.items():
            key = os.path.basename(str(name)).lower()
            if isinstance(value, str):
                result[key] = {"url": value, "directory": ""}
            elif isinstance(value, dict) and value.get("url"):
                result[key] = {"url": str(value["url"]),
                               "directory": str(value.get("directory") or "")}
    return result


def _resolve_source(filename, entry):
    key = os.path.basename(filename).lower()
    for mapping in (_entry_source_map(entry), _model_source_map(),
                    _ui_model_map(entry), _manager_model_map()):
        if key in mapping:
            return mapping[key]
    return None


def _existing_file(models_root, filename, search_dirs):
    rel = str(filename).replace("\\", "/").lstrip("/")
    if ".." in rel.split("/"):
        return ""
    for folder in search_dirs:
        candidate = os.path.join(models_root, folder, rel)
        if os.path.isfile(candidate):
            return candidate
    return ""


def _collect_models(nodes, models_root):
    refs = []
    seen = set()
    for node in (nodes or {}).values():
        inputs = node.get("inputs") or {}
        class_type = str(node.get("class_type") or "")
        for key, value in inputs.items():
            rule = MODEL_INPUTS.get(key)
            if "CLIPVision" in class_type and key in ("clip_name", "clip_name1"):
                rule = ("clip_vision", ("clip_vision",))
            if not rule or not isinstance(value, str):
                continue
            name = value.strip()
            if not name or name.lower() in ("none", "null"):
                continue
            dedupe = (name, rule[0])
            if dedupe in seen:
                continue
            seen.add(dedupe)
            existing = _existing_file(models_root, name, rule[1])
            refs.append({
                "filename": name,
                "directory": rule[0],
                "search_dirs": rule[1],
                "existing": existing,
                "node_title": node.get("title") or node.get("class_type") or "",
            })
    return refs


def _missing_node_classes(nodes, object_info):
    classes = sorted({node["class_type"] for node in (nodes or {}).values()})
    if not object_info:
        return classes, False
    return [name for name in classes if name not in object_info], True


def _node_repo_map():
    raw = _download_json(NODE_MAP_URLS, MANAGER_NODE_CACHE)
    result = {}
    for repo, value in (raw or {}).items():
        repo = str(repo)
        if not repo.startswith("https://github.com/"):
            continue
        classes = value[0] if isinstance(value, list) and value else None
        if not isinstance(classes, list):
            continue
        for cls in classes:
            result.setdefault(str(cls), []).append(repo)
    return result


def _mirror_url(url):
    url = str(url or "")
    if url.startswith("https://huggingface.co/"):
        return "https://hf-mirror.com/" + url[len("https://huggingface.co/"):]
    return url


def _head_size(url):
    host = ""
    try:
        host = url.split("//", 1)[1].split("/", 1)[0].lower()
    except IndexError:
        return 0
    if host not in ("hf-mirror.com", "huggingface.co",
                    "cdn-lfs.huggingface.co", "cas-bridge.xethub.hf.co"):
        return 0
    try:
        proc = subprocess.run(
            ["curl.exe", "-sIL", "--max-time", "12", url],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=_creation_flags(), timeout=16)
    except (OSError, subprocess.SubprocessError):
        return 0
    matches = re.findall(r"(?im)^content-length:\s*(\d+)",
                         proc.stdout.decode("utf-8", "replace"))
    return int(matches[-1]) if matches else 0


def _human_size(num):
    num = float(num or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            return ("%.1f %s" % (num, unit)) if unit != "B" else ("%d B" % num)
        num /= 1024.0
    return "0 B"


def _set_job(job, **fields):
    with _JOB_LOCK:
        job.update(fields)


def _add_step(job, key, label, status, detail=""):
    with _JOB_LOCK:
        job["steps"].append({
            "key": key,
            "label": label,
            "status": status,
            "detail": str(detail or ""),
        })


def _snapshot(job):
    with _JOB_LOCK:
        return copy.deepcopy(job)


def _progress(job, done, total, fraction=0.0):
    if total <= 0:
        return
    percent = int(max(0.0, min(1.0, (done + fraction) / total)) * 100)
    _set_job(job, progress=percent)


def _download_file(job, url, dest, label, done, total):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    candidates = [_mirror_url(url)]
    if candidates[0] != url:
        candidates.append(url)
    last_error = ""
    for candidate in candidates:
        total_bytes = _head_size(candidate)
        if total_bytes > 0 and os.path.exists(part) \
                and os.path.getsize(part) == total_bytes:
            os.replace(part, dest)
            _touch_dir(os.path.dirname(dest))
            return total_bytes
        cmd = ["curl.exe", "-sL", "--fail", "--retry", "5", "--retry-all-errors",
               "--retry-delay", "3", "--connect-timeout", "30",
               "--speed-limit", "1024", "--speed-time", "120",
               "-o", part, candidate]
        if os.path.exists(part) and os.path.getsize(part) > 0:
            cmd[cmd.index("-o"):cmd.index("-o")] = ["-C", "-"]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE,
                                    creationflags=_creation_flags())
        except OSError as exc:
            last_error = str(exc)
            continue
        while proc.poll() is None:
            size = os.path.getsize(part) if os.path.exists(part) else 0
            if total_bytes > 0:
                detail = "下载中 %s / %s（%d%%）" % (
                    _human_size(size), _human_size(total_bytes),
                    int(min(1.0, size / total_bytes) * 100))
                fraction = min(1.0, size / total_bytes)
            else:
                detail = "下载中 %s" % _human_size(size)
                fraction = 0.05
            _set_job(job, current="%s：%s" % (label, detail))
            _progress(job, done, total, fraction)
            time.sleep(2)
        size = os.path.getsize(part) if os.path.exists(part) else 0
        if proc.returncode == 0 and size > 0:
            os.replace(part, dest)
            _touch_dir(os.path.dirname(dest))
            return size
        last_error = "curl 退出码 %s" % proc.returncode
    raise RuntimeError(last_error or "下载失败")


def _touch_dir(path):
    try:
        os.utime(path, None)
    except OSError:
        pass


def _install_repo(repo, custom_nodes, python_exe):
    name = repo.rstrip("/").split("/")[-1]
    if name.endswith(".git"):
        name = name[:-4]
    target = os.path.join(custom_nodes, name)
    if os.path.isdir(target):
        return target, "已存在"
    os.makedirs(custom_nodes, exist_ok=True)
    try:
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--recursive", repo, target],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=_creation_flags(), timeout=900)
    except (OSError, subprocess.SubprocessError) as exc:
        return "", "git clone 失败：%s" % exc
    if proc.returncode != 0:
        message = proc.stderr.decode("utf-8", "replace")[-300:]
        return "", "git clone 失败：%s" % message
    req = os.path.join(target, "requirements.txt")
    if os.path.isfile(req):
        try:
            subprocess.run(
                [python_exe, "-m", "pip", "install", "-r", req],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=_creation_flags(), timeout=1200)
        except (OSError, subprocess.SubprocessError):
            pass
    return target, "已安装"


def _run_job(job, data, entry):
    comfy = _comfy_paths(data)
    steps = job["steps"]
    error_count = 0
    done = 0
    total = 4

    def finish():
        with _JOB_LOCK:
            job["finished"] = time.time()
            job["current"] = ""
            job["status"] = "done"
            job["ok"] = not any(s.get("status") in ("error", "missing")
                                for s in job["steps"])
            job["progress"] = 100

    try:
        workflow_file = paths.resolve(entry.get("workflow_file") or "")
        if workflow_file and os.path.isfile(workflow_file):
            _add_step(job, "workflow_file", "工作流文件", "ok",
                      paths.relative(workflow_file))
        else:
            _add_step(job, "workflow_file", "工作流文件", "error",
                      "找不到 %s" % (entry.get("workflow_file") or "（未配置）"))
            error_count += 1
            finish()
            return
        done += 1
        _progress(job, done, total)

        raw = _read_json(workflow_file)
        nodes, parse_error = workflow_import.normalize_nodes(raw)
        if parse_error or not nodes:
            detail = (parse_error or {}).get("message") if isinstance(parse_error, dict) else "工作流不是 API 格式"
            _add_step(job, "workflow_parse", "解析工作流", "error", detail)
            error_count += 1
            finish()
            return
        _add_step(job, "workflow_parse", "解析工作流", "ok",
                  "共 %d 个节点" % len(nodes))
        done += 1
        _progress(job, done, total)

        object_info, info_error = workflow_import.fetch_object_info(comfy["url"])
        if object_info:
            _add_step(job, "comfy", "ComfyUI 连接", "ok",
                      "%s，已加载 %d 个节点类" % (comfy["url"], len(object_info)))
        else:
            _add_step(job, "comfy", "ComfyUI 连接", "warn",
                      "未连接 %s，跳过节点检查（模型仍会修复）" % comfy["url"])
        done += 1

        model_refs = _collect_models(nodes, comfy["models"])
        missing_models = [item for item in model_refs if not item["existing"]]
        missing_classes, node_check = _missing_node_classes(nodes, object_info)
        total = 4 + len(missing_models) + len(missing_classes)
        _progress(job, done, total)

        if not missing_models:
            _add_step(job, "models", "模型检查", "ok",
                      "引用的 %d 个模型文件均在位" % len(model_refs))
            done += 1
            _progress(job, done, total)
        else:
            names = "、".join(item["filename"] for item in missing_models[:6])
            if len(missing_models) > 6:
                names += " 等 %d 个" % len(missing_models)
            _add_step(job, "models", "模型检查", "missing",
                      "缺失 %d 个：%s" % (len(missing_models), names))
            done += 1
            _progress(job, done, total)
            for item in missing_models:
                source = _resolve_source(item["filename"], entry)
                label = "模型 %s" % os.path.basename(item["filename"])
                rel = str(item["filename"]).replace("\\", "/").lstrip("/")
                folder = item["directory"] or "checkpoints"
                dest = os.path.join(comfy["models"], folder, rel)
                if ".." in rel.split("/") or not paths.is_inside(dest, comfy["models"]):
                    _add_step(job, "model:" + item["filename"], label, "error",
                              "非法模型路径：%s" % item["filename"])
                    error_count += 1
                    done += 1
                    _progress(job, done, total)
                    continue
                if not source:
                    _add_step(job, "model:" + item["filename"], label, "missing",
                              "未找到下载源；可在 data/model_sources.json 中补充文件名与 URL")
                    done += 1
                    _progress(job, done, total)
                    continue
                if source.get("directory") and not item["directory"]:
                    dest = os.path.join(comfy["models"], source["directory"], rel)
                try:
                    size = _download_file(job, source["url"], dest, label,
                                          done, total)
                    _add_step(job, "model:" + item["filename"], label, "deployed",
                              "%s → %s" % (_human_size(size),
                                           paths.relative(dest)))
                except Exception as exc:  # noqa: BLE001
                    _add_step(job, "model:" + item["filename"], label, "error",
                              str(exc))
                    error_count += 1
                done += 1
                _progress(job, done, total)

        if node_check and missing_classes:
            repos = _node_repo_map()
            installed_repos = set()
            _add_step(job, "nodes", "节点检查", "missing",
                      "缺少 %d 个节点类：%s" % (len(missing_classes),
                                                "、".join(missing_classes[:8])))
            for cls in missing_classes:
                candidates = repos.get(cls) or []
                if not candidates:
                    _add_step(job, "node:" + cls, "节点 %s" % cls, "missing",
                              "未找到可自动安装的仓库，需手动安装")
                elif candidates[0] in installed_repos:
                    _add_step(job, "node:" + cls, "节点 %s" % cls, "installed",
                              "仓库已安装，重启 ComfyUI 后生效")
                else:
                    repo = candidates[0]
                    _set_job(job, current="安装节点 %s" % cls)
                    target, detail = _install_repo(
                        repo, comfy["custom_nodes"], comfy["python"])
                    if target:
                        installed_repos.add(repo)
                        _add_step(job, "node:" + cls, "节点 %s" % cls, "installed",
                                  "%s；%s（需重启 ComfyUI 后生效）" % (repo, detail))
                    else:
                        _add_step(job, "node:" + cls, "节点 %s" % cls, "error",
                                  "%s；%s" % (repo, detail))
                        error_count += 1
                done += 1
                _progress(job, done, total)
        elif node_check:
            _add_step(job, "nodes", "节点检查", "ok",
                      "工作流所需的 %d 个节点类均已安装" % len({n["class_type"] for n in nodes.values()}))
        else:
            _add_step(job, "nodes", "节点检查", "warn",
                      "ComfyUI 未连接，无法检查自定义节点")

        _set_job(job, current="复核模型文件")
        remaining = [item for item in _collect_models(nodes, comfy["models"])
                     if not item["existing"]]
        if remaining:
            _add_step(job, "verify", "复核模型", "error",
                      "仍有 %d 个模型缺失：%s" % (
                          len(remaining),
                          "、".join(item["filename"] for item in remaining[:6])))
            error_count += 1
        else:
            _add_step(job, "verify", "复核模型", "ok", "所有模型文件均已就位")

        if _needs_restart(job):
            _add_step(job, "restart", "重启提示", "warn",
                      "已安装新节点，需重启 ComfyUI 后节点才会加载")
        elif error_count:
            _add_step(job, "restart", "处理提示", "warn",
                      "请按上方失败项处理后重新点击修复")
        finish()
    except Exception as exc:  # noqa: BLE001
        _add_step(job, "fatal", "修复任务异常", "error", str(exc))
        _set_job(job, finished=time.time(), status="done", ok=False,
                 current="", progress=100)


def _needs_restart(job):
    return any(step.get("status") == "installed" and "重启" in step.get("detail", "")
               for step in job.get("steps") or [])


def start_repair(data, workflow_id):
    entry = workflow_repo.find(data, workflow_id)
    if not entry:
        return {"ok": False, "error": "工作流不存在"}
    if entry.get("backend") != "comfyui":
        return {"ok": False, "error": "只有本地 ComfyUI 工作流支持自动修复"}
    global _ACTIVE_JOB_ID
    with _JOB_LOCK:
        active = _JOBS.get(_ACTIVE_JOB_ID)
        if active and active.get("status") == "running":
            return {"ok": False, "error": "已有修复任务在进行中",
                    "job_id": _ACTIVE_JOB_ID}
        job_id = uuid.uuid4().hex[:12]
        job = {
            "id": job_id,
            "workflow_id": workflow_id,
            "workflow_name": entry.get("name") or workflow_id,
            "status": "running",
            "ok": False,
            "progress": 0,
            "current": "准备检查",
            "steps": [],
            "started": time.time(),
            "finished": 0.0,
        }
        _JOBS[job_id] = job
        _ACTIVE_JOB_ID = job_id
        for old_id in list(_JOBS.keys())[:-10]:
            if old_id != job_id:
                _JOBS.pop(old_id, None)
    thread = threading.Thread(target=_run_job, args=(job, data, entry), daemon=True)
    thread.start()
    return {"ok": True, "job_id": job_id, "job": _snapshot(job)}


def job_status(job_id=""):
    with _JOB_LOCK:
        target = job_id or _ACTIVE_JOB_ID
        job = _JOBS.get(target)
        if not job:
            return {"ok": False, "error": "修复任务不存在或已结束"}
        return {"ok": True, "job": copy.deepcopy(job)}
