# -*- coding: utf-8 -*-
"""Updream CLI + Wan 3.0 的独立长视频流水线

链路：
  长提示词 -> LLM 拆段 -> 逐段提示词优化 + 资产绑定
  -> updream CLI 调用 wan-3.0 逐段生成 -> 下载分段
  -> RunningHub 逐段超分 -> ffmpeg 拼接 -> asset upload / 画布节点回传

不修改 8000/8006 的现有逻辑；所有生成都通过本机已登录的 updream CLI。
"""
import argparse
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

import httpx

# 当前项目目录加入 sys.path（嵌入式 Python 的 sys.path[0] 指向 ComfyUI）
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if _BASE_DIR not in sys.path:
    sys.path.insert(0, _BASE_DIR)

import long_video
import prompt_enhancer
import proxy_runninghub as pr

DEFAULT_UPDREAM = os.path.expandvars(r"%USERPROFILE%\bin\updream.exe")
DEFAULT_LONGVIDEO_DIR = os.path.join(_BASE_DIR, "data", "outputs", "longvideo", "cli")
DEFAULT_MODEL = "wan-3.0"
STATE_LOCK = threading.Lock()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _log(msg):
    print("[%s] %s" % (_now(), msg), flush=True)


class _Ctx:
    def __init__(self, work_dir):
        self.work_dir = work_dir
        self.log_path = os.path.join(work_dir, "run.log")

    def log(self, msg):
        line = "[%s] %s" % (_now(), msg)
        print(line, flush=True)
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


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
    out = (code + ": " + msg).strip(": ") if (code or msg) else (fallback or "CLI 失败")
    return out


def run_cli(args, upcli, timeout=2400, ctx=None):
    """调用 updream CLI，返回 (JSON, 错误)"""
    cmd = [upcli] + list(args)
    if ctx:
        ctx.log("CLI> " + " ".join(cmd[:8]) + (" ..." if len(cmd) > 8 else ""))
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


def _model_info(upcli, model, ctx):
    data, err = run_cli(["model", "get", model], upcli, timeout=60, ctx=ctx)
    if err:
        return None, err
    info = ((data or {}).get("data") or {}).get("model")
    if not isinstance(info, dict):
        return None, "model get 返回缺少 data.model"
    return info, None


def _download_bytes(url, timeout=120):
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=timeout) as r:
            if r.status_code >= 400:
                return None, None, "HTTP %s" % r.status_code
            raw = b"".join(r.iter_bytes())
            return raw, r.headers.get("content-type") or "", None
    except Exception as e:
        return None, None, "%s: %s" % (type(e).__name__, str(e)[:200])


def _download_any(url):
    """给提示词优化器用的下载器，兼容本地路径与 http(s)"""
    if os.path.isfile(url):
        try:
            raw = Path(url).read_bytes()
            mime = mimetypes.guess_type(url)[0] or "application/octet-stream"
            return raw, mime, None
        except OSError as e:
            return None, None, str(e)
    return _download_bytes(url)


def _save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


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


def _find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj and obj[key]:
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


def _prepare_images(images, project_id, upcli, ctx, state):
    """本地图片上传到 Updream，远程 URL 原样使用"""
    out = []
    for i, item in enumerate(images, 1):
        item = (item or "").strip()
        if not item:
            continue
        if item.startswith(("http://", "https://")):
            out.append(item)
            ctx.log("参考图 %d: 使用远程 URL" % i)
            continue
        if not os.path.isfile(item):
            raise RuntimeError("参考图不存在: %s" % item)
        ext = os.path.splitext(item)[1].lower() or ".png"
        name = "lv_ref_%02d_%s%s" % (i, uuid.uuid4().hex[:8], ext)
        data, err = run_cli(["--project", str(project_id), "asset", "upload", item,
                             "--name", name, "--type", "image"], upcli, timeout=300, ctx=ctx)
        if err:
            raise RuntimeError("参考图 %d 上传失败: %s" % (i, err))
        url = _find_url((data or {}).get("data") or {})
        if not url:
            raise RuntimeError("参考图 %d 上传成功但没找到 URL: %s"
                               % (i, json.dumps(data, ensure_ascii=False)[:300]))
        out.append(url)
        state.setdefault("assets", []).append({"index": i, "local": item, "url": url})
        ctx.log("参考图 %d: 已上传" % i)
    return out


def _create_project(upcli, ctx):
    # 所有任务共用一个固定画布；名称不含密钥/任务号
    name = "Updream Wan3.0 任务池"
    data, _ = run_cli(["project", "list", "--search", name, "--size", "100"],
                      upcli, timeout=60, ctx=ctx)
    for p in (((data or {}).get("data") or {}).get("projects") or []):
        p = p or {}
        if str(p.get("name") or "").strip() == name and p.get("project_id"):
            ctx.log("复用项目: %s (%s)" % (name, p["project_id"]))
            return str(p["project_id"]), name
    data, err = run_cli(["project", "create", "--name", name], upcli, timeout=60, ctx=ctx)
    if err:
        raise RuntimeError("创建项目失败: %s" % err)
    pid = _find_key((data or {}).get("data") or {}, "project_id")
    if not pid:
        pid = _find_key((data or {}).get("data") or {}, "id")
    if not pid:
        raise RuntimeError("项目已创建但没解析到 project id，请用 --project 手动指定")
    ctx.log("已创建项目: %s (%s)" % (name, pid))
    return str(pid), name


def _enhance_one(seg, images, enh_cfg, llm_key, ratio, assets, ctx):
    raw = seg["prompt"]
    final = raw
    if enh_cfg.get("enabled"):
        try:
            new_prompt, _media, err = prompt_enhancer.enhance_prompt(
                raw, images, [], [], enh_cfg, llm_key, _download_any,
                logger=ctx.log, duration=seg["duration"], ratio=ratio,
                extra_instruction=long_video.LONG_VIDEO_ASSET_INSTRUCTION)
        except Exception as e:
            err = "%s: %s" % (type(e).__name__, str(e)[:300])
            new_prompt = None
        if err:
            ctx.log("段 %d 提示词优化失败，使用原文: %s" % (seg["index"], err))
        elif new_prompt:
            final = new_prompt
    if assets:
        final = long_video.apply_asset_binding(final, assets)
    return final


def _wait_task(upcli, project_id, task_id, ctx):
    data, err = run_cli(["--project", str(project_id), "task", "wait", str(task_id),
                         "--wait-timeout", "30m", "--interval", "5s"],
                        upcli, timeout=2400, ctx=ctx)
    if err:
        return None, err
    return (data or {}).get("data") or {}, None


def _generate_segment(seg, prompt, image_urls, args, project_id, idem_key,
                      upcli, work_dir, rh_key, settings, ctx):
    raw_path = os.path.join(work_dir, "raw", "seg_%02d.mp4" % seg["index"])
    os.makedirs(os.path.dirname(raw_path), exist_ok=True)

    params = [
        "--param", "duration=%d" % int(seg["duration"]),
        "--param", "resolution=%s" % args.resolution,
        "--param", "aspect_ratio=%s" % args.ratio,
    ]
    if image_urls:
        params += ["--param", "generate_type=ref2v",
                   "--param", "ref_images=" + json.dumps(image_urls, ensure_ascii=False)]
    else:
        params += ["--param", "generate_type=t2v"]

    cmd = ["--project", str(project_id), "generate", "video", "--new-node",
           "--title", "LV %02d" % seg["index"], "--model", args.model,
           "--prompt", prompt, "--idempotency-key", idem_key,
           "--wait", "--wait-timeout", "30m", "--interval", "5s"] + params
    data, err = run_cli(cmd, upcli, timeout=2400, ctx=ctx)
    if err and "TASK_TIMEOUT" in str(err):
        tid = _find_key((data or {}).get("data") or {}, "task_id")
        if tid:
            ctx.log("段 %d CLI 等待超时，继续等任务 %s" % (seg["index"], tid))
            waited, werr = _wait_task(upcli, project_id, tid, ctx)
            if werr:
                return None, "段 %d 等待任务失败: %s" % (seg["index"], werr)
            data = {"ok": True, "data": waited}
            err = None
    if err:
        # 有些模型不接受显式 generate_type，去掉后重试一次（仍复用幂等键）
        if "generate_type" in str(err).lower():
            ctx.log("段 %d 不接受 generate_type，去掉该参数重试" % seg["index"])
            kept = [p for i, p in enumerate(params)
                    if not (p == "generate_type=ref2v" or p == "generate_type=t2v")]
            cmd2 = ["--project", str(project_id), "generate", "video", "--new-node",
                    "--title", "LV %02d" % seg["index"], "--model", args.model,
                    "--prompt", prompt, "--idempotency-key", idem_key,
                    "--wait", "--wait-timeout", "30m", "--interval", "5s"] + kept
            data, err = run_cli(cmd2, upcli, timeout=2400, ctx=ctx)
    if err:
        return None, "段 %d 生成失败: %s" % (seg["index"], err)

    task = (((data or {}).get("data") or {}).get("task") or {})
    urls = task.get("result_urls") or []
    if not urls:
        return None, "段 %d 任务完成但没有 result_urls" % seg["index"]
    url = urls[0]
    raw, mime, derr = _download_bytes(url, timeout=600)
    if derr:
        return None, "段 %d 下载失败: %s" % (seg["index"], derr)
    if not raw:
        return None, "段 %d 下载为空" % seg["index"]
    with open(raw_path, "wb") as f:
        f.write(raw)
    ctx.log("段 %d 已下载: %s (%d KB)" % (seg["index"], os.path.basename(raw_path),
                                          len(raw) // 1024))

    if not args.no_upscale:
        if not rh_key:
            ctx.log("段 %d 跳过超分：未设置 RUNNINGHUB_API_KEY" % seg["index"])
        else:
            try:
                plan = pr.cloud_upscale_plan({}, args.resolution, seg["duration"])
                key = pr.cloud_upscale_variant_key(plan) if plan else None
                up_id = ""
                if key:
                    up_id = (pr.cloud_upscale_config().get("workflow_ids") or {}).get(key) or ""
                if not plan or not key or not up_id or pr._is_placeholder(up_id):
                    ctx.log("段 %d 跳过超分：当前超分方案未配置完整" % seg["index"])
                else:
                    rh_base = settings.get("runninghub_url", "https://www.runninghub.cn")
                    uerr = pr._long_video_upscale_file(rh_base, rh_key, key, plan, raw_path)
                    if uerr:
                        ctx.log("段 %d 超分失败，使用原片: %s" % (seg["index"], uerr))
                    else:
                        ctx.log("段 %d 超分完成" % seg["index"])
            except Exception as e:
                ctx.log("段 %d 超分异常，使用原片: %s" % (seg["index"], e))

    return Path(raw_path).as_uri(), None


def _copy_file_uri(uri, dest):
    path = url2pathname(urlparse(uri).path) if uri.startswith("file:") else uri
    try:
        shutil.copyfile(path, dest)
        return None
    except OSError as e:
        return str(e)


def _upload_final(final_path, project_id, upcli, ctx, ratio, make_node=True):
    if not os.path.isfile(final_path):
        return None, None, "成片不存在: %s" % final_path
    name = "长视频成片_%s.mp4" % datetime.now().strftime("%m%d_%H%M%S")
    data, err = run_cli(["--project", str(project_id), "asset", "upload", final_path,
                         "--name", name, "--type", "video"], upcli, timeout=1200, ctx=ctx)
    if err:
        return None, None, "成片上传失败: %s" % err
    url = _find_url((data or {}).get("data") or {})
    if not url:
        return None, None, "成片上传成功但没解析到 URL"
    node_id = None
    if make_node:
        nd, nerr = run_cli(["--project", str(project_id), "node", "create",
                            "--type", "video", "--title", name,
                            "--video-url", url, "--ratio", ratio],
                           upcli, timeout=120, ctx=ctx)
        if nerr:
            ctx.log("成片画布节点创建失败（素材已上传）: %s" % nerr)
        else:
            node_id = _find_key((nd or {}).get("data") or {}, "node_id")
            if not node_id:
                node_id = _find_key((nd or {}).get("data") or {}, "id")
    return url, node_id, None


def _resolve_rh_key(env_name):
    """RunningHub Key：优先环境变量，其次 ~/.runninghub/keys.json 的 consumer/default"""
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
                    return val, "file:" + path + "#" + name
        except (OSError, ValueError):
            pass
    return "", "none"


def _parse_segments_file(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    segs = data.get("segments") if isinstance(data, dict) else data
    assets = data.get("assets") if isinstance(data, dict) else {}
    out = []
    for i, s in enumerate(segs or [], 1):
        out.append({"index": int(s.get("index") or i),
                    "duration": int(s.get("duration") or 5),
                    "prompt": s.get("prompt") or ""})
    return out, {int(k): v for k, v in (assets or {}).items()}


def main():
    ap = argparse.ArgumentParser(description="Updream Wan3.0 独立长视频流水线")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--prompt", "-p", help="长视频剧本/提示词")
    src.add_argument("--prompt-file", help="从文件读取长视频剧本")
    src.add_argument("--segments-json", help="直接读取已拆好的 segments JSON（跳过拆段）")
    ap.add_argument("--images", action="append", default=[],
                    help="参考图，可重复；支持本地路径或 http(s) URL")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--resolution", default="720P", choices=["480P", "720P", "1080P"])
    ap.add_argument("--ratio", default="16:9")
    ap.add_argument("--max-total", type=int, default=90)
    ap.add_argument("--max-segments", type=int, default=50)
    ap.add_argument("--concurrency", type=int, default=2)
    ap.add_argument("--enhance-concurrency", type=int, default=2)
    ap.add_argument("--project", default="", help="复用已有项目 ID；不填则新建")
    ap.add_argument("--output", default="", help="最终 mp4 路径")
    ap.add_argument("--work-dir", default="",
                    help="工作目录；默认 data\\outputs\\longvideo\\cli\\<id>")
    ap.add_argument("--updream", default=DEFAULT_UPDREAM, help="updream CLI 路径")
    ap.add_argument("--rh-key-env", default="RUNNINGHUB_API_KEY", help="RunningHub Key 环境变量名")
    ap.add_argument("--no-enhance", action="store_true", help="跳过提示词优化")
    ap.add_argument("--no-upscale", action="store_true", help="跳过超分")
    ap.add_argument("--no-node", action="store_true", help="成片只上传素材，不建画布节点")
    ap.add_argument("--dry-run", action="store_true", help="只拆段和优化，不生成、不扣积分")
    ap.add_argument("--yes", action="store_true", help="确认提交付费生成")
    args = ap.parse_args()

    if not os.path.isfile(args.updream):
        print("找不到 updream CLI: %s" % args.updream)
        print("请先安装并登录，见 https://www.bilibili.com/aka/cli/")
        return 2
    p = subprocess.run([args.updream, "auth", "status"], capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        print("updream CLI 未登录或密钥无效：")
        print((p.stdout or p.stderr or "").strip()[:500])
        return 3

    prompt = args.prompt or ""
    if args.prompt_file:
        prompt = Path(args.prompt_file).read_text(encoding="utf-8-sig")
    if not args.segments_json and not (prompt or "").strip():
        print("提示词为空")
        return 2

    task_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    work_dir = args.work_dir or os.path.join(DEFAULT_LONGVIDEO_DIR, task_id)
    os.makedirs(os.path.join(work_dir, "raw"), exist_ok=True)
    os.makedirs(os.path.join(work_dir, "prompts"), exist_ok=True)
    ctx = _Ctx(work_dir)
    ctx.log("工作目录: " + work_dir)

    model_info, merr = _model_info(args.updream, args.model, ctx)
    if merr:
        ctx.log("读取模型参数失败: " + merr)
        return 4
    durations = [int(x) for x in (model_info.get("durations") or [])]
    if args.resolution not in (model_info.get("resolutions") or []):
        ctx.log("模型 %s 不支持分辨率 %s，可选: %s"
                % (args.model, args.resolution, model_info.get("resolutions")))
        return 4
    if args.ratio not in (model_info.get("aspect_ratios") or []):
        ctx.log("模型 %s 不支持画幅 %s，可选: %s"
                % (args.model, args.ratio, model_info.get("aspect_ratios")))
        return 4
    ref_max = ((((model_info.get("operation_constraints") or {})
                 .get("reference_to_video") or {}).get("images") or {}).get("max"))
    if ref_max is not None and len(args.images) > int(ref_max):
        ctx.log("参考图 %d 张，%s 最多支持 %s 张" % (len(args.images), args.model, ref_max))
        return 4
    ctx.log("模型: %s | 时长档: %s..%s | 分辨率: %s | 参考图上限: %s"
            % (args.model, durations[0] if durations else "?",
               durations[-1] if durations else "?", args.resolution, ref_max))

    settings = pr.get_settings()
    long_cfg = long_video.long_video_config(settings)
    long_cfg["max_total_seconds"] = args.max_total
    long_cfg["max_segments"] = args.max_segments
    long_cfg["concurrency"] = max(1, min(args.concurrency, 10))
    _ff = long_video.find_ffmpeg(settings)
    ffmpeg = _ff[0] if isinstance(_ff, tuple) else _ff

    enh_cfg = dict(settings.get("prompt_enhancer_cloud") or {})
    if args.no_enhance:
        enh_cfg["enabled"] = False
    llm_key, key_src = prompt_enhancer._resolve_llm_key(
        enh_cfg, fallback=os.environ.get(args.rh_key_env, "").strip() or None)
    rh_key, rh_src = _resolve_rh_key(args.rh_key_env)
    if rh_src != "none":
        ctx.log("RunningHub Key 来源: %s" % rh_src)

    state = {"task_id": task_id, "created_at": _now(), "model": args.model,
             "resolution": args.resolution, "ratio": args.ratio,
             "work_dir": work_dir, "status": "initializing",
             "segments": [], "assets": []}
    state_path = os.path.join(work_dir, "state.json")

    if args.segments_json:
        segments, assets = _parse_segments_file(args.segments_json)
        warnings = []
        ctx.log("使用现成分段: %d 段" % len(segments))
    else:
        if not llm_key:
            ctx.log("缺少拆段 LLM Key：请设置 RUNNINGHUB_ENTERPRISE_KEY，"
                    "或在 settings.prompt_enhancer_cloud 填 api_key")
            return 5
        ctx.log("开始拆段（LLM Key 来源: %s）" % key_src)
        segments, assets, warnings, serr = long_video.split_prompt(
            prompt, long_cfg, enh_cfg, llm_key, logger=ctx.log, logger_detail=None)
        if serr:
            ctx.log("拆段失败: " + serr)
            return 5
    for w in warnings or []:
        ctx.log("拆段告警: " + w)
    total = sum(int(s["duration"]) for s in segments)
    if total > args.max_total:
        ctx.log("拆段总时长 %ds 超过上限 %ds" % (total, args.max_total))
        return 5
    if durations:
        bad = [s["index"] for s in segments if int(s["duration"]) not in durations]
        if bad:
            ctx.log("分段 %s 的时长不在 %s 的合法档位内: %s"
                    % (bad, args.model, durations))
            return 5
    ctx.log("拆段完成: %d 段 / 共 %ds" % (len(segments), total))
    if assets:
        ctx.log("资产对照: " + long_video.build_asset_legend(assets))

    if not assets and re.search(r"参考图\s*\d+", prompt):
        ctx.log("告警: 原文有参考图标记，但拆段没有输出 ASSETS 行，人物绑定可能不稳定")

    # 逐段优化
    finals = {}
    lock = threading.Lock()

    def _enh(seg):
        final = _enhance_one(seg, args.images, enh_cfg, llm_key, args.ratio, assets, ctx)
        with lock:
            finals[seg["index"]] = final
        ctx.log("段 %d 优化完成: %d 字" % (seg["index"], len(final)))
        try:
            with open(os.path.join(work_dir, "prompts", "seg_%02d.txt" % seg["index"]),
                      "w", encoding="utf-8") as f:
                f.write("=== RAW ===\n%s\n\n=== FINAL ===\n%s\n"
                        % (seg["prompt"], final))
        except OSError:
            pass

    if enh_cfg.get("enabled"):
        with ThreadPoolExecutor(max_workers=max(1, min(args.enhance_concurrency,
                                                      len(segments)))) as ex:
            list(ex.map(_enh, segments))
    else:
        for s in segments:
            finals[s["index"]] = long_video.apply_asset_binding(s["prompt"], assets)

    state["segments"] = [{"index": s["index"], "duration": s["duration"],
                          "prompt": finals.get(s["index"], s["prompt"])}
                         for s in segments]
    state["total_seconds"] = total
    state["status"] = "enhanced"
    _save_json(state_path, state)

    if args.dry_run:
        ctx.log("dry-run 结束：未创建项目、未生成、未扣积分")
        print(json.dumps({"ok": True, "dry_run": True, "segments": state["segments"],
                          "work_dir": work_dir, "state": state_path},
                         ensure_ascii=False, indent=2))
        return 0
    if not args.yes:
        ctx.log("已生成分段与优化文案；确认付费生成请加 --yes")
        print(json.dumps({"ok": False, "need_confirm": True, "segments": len(segments),
                          "total_seconds": total, "work_dir": work_dir,
                          "state": state_path}, ensure_ascii=False, indent=2))
        return 6

    # 项目与参考图
    project_id = args.project.strip()
    if project_id:
        ctx.log("复用项目: %s" % project_id)
    else:
        try:
            project_id, _name = _create_project(args.updream, ctx)
        except RuntimeError as e:
            ctx.log(str(e))
            return 7
    state["project_id"] = str(project_id)
    state["status"] = "preparing"
    _save_json(state_path, state)

    try:
        image_urls = _prepare_images(args.images, project_id, args.updream, ctx, state)
    except RuntimeError as e:
        ctx.log(str(e))
        state["status"] = "failed"
        state["error"] = str(e)
        _save_json(state_path, state)
        return 7
    if image_urls:
        ctx.log("参考图就绪: %d 张" % len(image_urls))

    # 逐段生成
    idem = {s["index"]: uuid.uuid4().hex for s in segments}
    state["idempotency"] = idem
    state["status"] = "generating"
    _save_json(state_path, state)

    def _produce(seg):
        idx = seg["index"]
        url, err = _generate_segment(
            seg, finals.get(idx, seg["prompt"]), image_urls, args, project_id,
            idem[idx], args.updream, work_dir, rh_key, settings, ctx)
        with STATE_LOCK:
            for item in state["segments"]:
                if item["index"] == idx:
                    item["status"] = "done" if url else "failed"
                    item["error"] = err or ""
                    break
            _save_json(state_path, state)
        return url, err

    final_path = args.output or os.path.join(work_dir, "final.mp4")
    result = long_video.run_job(
        task_id, segments, long_cfg, work_dir, final_path,
        _produce, _copy_file_uri,
        log_info=ctx.log, log_debug=None, log_error=ctx.log,
        on_progress=lambda done, total_n, stage: ctx.log(
            "进度: %d/%d %s" % (done, total_n, stage or "")),
        ffmpeg_path=ffmpeg)

    if not result.get("ok"):
        ctx.log("任务失败: %s" % result.get("error"))
        state["status"] = "failed"
        state["error"] = result.get("error")
        _save_json(state_path, state)
        print(json.dumps({"ok": False, "error": result.get("error"),
                          "work_dir": work_dir, "state": state_path,
                          "segments": result.get("segments")},
                         ensure_ascii=False, indent=2))
        return 8

    ctx.log("拼接完成: " + final_path)
    asset_url, node_id, uerr = _upload_final(
        final_path, project_id, args.updream, ctx, args.ratio,
        make_node=not args.no_node)
    if uerr:
        ctx.log(uerr)
    state["status"] = "done"
    state["final_path"] = final_path
    state["asset_url"] = asset_url or ""
    state["node_id"] = node_id or ""
    _save_json(state_path, state)
    print(json.dumps({"ok": True, "project_id": str(project_id),
                      "local_path": final_path, "asset_url": asset_url or "",
                      "node_id": node_id or "", "segments": len(segments),
                      "total_seconds": total, "work_dir": work_dir,
                      "state": state_path}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
