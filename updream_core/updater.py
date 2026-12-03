"""从 GitHub 检查并更新 UpComfyUI 程序代码。

只覆盖代码与文档，不触碰本地配置、数据、运行时、ComfyUI 与模型：
- 保留：workflows.json、data/、workflows/、runtime/、ComfyUI_windows_portable/、
  日志、密钥、MCP 配置等；
- 覆盖：updream_admin、updream_core、updream_proxy、launcher、prompt_templates、
  tools、docs、repair 与根目录脚本/文档；
- 覆盖前把将被替换的文件备份到 data/updates/backup_<时间>/。
"""

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

from . import paths

REPO = "qq1174565384/UpComfyUI-Clean"
BRANCH = "main"
API_URL = "https://api.github.com/repos/%s/commits/%s" % (REPO, BRANCH)
ZIP_URLS = (
    "https://codeload.github.com/%s/zip/refs/heads/%s" % (REPO, BRANCH),
    "https://github.com/%s/archive/refs/heads/%s.zip" % (REPO, BRANCH),
)

CHECK_TTL = 600          # 服务端检查结果缓存 10 分钟，避免 GitHub API 限流
ZIP_MAX_BYTES = 120 * 1024 * 1024
KEEP_BACKUPS = 5

UPDATE_DIRS = {
    "updream_admin",
    "updream_core",
    "updream_proxy",
    "launcher",
    "prompt_templates",
    "tools",
    "docs",
    "repair",
}
ROOT_EXTS = {".py", ".bat", ".ps1", ".md", ".txt", ".json", ".html"}
SKIP_NAMES = {
    "workflows.json",
    "workflows.v1.bak.json",
    "workflow_scan_state.json",
    "prompt_cache.json",
    "smoke_report.json",
    "mcp_config.json",
    ".rh_api_key",
}
SKIP_DIR_NAMES = {
    "__pycache__",
    ".git",
    ".idea",
    ".vscode",
    "node_modules",
    "uploads",
}

UPDATES_DIR = os.path.join(paths.DATA_DIR, "updates")
STATE_FILE = os.path.join(paths.DATA_DIR, "update_state.json")
CACHE_FILE = os.path.join(paths.DATA_DIR, "update_check_cache.json")

_lock = threading.Lock()


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def local_commit():
    """当前安装记录的提交号；没有记录时返回空字符串。"""
    state = _read_json(STATE_FILE, {})
    commit = str(state.get("commit") or "")
    if not commit:
        version = _read_json(os.path.join(paths.BASE_DIR, "upcomfyui_version.json"), {})
        commit = str(version.get("commit") or "")
    return commit


def _fetch_latest():
    req = urllib.request.Request(
        API_URL,
        headers={
            "User-Agent": "UpComfyUI-Updater",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise RuntimeError("GitHub API 访问受限（可能触发限流），请稍后再试")
        raise RuntimeError("检查更新失败：GitHub 返回 HTTP %s" % exc.code)
    except urllib.error.URLError as exc:
        raise RuntimeError("无法连接 GitHub，请检查网络或代理：%s" % exc.reason)
    sha = str(data.get("sha") or "")
    if not sha:
        raise RuntimeError("检查更新失败：GitHub 返回内容异常")
    commit = data.get("commit") or {}
    committer = commit.get("committer") or {}
    message = (commit.get("message") or "").strip().splitlines()
    return {
        "sha": sha,
        "short": sha[:7],
        "message": message[0] if message else "",
        "date": committer.get("date") or "",
        "url": data.get("html_url") or "",
    }


def check(force=False):
    """返回最新提交、本地提交与是否有更新。"""
    now = int(time.time())
    cached = _read_json(CACHE_FILE, {})
    if not force and cached and now - int(cached.get("checked_at") or 0) < CHECK_TTL:
        payload = dict(cached)
        payload["cached"] = True
        return payload

    latest = _fetch_latest()
    local = local_commit()
    payload = {
        "ok": True,
        "repo": REPO,
        "branch": BRANCH,
        "latest": latest["short"],
        "latest_full": latest["sha"],
        "local": local[:7] if local else "",
        "message": latest["message"],
        "date": latest["date"],
        "url": latest["url"],
        "update_available": (not local) or local != latest["sha"],
        "checked_at": now,
        "cached": False,
    }
    _write_json(CACHE_FILE, payload)
    return payload


def _allowed(rel):
    parts = rel.replace("\\", "/").split("/")
    if not parts:
        return False
    if any(part in SKIP_DIR_NAMES for part in parts[:-1]):
        return False
    name = parts[-1]
    if name in SKIP_NAMES or name.endswith((".pyc", ".pyo")):
        return False
    if len(parts) == 1:
        return os.path.splitext(name)[1].lower() in ROOT_EXTS
    return parts[0] in UPDATE_DIRS


def _content_hash(path):
    """按内容比较，忽略 CRLF/LF 差异，避免每次更新都重写全部文件。"""
    digest = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk.replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def _download_zip(target):
    last_error = None
    for url in ZIP_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "UpComfyUI-Updater"})
            with urllib.request.urlopen(req, timeout=240) as resp, open(target, "wb") as fh:
                size = 0
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > ZIP_MAX_BYTES:
                        raise RuntimeError("更新包过大，已中止下载")
                    fh.write(chunk)
            if zipfile.is_zipfile(target):
                return
            last_error = "下载内容不是有效 ZIP"
        except RuntimeError:
            raise
        except Exception as exc:
            last_error = str(exc)
        try:
            os.remove(target)
        except OSError:
            pass
    raise RuntimeError("下载更新包失败，请检查网络或代理：%s" % (last_error or "未知错误"))


def _prune_backups():
    try:
        entries = [
            os.path.join(UPDATES_DIR, name)
            for name in os.listdir(UPDATES_DIR)
            if name.startswith("backup_")
        ]
    except OSError:
        return
    entries.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for old in entries[KEEP_BACKUPS:]:
        shutil.rmtree(old, ignore_errors=True)


def apply_update():
    """下载 main 分支并覆盖白名单内的代码文件。"""
    if not _lock.acquire(blocking=False):
        raise RuntimeError("已有更新正在进行，请稍后再试")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    work_dir = None
    zip_path = None
    try:
        latest = _fetch_latest()
        os.makedirs(UPDATES_DIR, exist_ok=True)
        work_dir = tempfile.mkdtemp(prefix="update_%s_" % stamp, dir=UPDATES_DIR)
        zip_path = os.path.join(work_dir, "clean.zip")
        _download_zip(zip_path)

        extract_dir = os.path.join(work_dir, "src")
        with zipfile.ZipFile(zip_path) as zf:
            for member in zf.infolist():
                target = os.path.abspath(os.path.join(extract_dir, member.filename))
                if os.path.commonpath([target, os.path.abspath(extract_dir)]) != os.path.abspath(extract_dir):
                    raise RuntimeError("更新包包含非法路径，已中止")
            zf.extractall(extract_dir)

        roots = [os.path.join(extract_dir, name) for name in os.listdir(extract_dir)]
        roots = [p for p in roots if os.path.isdir(p)]
        if len(roots) != 1:
            raise RuntimeError("更新包目录结构异常，已中止")
        source_root = roots[0]

        backup_root = os.path.join(UPDATES_DIR, "backup_%s" % stamp)
        updated = 0
        backed_up = 0
        failed = []
        restart_required = False

        for current, dirs, files in os.walk(source_root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIR_NAMES]
            for name in files:
                src = os.path.join(current, name)
                rel = os.path.relpath(src, source_root)
                if not _allowed(rel):
                    continue
                dst = os.path.abspath(os.path.join(paths.BASE_DIR, rel))
                if os.path.commonpath([dst, os.path.abspath(paths.BASE_DIR)]) != os.path.abspath(paths.BASE_DIR):
                    continue
                if os.path.exists(dst):
                    if _content_hash(src) == _content_hash(dst):
                        continue
                    backup = os.path.join(backup_root, rel)
                    os.makedirs(os.path.dirname(backup), exist_ok=True)
                    shutil.copy2(dst, backup)
                    backed_up += 1
                try:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)
                    updated += 1
                    if rel.lower().endswith((".py", ".bat")):
                        restart_required = True
                except OSError as exc:
                    failed.append("%s: %s" % (rel, exc))

        if failed:
            raise RuntimeError("部分文件更新失败（已备份）：" + "；".join(failed[:5]))

        commit_info = {
            "commit": latest["sha"],
            "short": latest["short"],
            "message": latest["message"],
            "date": latest["date"],
            "applied_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "updated": updated,
            "backup": os.path.relpath(backup_root, paths.BASE_DIR).replace("\\", "/") if updated else "",
        }
        _write_json(STATE_FILE, commit_info)
        _write_json(CACHE_FILE, {
            "ok": True,
            "repo": REPO,
            "branch": BRANCH,
            "latest": latest["short"],
            "latest_full": latest["sha"],
            "local": latest["short"],
            "message": latest["message"],
            "date": latest["date"],
            "url": latest["url"],
            "update_available": False,
            "checked_at": int(time.time()),
            "cached": False,
        })
        _prune_backups()
        return {
            "ok": True,
            "commit": latest["short"],
            "latest_full": latest["sha"],
            "message": latest["message"],
            "date": latest["date"],
            "updated": updated,
            "backed_up": backed_up,
            "backup": commit_info["backup"],
            "restart_required": restart_required,
        }
    finally:
        if zip_path and os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except OSError:
                pass
        if work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)
        _lock.release()
