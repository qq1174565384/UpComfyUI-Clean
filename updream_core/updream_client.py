"""Updream 客户端对接：定位客户端、启动它、把本地端口写入它的 api_configs。

Updream 的 LLM 配置在云端，本地只保存账号与 api_configs，因此这里只做两件事：
1. 自动把 UpComfyUI 的端口登记成客户端的「自定义服务商」；
2. 需要时直接拉起 updream_web.exe。
"""

import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime

from . import paths, secrets

_CLIENT_NAMES = ("updream_web.exe", "Updream.exe", "updream.exe")


def _isolated(settings=None):
    """初始化包隔离模式：不自动读取本机用户目录里的客户端与数据库。"""
    return bool((settings or {}).get("portable_isolated"))


def _configured_path(settings=None):
    return paths.resolve(str((settings or {}).get("updream_client_path") or "").strip())


def _db_path_for(settings=None, db_path=""):
    if db_path:
        return db_path
    if _isolated(settings) and not _configured_path(settings):
        return ""
    return data_db_path()


def _appdata():
    return os.environ.get("APPDATA") or os.path.expanduser(
        r"~\AppData\Roaming")


def _localappdata():
    return os.environ.get("LOCALAPPDATA") or os.path.expanduser(
        r"~\AppData\Local")


def data_db_path():
    return os.path.join(_appdata(), "updream", "data.db")


def _candidates(settings=None):
    settings = settings or {}
    rows = []
    configured = _configured_path(settings)
    if configured:
        rows.append(configured)
    env = os.environ.get("UPDREAM_WEB_PATH")
    if env:
        rows.append(env)
    if _isolated(settings):
        # 初始化包只使用显式配置，不扫描本机用户目录
        return rows
    roots = [
        os.path.join(_localappdata(), "Programs", "updream"),
        os.path.join(_localappdata(), "updream"),
        os.path.join(_appdata(), "updream"),
        os.path.join(os.path.expanduser("~"), "updream"),
        r"C:\Program Files\updream",
    ]
    for root in roots:
        for name in _CLIENT_NAMES:
            rows.append(os.path.join(root, name))
    return rows


def find_exe(settings=None):
    for path in _candidates(settings):
        if path and os.path.isfile(path):
            return path
    return ""


def _search_exe(root, max_depth=2):
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        return ""
    names = {name.lower() for name in _CLIENT_NAMES}
    skip = {"node_modules", ".git", "__pycache__", "comfyui_windows_portable"}
    base_depth = root.rstrip("\\").count(os.sep)
    for current, dirs, files in os.walk(root):
        if current.rstrip("\\").count(os.sep) - base_depth >= max_depth:
            dirs[:] = []
        dirs[:] = [name for name in dirs if name.lower() not in skip]
        for name in files:
            if name.lower() in names:
                return os.path.join(current, name)
    return ""


def detect_exe(settings=None):
    """自动探测 updream_web.exe：运行中的进程 → 已配置路径 → 常见目录。"""
    settings = settings or {}
    if _isolated(settings) and not _configured_path(settings):
        return ""
    for pid in _client_pids():
        path = _process_exe(pid)
        if path:
            return path
    found = find_exe(settings)
    if found:
        return found
    if _isolated(settings):
        return ""
    roots = [
        os.path.dirname(paths.BASE_DIR),
        os.path.join(_localappdata(), "Programs"),
        os.path.join(_appdata(), "updream"),
        os.path.join(os.path.expanduser("~"), "updream"),
        r"C:\Program Files\updream",
    ]
    for root in roots:
        found = _search_exe(root)
        if found:
            return found
    return ""


def status(settings=None):
    settings = settings or {}
    pids = _client_pids()
    running = bool(pids)
    pid = pids[0] if pids else None
    if _isolated(settings) and not _configured_path(settings):
        return {
            "ok": True,
            "exe": "",
            "exe_exists": False,
            "configured_path": "",
            "data_db": "",
            "data_db_exists": False,
            "config_count": 0,
            "error": "",
            "isolated": True,
            "running": running,
            "pid": pid,
            "pids": pids,
        }
    exe = find_exe(settings)
    if not exe:
        exe = detect_exe(settings)
    db = data_db_path()
    count = 0
    error = ""
    if os.path.isfile(db):
        try:
            conn = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"), uri=True,
                                   timeout=5)
            count = conn.execute("select count(*) from api_configs").fetchone()[0]
            conn.close()
        except sqlite3.Error as exc:
            error = str(exc)
    return {
        "ok": True,
        "exe": exe,
        "exe_exists": bool(exe),
        "configured_path": str(settings.get("updream_client_path") or ""),
        "data_db": db,
        "data_db_exists": os.path.isfile(db),
        "config_count": count,
        "error": error,
        "isolated": _isolated(settings),
        "running": running,
        "pid": pid,
        "pids": pids,
    }


def launch(settings=None, path=""):
    settings = settings or {}
    # 已运行时不重复拉起
    pids = _client_pids()
    if pids:
        running_exe = next((item for item in (_process_exe(pid) for pid in pids) if item), "")
        return {"ok": True, "already_running": True, "pid": pids[0],
                "exe": running_exe}

    explicit = str(path or "").strip() or _configured_path(settings)
    if _isolated(settings) and not explicit:
        return {"ok": False,
                "error": "初始化包未配置 Updream 客户端，请先在「运行状态 → Updream 路径」选择 updream_web.exe",
                "exe": ""}
    exe = explicit or find_exe(settings)
    if not exe or not os.path.isfile(exe):
        exe = detect_exe(settings)
    if not exe or not os.path.isfile(exe):
        return {"ok": False, "error": "未找到 Updream 客户端，请在「运行状态 → Updream 路径」选择 updream_web.exe",
                "exe": exe}
    try:
        proc = subprocess.Popen([exe], cwd=os.path.dirname(exe),
                                stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                close_fds=True)
    except OSError as exc:
        return {"ok": False, "error": "启动失败：%s" % exc, "exe": exe}
    return {"ok": True, "pid": proc.pid, "exe": exe}


def _now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%f")


def upsert_api_config(port_id, name="", media_type="video", db_path="", settings=None,
                      api_key=None):
    """把端口写入 Updream 的 api_configs；同地址同类型视为同一条记录。"""
    db = _db_path_for(settings, db_path)
    if not db:
        return {"ok": False, "skipped": True,
                "error": "初始化包未配置 Updream 客户端，跳过同步"}
    if not os.path.isfile(db):
        return {"ok": False, "skipped": True,
                "error": "未找到 Updream 数据文件（%s），跳过同步" % db}
    base_url = "http://127.0.0.1:%s" % port_id
    provider = "seedance" if media_type == "video" else "openai"
    generation = "video" if media_type == "video" else "image"
    model = "sed2" if media_type == "video" else "gpt-image-2"
    endpoint_id = "sed2" if media_type == "video" else None
    display = _short_name(name, port_id, generation)
    try:
        conn = sqlite3.connect(db, timeout=10)
        conn.execute("PRAGMA busy_timeout=8000")
        row = conn.execute(
            "select id, name, api_key from api_configs where base_url=? and generation_type=? "
            "order by id limit 1", (base_url, generation)).fetchone()
        stamp = _now()
        if row:
            config_id = row[0]
            next_key = str(row[2] or "") if api_key is None else str(api_key or "")
            conn.execute(
                "update api_configs set name=?, provider=?, api_key=?, model=?, "
                "endpoint_id=?, is_active=1, mtime=? where id=?",
                (display, provider, next_key, model, endpoint_id, stamp, config_id))
            action = "updated"
        else:
            used = {item[0] for item in conn.execute("select name from api_configs")}
            unique = _unique_name(display, port_id, used)
            insert_key = "" if api_key is None else str(api_key or "")
            cursor = conn.execute(
                "insert into api_configs (name, provider, api_key, base_url, model, endpoint_id, "
                "generation_type, is_active, ctime, mtime, use_proxy) "
                "values (?,?,?,?,?,?,?,?,?,?,0)",
                (unique, provider, insert_key, base_url, model, endpoint_id, generation, 1,
                 stamp, stamp))
            config_id = cursor.lastrowid
            display = unique
            action = "inserted"
        conn.commit()
        conn.close()
    except sqlite3.Error as exc:
        return {"ok": False, "error": "写入 Updream 配置失败：%s" % exc, "db": db}
    return {"ok": True, "action": action, "id": config_id, "name": display,
            "base_url": base_url, "provider": provider, "db": db}


def _client_pids():
    """返回正在运行的 Updream 客户端进程号。"""
    names = {name.lower() for name in _CLIENT_NAMES}
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    pids = []
    for line in (out or "").splitlines():
        parts = [part.strip().strip('"') for part in line.split('","')]
        if len(parts) < 2 or parts[0].lower() not in names:
            continue
        try:
            pids.append(int(parts[1]))
        except ValueError:
            continue
    return pids


def _process_exe(pid):
    """读取进程的可执行文件路径（用于重启时定位客户端）。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-Process -Id %s -ErrorAction SilentlyContinue).Path" % int(pid)],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=15).stdout.strip()
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    return out if out and os.path.isfile(out) else ""


def restart_client(settings=None):
    """重启正在运行的 Updream 客户端；没在运行则跳过。"""
    if _isolated(settings) and not _configured_path(settings):
        return {"ok": True, "restarted": False,
                "message": "初始化包未配置 Updream 客户端，跳过重启"}
    pids = _client_pids()
    if not pids:
        return {"ok": True, "restarted": False, "message": "Updream 未在运行，跳过重启"}
    exe = next((path for path in (_process_exe(pid) for pid in pids) if path), "")
    if not exe:
        exe = find_exe(settings)
    failed = []
    for pid in pids:
        proc = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=20)
        if proc.returncode != 0:
            failed.append("%s(%s)" % (pid, (proc.stderr or proc.stdout or "").strip()))
    if failed:
        return {"ok": False, "restarted": False,
                "error": "结束 Updream 进程失败：%s" % "；".join(failed)}
    time.sleep(1.5)
    launched = launch(settings or {}, exe)
    if not launched.get("ok"):
        return {"ok": False, "restarted": False,
                "error": launched.get("error") or "Updream 重启失败"}
    return {"ok": True, "restarted": True, "pid": launched.get("pid"),
            "exe": launched.get("exe"), "message": "Updream 已自动重启"}


def list_api_configs(db_path="", settings=None):
    db = _db_path_for(settings, db_path)
    if not db:
        return {"ok": False, "error": "初始化包未配置 Updream 客户端", "configs": []}
    if not os.path.isfile(db):
        return {"ok": False, "error": "未找到 Updream 数据文件", "configs": []}
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"), uri=True,
                               timeout=5)
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute(
            "select id, name, provider, base_url, model, generation_type, is_active "
            "from api_configs order by id")]
        conn.close()
    except sqlite3.Error as exc:
        return {"ok": False, "error": str(exc), "configs": []}
    return {"ok": True, "configs": rows}


NAME_LIMIT = 20


def _uses_cloud_key(port):
    """云端工作流，或带云端超分/插帧的端口，需要 RunningHub Key。"""
    backends = (port or {}).get("backends") or {}
    if backends.get("cloud"):
        return True
    for feature in ("upscale", "interp"):
        if ((port or {}).get(feature) or {}).get("backend") == "cloud":
            return True
    return False


def port_api_key(port, base):
    """云端端口用 RunningHub LLM Key；本地 / CLI / P2P 端口留空。"""
    key, _source = secrets.resolve_runninghub_key(base or {})
    return key if _uses_cloud_key(port or {}) else ""


def _short_name(name, port_id, media="video"):
    """Updream 配置名最多 20 字；超长时退回「[标签] 视频/图片 端口」。"""
    text = " ".join(str(name or "").split()).strip() or ("端口 %s" % port_id)
    if len(text) <= NAME_LIMIT:
        return text
    match = re.match(r"\[([^\]]{1,10})\]", text)
    prefix = "[%s] " % match.group(1) if match else ""
    kind = "图片" if media == "image" else "视频"
    return ("%s%s %s" % (prefix, kind, port_id))[:NAME_LIMIT]


def _unique_name(display, port_id, used):
    if display not in used:
        return display
    suffix = " %s" % port_id
    base = display[:NAME_LIMIT - len(suffix)].rstrip()
    candidate = base + suffix
    index = 2
    while candidate in used:
        suffix = " %s-%d" % (port_id, index)
        base = display[:NAME_LIMIT - len(suffix)].rstrip()
        candidate = base + suffix
        index += 1
    return candidate[:NAME_LIMIT]


def _port_fields(port):
    """把端口配置映射成 Updream api_configs 的字段。

    provider / model / endpoint_id 优先取端口绑定的 UPdream 模型（由调用方注入
    port["updream_client"]），没有绑定时才回落到按媒体的历史默认值。
    """
    port_id = str(port.get("id") or "").strip()
    media = "image" if (port.get("type") or "video") == "image" else "video"
    client = port.get("updream_client") or {}
    model_name = str(client.get("model_name") or "").strip()
    return {
        "port": port_id,
        "media": media,
        "provider": (str(client.get("provider") or "").strip()
                     or ("openai" if media == "image" else "seedance")),
        "base_url": "http://127.0.0.1:%s" % port_id,
        "model": model_name or ("gpt-image-2" if media == "image" else "sed2"),
        "endpoint_id": (str(client.get("endpoint_id") or "").strip()
                        or (model_name or (None if media == "image" else "sed2"))),
        "api_key": str(client.get("api_key") or "").strip(),
        "active": 1 if port.get("enabled", True) else 0,
        "label": str(port.get("label") or "").strip() or ("端口 %s" % port_id),
    }


def _insert_port(conn, fields, used_names, stamp):
    display = _short_name(fields["label"], fields["port"], fields["media"])
    unique = _unique_name(display, fields["port"], used_names)
    api_key = fields["api_key"]
    cursor = conn.execute(
        "insert into api_configs (name, provider, api_key, base_url, model, endpoint_id, "
        "generation_type, is_active, ctime, mtime, use_proxy) "
        "values (?,?,?,?,?,?,?,?,?,?,0)",
        (unique, fields["provider"], api_key, fields["base_url"], fields["model"],
         fields["endpoint_id"], fields["media"], fields["active"], stamp, stamp))
    used_names.add(unique)
    return {"port": fields["port"], "action": "inserted", "id": cursor.lastrowid,
            "name": unique, "base_url": fields["base_url"],
            "provider": fields["provider"], "model": fields["model"],
            "endpoint_id": fields["endpoint_id"]}


def _reorder_configs(conn, ports):
    """按端口管理顺序重排已有配置的 id，让 UPdream 列表跟随端口顺序。"""
    desired = []
    for port in ports or []:
        fields = _port_fields(port)
        if fields["port"]:
            desired.append((fields["base_url"], fields["media"]))
    rows = [tuple(row) for row in conn.execute(
        "select id, base_url, generation_type from api_configs order by id")]
    if not rows:
        return
    rank = {key: index for index, key in enumerate(desired)}
    ordered = sorted(rows, key=lambda row: (rank.get((row[1], row[2]), len(desired)), row[0]))
    start = min(row[0] for row in rows)
    for index, row in enumerate(ordered):
        conn.execute("update api_configs set id=? where id=?", (-(index + 1), row[0]))
    for index, row in enumerate(ordered):
        conn.execute("update api_configs set id=? where id=?", (start + index, -(index + 1)))
    max_id = start + len(ordered) - 1
    changed = conn.execute("update sqlite_sequence set seq=? where name='api_configs'",
                           (max_id,)).rowcount
    if not changed:
        conn.execute("insert into sqlite_sequence(name, seq) values('api_configs', ?)",
                     (max_id,))


def import_ports(ports, db_path="", settings=None):
    """同步端口对应的 API 配置：新增缺失项，修复超长名称，并更新 Key/模型。"""
    db = _db_path_for(settings, db_path)
    if not db:
        return {"ok": False, "results": [], "db": "",
                "error": "初始化包未配置 Updream 客户端，请先选择 updream_web.exe"}
    if not os.path.isfile(db):
        return {"ok": False, "results": [], "db": db,
                "error": "未找到 Updream 数据文件（%s），请先安装或启动一次 Updream 客户端" % db}
    results = []
    inserted = updated = skipped = 0
    try:
        conn = sqlite3.connect(db, timeout=15)
        conn.execute("PRAGMA busy_timeout=12000")
        used_names = {row[0] for row in conn.execute("select name from api_configs") if row[0]}
        stamp = _now()
        for port in ports or []:
            fields = _port_fields(port)
            if not fields["port"]:
                continue
            row = conn.execute(
                "select id, name, api_key, provider, model, endpoint_id, is_active "
                "from api_configs where base_url=? and generation_type=? "
                "order by id limit 1", (fields["base_url"], fields["media"])).fetchone()
            if row:
                config_id, current_name = row[0], row[1]
                others = set(used_names)
                if current_name:
                    others.discard(current_name)
                if not current_name or len(current_name) > NAME_LIMIT:
                    display = _short_name(fields["label"], fields["port"], fields["media"])
                    desired_name = _unique_name(display, fields["port"], others)
                else:
                    desired_name = current_name
                current_key = str(row[2] or "")
                desired_values = (desired_name, fields["provider"], fields["api_key"],
                                  fields["model"], fields["endpoint_id"], fields["active"])
                old_values = (current_name, row[3], current_key, row[4], row[5], row[6])
                if desired_values != old_values:
                    conn.execute(
                        "update api_configs set name=?, provider=?, api_key=?, model=?, "
                        "endpoint_id=?, is_active=?, mtime=? where id=?",
                        (desired_name, fields["provider"], fields["api_key"],
                         fields["model"], fields["endpoint_id"], fields["active"],
                         stamp, config_id))
                    if current_name:
                        used_names.discard(current_name)
                    used_names.add(desired_name)
                    action = "updated"
                    updated += 1
                else:
                    action = "skipped"
                    skipped += 1
                results.append({"port": fields["port"], "action": action,
                                "id": config_id, "name": desired_name,
                                "base_url": fields["base_url"],
                                "provider": fields["provider"],
                                "model": fields["model"]})
                continue
            results.append(_insert_port(conn, fields, used_names, stamp))
            inserted += 1
        _reorder_configs(conn, ports)
        conn.commit()
        conn.close()
    except sqlite3.Error as exc:
        return {"ok": False, "results": results, "db": db,
                "error": "写入 Updream 配置失败：%s（如果客户端正在运行，请先退出再重试）" % exc}
    return {"ok": True, "db": db, "results": results, "inserted": inserted,
            "updated": updated, "skipped": skipped, "total": len(results)}


def reset_ports(ports, db_path="", settings=None):
    """清空 Updream 全部 API 配置，再按当前端口重新写入（Key 按端口后端策略）。"""
    db = _db_path_for(settings, db_path)
    if not db:
        return {"ok": False, "results": [], "db": "",
                "error": "初始化包未配置 Updream 客户端，请先选择 updream_web.exe"}
    if not os.path.isfile(db):
        return {"ok": False, "results": [], "db": db,
                "error": "未找到 Updream 数据文件（%s），请先安装或启动一次 Updream 客户端" % db}
    results = []
    deleted = inserted = 0
    try:
        conn = sqlite3.connect(db, timeout=15)
        conn.execute("PRAGMA busy_timeout=12000")
        deleted = conn.execute("select count(*) from api_configs").fetchone()[0]
        conn.execute("delete from api_configs")
        used_names = set()
        stamp = _now()
        for port in ports or []:
            fields = _port_fields(port)
            if not fields["port"]:
                continue
            results.append(_insert_port(conn, fields, used_names, stamp))
            inserted += 1
        _reorder_configs(conn, ports)
        conn.commit()
        conn.close()
    except sqlite3.Error as exc:
        return {"ok": False, "results": results, "db": db, "deleted": deleted,
                "error": "重建 Updream 配置失败：%s（如果客户端正在运行，请先退出再重试）" % exc}
    return {"ok": True, "db": db, "results": results, "deleted": deleted,
            "inserted": inserted, "total": len(results)}