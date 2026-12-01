# -*- coding: utf-8 -*-
"""Updream CLI wan-3.0 后端

供 8000 代理（单段/长视频）复用：
  - 登录检查、项目创建
  - 参考图上传（本地路径 / data URI 转 Updream 素材）
  - 逐段 generate video（wan-3.0，t2v / ref2v）
  - 下载结果
不依赖 proxy_runninghub，避免循环 import。
"""
import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid

import httpx

DEFAULT_CLI = os.path.expandvars(r"%USERPROFILE%\bin\updream.exe")
DEFAULT_MODEL = "wan-3.0"
_TEMP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "temp")
# 所有 wan-3.0 任务统一放进这一个画布（不含密钥/任务号，可安全展示）
SHARED_PROJECT_NAME = "Updream Wan3.0 任务池"
ALLOWED_RESOLUTIONS = ("480P", "720P", "1080P")
ALLOWED_RATIOS = ("adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16")


def _log(logger, msg):
    if logger:
        try:
            logger(msg)
        except Exception:
            pass


def resolve_cli(path=""):
    if path:
        candidate = path if os.path.isabs(path) else os.path.join(
            os.path.dirname(os.path.abspath(__file__)), path)
        if os.path.isfile(candidate):
            return candidate
    if os.path.isfile(DEFAULT_CLI):
        return DEFAULT_CLI
    return shutil.which("updream") or ""


def _extract_json(text):
    s = (text or "").strip()
    if not s:
        return None
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(s[i:j + 1])
    except ValueError:
        return None


def _cli_error(data, fallback=""):
    if not isinstance(data, dict):
        return fallback or "CLI 返回无法解析"
    err = data.get("error") or {}
    code = err.get("code") or ""
    msg = err.get("message") or ""
    detail = err.get("data") or {}
    if isinstance(detail, dict) and detail.get("task_id"):
        msg = (msg + " | task_id=" + str(detail["task_id"])).strip()
    return (code + ": " + msg).strip(": ") if (code or msg) else (fallback or "CLI 失败")


def run_cli(cli, args, timeout=2400, logger=None):
    """返回 (JSON, 错误)"""
    if not cli:
        return None, "未找到 updream CLI，请先安装并登录"
    cmd = [cli] + list(args)
    _log(logger, "[Wan3] CLI> " + " ".join(cmd[:8]) + (" ..." if len(cmd) > 8 else ""))
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "CLI 超时（%ds）" % int(timeout)
    except OSError as e:
        return None, "CLI 启动失败: %s" % e
    data = _extract_json(p.stdout) or _extract_json(p.stderr)
    if p.returncode != 0:
        return data, _cli_error(data, (p.stderr or p.stdout or "").strip()[:500])
    if data is None:
        return None, "CLI 输出非 JSON: %s" % (p.stdout or p.stderr or "").strip()[:500]
    if data.get("ok") is False:
        return data, _cli_error(data)
    return data, None


def check_auth(cli, timeout=30):
    if not cli:
        return False, "未找到 updream CLI"
    try:
        p = subprocess.run([cli, "auth", "status"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=timeout)
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)
    if p.returncode == 0:
        return True, ""
    return False, (p.stdout or p.stderr or "").strip()[:400]


def model_info(cli, model=DEFAULT_MODEL):
    data, err = run_cli(cli, ["model", "get", model], timeout=60)
    if err:
        return None, err
    info = ((data or {}).get("data") or {}).get("model")
    if not isinstance(info, dict):
        return None, "model get 缺少 data.model"
    return info, None


def _find_key(obj, key):
    if isinstance(obj, dict):
        if obj.get(key):
            return obj[key]
        for v in obj.values():
            got = _find_key(v, key)
            if got:
                return got
    if isinstance(obj, list):
        for v in obj:
            got = _find_key(v, key)
            if got:
                return got
    return None


def _find_url(obj):
    if isinstance(obj, str) and obj.startswith(("http://", "https://")):
        return obj
    if isinstance(obj, dict):
        for k in ("url", "file_url", "download_url", "video_url", "cover_url"):
            v = obj.get(k)
            if isinstance(v, str) and v.startswith(("http://", "https://")):
                return v
        for v in obj.values():
            got = _find_url(v)
            if got:
                return got
    if isinstance(obj, list):
        for v in obj:
            got = _find_url(v)
            if got:
                return got
    return None


def find_project_by_name(cli, name, logger=None):
    """按名称精确查找已有项目，找不到返回空 id"""
    data, err = run_cli(cli, ["project", "list", "--search", name,
                              "--size", "100"], timeout=60, logger=logger)
    if err:
        return "", err
    projects = (((data or {}).get("data") or {}).get("projects") or [])
    for p in projects:
        p = p or {}
        if str(p.get("name") or "").strip() == str(name).strip():
            pid = p.get("project_id") or p.get("id")
            if pid:
                return str(pid), None
    return "", None


def ensure_project(cli, name=SHARED_PROJECT_NAME, project_id="", logger=None):
    if project_id:
        return str(project_id), None
    pid, lerr = find_project_by_name(cli, name, logger=logger)
    if pid:
        _log(logger, "[Wan3] 复用项目: %s (%s)" % (name, pid))
        return pid, None
    if lerr:
        _log(logger, "[Wan3] 项目列表查询失败，改为新建: %s" % lerr)
    data, err = run_cli(cli, ["project", "create", "--name", name],
                        timeout=60, logger=logger)
    if err:
        return None, "创建 Updream 项目失败: %s" % err
    pid = _find_key((data or {}).get("data") or {}, "project_id")
    if not pid:
        pid = _find_key((data or {}).get("data") or {}, "id")
    if not pid:
        return None, "项目已创建但没解析到 project_id"
    _log(logger, "[Wan3] 已创建项目: %s (%s)" % (name, pid))
    return str(pid), None


def upload_asset(cli, project_id, path, kind="image", name="", logger=None):
    if not os.path.isfile(path):
        return None, "素材不存在: %s" % path
    if not name:
        ext = os.path.splitext(path)[1].lower() or {
            "image": ".png", "video": ".mp4", "audio": ".mp3"}.get(kind, ".bin")
        name = "wan3_%s_%s%s" % (kind, uuid.uuid4().hex[:8], ext)
    data, err = run_cli(cli, ["--project", str(project_id), "asset", "upload", path,
                              "--name", name, "--type", kind],
                        timeout=600, logger=logger)
    if err:
        return None, "素材上传失败: %s" % err
    url = _find_url((data or {}).get("data") or {})
    if not url:
        return None, "素材上传成功但没解析到 URL"
    return url, None


def _decode_data_uri(uri):
    m = re.match(r"^data:([^;,]+)?(;base64)?,(.*)$", uri or "", re.S)
    if not m:
        return None, None, "不是合法的 data URI"
    mime = m.group(1) or "application/octet-stream"
    payload = m.group(3)
    try:
        raw = base64.b64decode(payload) if m.group(2) else payload.encode("utf-8")
    except Exception as e:
        return None, mime, "data URI 解码失败: %s" % e
    return raw, mime, None


def prepare_images(cli, project_id, images, cache=None, logger=None):
    return prepare_media(cli, project_id, images, "image", cache, logger)


def prepare_media(cli, project_id, items, kind="image", cache=None, logger=None):
    """把本地素材/data URI 上传成 Updream 素材 URL；http(s) 原样使用。"""
    cache = cache if cache is not None else {}
    out = []
    fallback_ext = {"image": ".png", "video": ".mp4", "audio": ".mp3"}.get(kind, ".bin")
    label = {"image": "参考图", "video": "参考视频", "audio": "参考音频"}.get(kind, "素材")
    for item in items or []:
        src = (item or "").strip()
        if not src:
            continue
        if src.startswith(("http://", "https://")):
            out.append(src)
            continue
        if src in cache:
            out.append(cache[src])
            continue
        tmp = None
        try:
            if src.startswith("data:"):
                raw, mime, derr = _decode_data_uri(src)
                if derr:
                    return None, derr
                ext = mimetypes.guess_extension(mime or "") or fallback_ext
                os.makedirs(_TEMP_DIR, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix="wan3_ref_", suffix=ext, dir=_TEMP_DIR)
                with os.fdopen(fd, "wb") as f:
                    f.write(raw)
                path = tmp
            else:
                if src.startswith("file://"):
                    from urllib.request import url2pathname
                    from urllib.parse import urlparse
                    path = url2pathname(urlparse(src).path)
                else:
                    path = src
                if not os.path.isfile(path):
                    return None, "%s不存在: %s" % (label, src)
            url, uerr = upload_asset(cli, project_id, path, kind, logger=logger)
            if uerr:
                return None, uerr
            cache[src] = url
            out.append(url)
        finally:
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    return out, None


def generate_video(cli, project_id, model, prompt, images, duration,
                   resolution, ratio, idempotency_key, videos=None, audios=None,
                   seed=None, logger=None, extra_params=None,
                   allowed_resolutions=None, resolution_format="upper",
                   slot_map=None):
    """调用 CLI 生成一段，返回 (结果URL, task_id, 错误)。

    extra_params: 追加 --param（如 audio=false）；模型不认识时会自动去掉重试。
    videos / audios / seed: 参考视频、参考音频与种子，参数名由 slot_map 指定。
    allowed_resolutions / resolution_format: 不同模型的尺寸写法（480P / 480p）。
    slot_map: UPdream 槽位 -> CLI 参数名，例如 duration/resolution/aspect_ratio/ref_images。
    """
    slot_map = slot_map if isinstance(slot_map, dict) else {}
    param_duration = str(slot_map.get("duration") or "duration")
    param_resolution = str(slot_map.get("resolution") or "resolution")
    param_ratio = str(slot_map.get("ratio") or "aspect_ratio")
    param_images = str(slot_map.get("images") or "ref_images")
    param_videos = str(slot_map.get("videos") or "ref_videos")
    param_audios = str(slot_map.get("audios") or "ref_audios")
    param_seed = str(slot_map.get("seed") or "seed")
    param_type = str(slot_map.get("generate_type") or "generate_type")
    try:
        dur = int(duration)
    except (TypeError, ValueError):
        dur = 5
    dur = max(2, min(30, dur))
    allowed = list(allowed_resolutions or ALLOWED_RESOLUTIONS)
    wanted = str(resolution or (allowed[0] if allowed else "720P"))
    upper_allowed = {str(item).upper() for item in allowed}
    if resolution_format == "lower":
        res = wanted.lower()
        if res.upper() not in upper_allowed:
            res = str(allowed[0] if allowed else "720p").lower()
    else:
        res = wanted.upper()
        if res not in upper_allowed:
            res = str(allowed[0] if allowed else "720P").upper()
    rt = str(ratio or "adaptive")
    if rt not in ALLOWED_RATIOS:
        rt = "adaptive"
    imgs = [u for u in (images or []) if u][:10]
    vids = [u for u in (videos or []) if u][:10]
    auds = [u for u in (audios or []) if u][:10]

    extra = []
    for key, value in (extra_params or {}).items():
        if value is None:
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        elif isinstance(value, (list, dict)):
            value = json.dumps(value, ensure_ascii=False)
        extra += ["--param", "%s=%s" % (key, value)]

    base_params = ["--param", "%s=%d" % (param_duration, dur),
                   "--param", "%s=%s" % (param_resolution, res),
                   "--param", "%s=%s" % (param_ratio, rt)]
    if imgs or vids or auds:
        base_params += ["--param", "%s=ref2v" % param_type]
        if imgs:
            base_params += ["--param", "%s=" % param_images
                            + json.dumps(imgs, ensure_ascii=False)]
        if vids:
            base_params += ["--param", "%s=" % param_videos
                            + json.dumps(vids, ensure_ascii=False)]
        if auds:
            base_params += ["--param", "%s=" % param_audios
                            + json.dumps(auds, ensure_ascii=False)]
    else:
        base_params += ["--param", "%s=t2v" % param_type]
    if seed is not None:
        try:
            base_params += ["--param", "%s=%d" % (param_seed, int(seed))]
        except (TypeError, ValueError):
            pass

    def _cmd(extra_list, base_list=None):
        return ["--project", str(project_id), "generate", "video", "--new-node",
                "--title", "CLI %s" % time.strftime("%H%M%S"),
                "--model", model or DEFAULT_MODEL, "--prompt", prompt,
                "--idempotency-key", idempotency_key,
                "--wait", "--wait-timeout", "120m", "--interval", "5s"] \
            + (base_params if base_list is None else base_list) + extra_list

    data, err = run_cli(cli, _cmd(extra), timeout=7800, logger=logger)
    if err and "generate_type" in str(err).lower():
        _log(logger, "[CLI] 模型不接受 generate_type，去掉后重试")
        kept = []
        index = 0
        while index < len(base_params):
            item = base_params[index]
            if item == "--param" and index + 1 < len(base_params):
                value = base_params[index + 1]
                if value.startswith(param_type + "="):
                    index += 2
                    continue
                kept += [item, value]
                index += 2
                continue
            kept.append(item)
            index += 1
        data, err = run_cli(cli, _cmd(extra, kept), timeout=7800, logger=logger)
    if err and extra and any(token in str(err).lower() for token in
                             ("unknown param", "invalid param", "unsupported param",
                              "未知参数", "不支持")):
        _log(logger, "[CLI] 模型不接受扩展参数，去掉 audio/draft 后重试: %s" % err)
        data, err = run_cli(cli, _cmd([]), timeout=7800, logger=logger)
    if err and (vids or auds or seed is not None) and any(
            token in str(err).lower() for token in
            ("unknown param", "invalid param", "unsupported param",
             "未知参数", "不支持")):
        _log(logger, "[CLI] 模型不接受参考视频/音频/seed，去掉后重试: %s" % err)
        optional = tuple(param + "=" for param in (param_videos, param_audios, param_seed))
        kept_base = []
        index = 0
        while index < len(base_params):
            item = base_params[index]
            if item == "--param" and index + 1 < len(base_params):
                value = base_params[index + 1]
                if value.startswith(optional):
                    index += 2
                    continue
                kept_base += [item, value]
                index += 2
                continue
            kept_base.append(item)
            index += 1
        data, err = run_cli(cli, _cmd([], kept_base), timeout=7800, logger=logger)
    if err:
        return None, None, err

    task = (((data or {}).get("data") or {}).get("task") or {})
    urls = task.get("result_urls") or []
    if not urls:
        return None, task.get("task_id"), "任务完成但没有 result_urls"
    return urls[0], task.get("task_id"), None


def download_url(url, dest, timeout=600):
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    part = dest + ".part"
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=timeout) as r:
            if r.status_code >= 400:
                return "下载失败 HTTP %s" % r.status_code
            with open(part, "wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
        if not os.path.isfile(part) or os.path.getsize(part) <= 0:
            return "下载结果为空"
        os.replace(part, dest)
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:200])
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass


def resolve_rh_key(env_name="RUNNINGHUB_API_KEY"):
    if os.environ.get("UPDREAM_PORTABLE_ISOLATED") == "1":
        return "", "none"
    key = os.environ.get(env_name, "").strip()
    if key:
        return key, "env:" + env_name
    path = os.path.expanduser("~/.runninghub/keys.json")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for name in ("consumer", "default", "api", "runninghub"):
                val = str(data.get(name) or "").strip()
                if val:
                    return val, "file:#" + name
        except (OSError, ValueError):
            pass
    return "", "none"
