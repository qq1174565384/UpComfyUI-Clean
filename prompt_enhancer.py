# -*- coding: utf-8 -*-
"""H3 提示词优化模块

调用 RunningHub LLM（OpenAI 兼容）对 UPdream 传来的分镜/人设词做改写，
同时把参考图以多模态方式一起送给模型，让提示词能准确绑定资产。

规则文件（prompt_rules_video.md / prompt_rules_video_en.md）支持热加载：
改完下一次请求就生效，不用重启。
"""

import base64
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time

import httpx

from updream_core import paths as _paths

_HERE = os.path.dirname(os.path.abspath(__file__))

_rules_cache = {"path": "", "mtime": 0.0, "text": ""}

# 由调用方注入的日志函数（避免反向 import 主模块）
_logger = None          # 控制台摘要日志
_logger_detail = None   # 文件细节日志


def _log(msg):
    """细节日志 -> 只写文件，不打扰控制台"""
    if _logger_detail:
        _logger_detail(msg)
    else:
        print("[enhancer] " + msg)


def _log_summary(msg):
    """摘要日志 -> 控制台"""
    if _logger:
        _logger(msg)
    else:
        print("[enhancer] " + msg)


def _load_rules(cfg):
    """读取规则文件，按 mtime 热加载"""
    path = cfg.get("rules_file") or "prompt_rules_video.md"
    if not os.path.isabs(path):
        path = os.path.join(_HERE, path)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None, "找不到提示词规则文件: %s" % path
    if _rules_cache["path"] != path or _rules_cache["mtime"] != mtime:
        try:
            with open(path, "r", encoding="utf-8") as f:
                _rules_cache["text"] = f.read()
            _rules_cache["path"] = path
            _rules_cache["mtime"] = mtime
            _log("[Enhancer] 已加载规则文件 (%d 字符)" % len(_rules_cache["text"]))
        except OSError as e:
            return None, "读取规则文件失败: %s" % e
    return _rules_cache["text"], None


def _to_data_uri(raw, max_side=1024, quality=85):
    """把图片降采样成 JPEG data URI（控制送给 LLM 的体积）"""
    from PIL import Image
    img = Image.open(io.BytesIO(raw))
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    elif img.mode == "L":
        img = img.convert("RGB")
    w, h = img.size
    longest = max(w, h)
    if longest > max_side:
        scale = float(max_side) / float(longest)
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return "data:image/jpeg;base64," + b64


def _mask(key):
    if not key:
        return "(空)"
    if len(key) <= 8:
        return "****"
    return key[:4] + "****" + key[-4:]


def _resolve_llm_key(cfg, fallback=None):
    """解析 LLM 专用 Key（企业 Key）

    优先级: 配置 api_key > 环境变量 > keys.json > 请求头传入的 Key
    """
    key = (cfg.get("api_key") or "").strip()
    if key:
        return key, "config"

    # 自定义端点明确关闭环境 Key 回退，避免把 RunningHub Key 发给别的服务
    if cfg.get("allow_env_key") is False:
        return None, None

    if os.environ.get("UPDREAM_PORTABLE_ISOLATED") == "1":
        # 初始化包只使用界面里显式填写的 Key 或请求头带来的 Key
        if fallback:
            return fallback, "request-header"
        return None, None

    env_name = cfg.get("api_key_env") or "RUNNINGHUB_LLM_KEY"
    for name in (env_name, "RUNNINGHUB_ENTERPRISE_KEY"):
        val = os.environ.get(name, "").strip()
        if val:
            return val, "env:" + name

    keys_file = cfg.get("keys_file") or "~/.runninghub/keys.json"
    keys_file = os.path.expanduser(keys_file)
    if os.path.exists(keys_file):
        try:
            with open(keys_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            name = cfg.get("keys_name") or "enterprise"
            val = (data.get(name) or "").strip()
            if val:
                return val, "file:" + keys_file
        except Exception as e:
            _log("[Enhancer] 读取 LLM Key 文件失败: %s" % e)

    if fallback:
        return fallback, "request-header"
    return None, None


def _clean_text(text):
    """去掉模型偶尔加的 ``` 围栏"""
    text = (text or "").strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    return text


# 统一追加到规则末尾，避免规则文件里「可以追问」之类的指令让模型输出对话
OUTPUT_CONTRACT = """
## 输出硬约束（最高优先级，覆盖以上任何冲突规则）
1. 只输出最终优化结果正文，不输出任何对话内容。
2. 禁止问候、确认、道歉、解释、分析、思路、自我评价、注意事项、总结、征求同意。
3. 禁止提问或请求补充信息：即使描述不完整，也按最合理的方式补全后直接输出。
4. 禁止「好的」「以下是」「优化后的提示词」等前缀，禁止 Markdown 代码块，禁止用引号包裹整段结果。
5. 第一行就是结果正文。
"""

_META_LINE_RE = re.compile(
    r"^(?:好的|好|可以|当然|没问题|明白|收到|以下是|以下为|这是|下面是|"
    r"根据你的要求|根据你提供的|根据你的描述|已按|已为你|为你|我为你|优化后|改写后)")
_META_LINE_EN_RE = re.compile(
    r"^(?:sure|certainly|of course|okay|ok|here(?:'s| is| are)|below is|"
    r"the following is|optimized prompt|enhanced prompt|translated prompt)\b", re.I)
_META_TAIL_RE = re.compile(
    r"^(?:let me know|hope (?:this|that)|feel free|if you(?:'d| would) like|"
    r"would you like|anything else|需要我|如需|如果你需要|希望这)", re.I)
_HEADING_RE = re.compile(r"^#{1,6}\s*")
_QUOTE_PAIRS = (("“", "”"), ("「", "」"), ('"', '"'), ("'", "'"))


def _is_meta_line(head):
    if _HEADING_RE.match(head) and len(head) <= 60:
        return True
    lowered = head.lower()
    if _META_LINE_RE.match(head) and (
            head.endswith(("：", ":")) or "优化" in head or "改写" in head
            or "提示词" in head or len(head) <= 30):
        return True
    if _META_LINE_EN_RE.match(head) and (
            head.endswith(":") or "prompt" in lowered or len(head) <= 60):
        return True
    return False


def _strip_meta(text):
    """去掉对话式前言/结尾、Markdown 标题和整体包裹的引号"""
    text = (text or "").strip()
    if not text:
        return text
    lines = text.splitlines()
    removed = 0
    while lines and removed < 3:
        head = lines[0].strip()
        if not head:
            lines.pop(0)
            continue
        if _is_meta_line(head):
            lines.pop(0)
            removed += 1
            continue
        break
    removed = 0
    while lines and removed < 2:
        tail = lines[-1].strip()
        if not tail:
            lines.pop()
            continue
        if _META_TAIL_RE.match(tail) and len(tail) <= 120:
            lines.pop()
            removed += 1
            continue
        if len(tail) <= 120 and re.match(r"^[（(].*[？?][）)]$", tail):
            lines.pop()
            removed += 1
            continue
        break
    text = "\n".join(lines).strip()
    for left, right in _QUOTE_PAIRS:
        if len(text) > 2 and text.startswith(left) and text.endswith(right):
            text = text[1:-1].strip()
            break
    return text


def _sanitize_text(text):
    return _strip_meta(_clean_text(text))


def _looks_like_question(text):
    """判断输出是不是只有一句追问（这种情况要重试而不是当结果返回）"""
    value = (text or "").strip()
    if not value or "\n" in value or len(value) > 200:
        return False
    return value.endswith(("？", "?"))


def _rules_with_contract(rules):
    return (rules or "").rstrip() + "\n" + OUTPUT_CONTRACT


def _comfy_upload_image(base, raw, idx, max_side):
    """把参考图压到 max_side 内再上传 ComfyUI，返回 LoadImage 可用的文件名"""
    from PIL import Image
    img = Image.open(io.BytesIO(raw))
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    name = "updream_enh_%d_%d.jpg" % (idx, int(time.time() * 1000))
    try:
        r = httpx.post(base + "/upload/image",
                       files={"image": (name, buf.getvalue(), "image/jpeg")},
                       data={"overwrite": "true", "type": "input"}, timeout=60)
    except Exception as e:
        return None, "上传参考图%d失败: %s: %s" % (idx, type(e).__name__, str(e)[:200])
    if r.status_code >= 400:
        return None, "上传参考图%d失败 HTTP %s: %s" % (idx, r.status_code, r.text[:200])
    try:
        data = r.json()
    except Exception:
        return None, "上传参考图%d返回非 JSON" % idx
    return data.get("name") or data.get("filename"), None


def _comfy_generate(cfg, system_prompt, user_text, images=None, downloader=None):
    """在本地 ComfyUI 里跑 Qwen3-VL（AILab_QwenVL），可带参考图"""
    base = (cfg.get("comfyui_url") or "http://127.0.0.1:8188").rstrip("/")
    wf_path = cfg.get("comfyui_workflow") or "workflows/workflow_prompt_qwen3vl_api.json"
    if not os.path.isabs(wf_path):
        wf_path = os.path.join(_HERE, wf_path)
    try:
        with open(wf_path, "r", encoding="utf-8") as f:
            wf = json.load(f)
    except OSError as e:
        return None, "读取本地 Qwen3-VL 工作流失败: %s" % e

    node_id = str(cfg.get("comfyui_node") or "2")
    inputs = (wf.get(node_id) or {}).get("inputs")
    if not isinstance(inputs, dict):
        return None, "本地 Qwen3-VL 工作流缺少节点 %s" % node_id

    # QwenVL 节点一次接收一张图：取第一张有效参考图
    used_image = None
    for idx, url in enumerate(images or [], 1):
        if not url or not str(url).startswith(("http://", "https://", "inline://")):
            continue
        if not downloader:
            return None, "本地 Qwen3-VL 缺少参考图下载器"
        raw, ctype, derr = downloader(url)
        if derr:
            return None, "优化提示词时下载参考图%d失败: %s" % (idx, derr)
        try:
            name, uerr = _comfy_upload_image(
                base, raw, idx, int(cfg.get("max_image_side", 1024)))
        except Exception as e:
            return None, "参考图%d无法解码: %s" % (idx, str(e)[:150])
        if uerr:
            return None, uerr
        wf.setdefault("1", {"class_type": "LoadImage", "inputs": {}})
        wf["1"]["inputs"]["image"] = name
        inputs["image"] = ["1", 0]
        used_image = name
        break

    if not used_image:
        inputs.pop("image", None)
        wf.pop("1", None)

    inputs["custom_prompt"] = ((system_prompt or "").strip()
                               + "\n\n【本次任务】\n" + user_text)
    inputs["model_name"] = cfg.get("qwen3vl_model") or "Qwen3-VL-4B-Instruct"
    inputs["quantization"] = cfg.get("qwen3vl_quantization") or "None (FP16)"
    inputs["max_tokens"] = int(cfg.get("comfyui_max_length", 2048))
    inputs["keep_model_loaded"] = bool(cfg.get("qwen3vl_keep_loaded", False))
    inputs["seed"] = int(time.time()) & 0x7FFFFFFF

    timeout = float(cfg.get("comfyui_timeout", cfg.get("timeout", 900)))
    try:
        r = httpx.post(base + "/prompt", json={"prompt": wf, "client_id": "updream-enhancer"},
                       timeout=60)
        if r.status_code >= 400:
            return None, "ComfyUI 拒绝任务 HTTP %s: %s" % (r.status_code, r.text[:300])
        pid = r.json().get("prompt_id")
    except Exception as e:
        return None, "连接 ComfyUI 失败: %s: %s" % (type(e).__name__, str(e)[:200])
    if not pid:
        return None, "ComfyUI 未返回 prompt_id"

    started = time.time()
    while time.time() - started < timeout:
        time.sleep(3)
        try:
            h = httpx.get(base + "/history/" + pid, timeout=30).json().get(pid)
        except Exception:
            continue
        if not h:
            continue
        status = (h.get("status") or {}).get("status_str")
        if status == "error":
            return None, "ComfyUI 执行失败: %s" % json.dumps(h.get("status") or {},
                                                             ensure_ascii=False)[:500]
        if status == "success":
            for out in (h.get("outputs") or {}).values():
                vals = out.get("text") if isinstance(out, dict) else None
                if isinstance(vals, list) and vals and isinstance(vals[0], str):
                    return vals[0], None
            return None, "ComfyUI 没有返回文本"
    return None, "本地 Qwen3-VL 超时 (%.0fs)" % timeout


def _enhance_comfyui(prompt, images, videos, audios, cfg, duration=None, ratio=None,
                     downloader=None, extra_instruction=None):
    """本地 ComfyUI Qwen3-VL：规则作 system_prompt，参考图随提示词一起送入模型"""
    rules, err = _load_rules(cfg)
    if err:
        return None, {}, err
    rules = _rules_with_contract(rules)
    if images:
        _log("[Enhancer] 本地 Qwen3-VL 模式：参考图 %d 张，使用第 1 张送进模型" % len(images))
    user_text = _build_user_text(prompt, images, len(videos), len(audios),
                                 duration=duration, ratio=ratio,
                                 extra_instruction=extra_instruction)
    try:
        target_sec = float(duration) if duration not in (None, "") else None
    except (TypeError, ValueError):
        target_sec = None

    started = time.time()
    fix_hint = ""
    last_text = None
    for attempt in (1, 2):
        text, gerr = _comfy_generate(cfg, rules, user_text + fix_hint,
                                     images=images, downloader=downloader)
        if gerr:
            return None, {}, "提示词优化失败: %s" % gerr
        text = _sanitize_text(text)
        if not text:
            return None, {}, "提示词优化失败: 本地 Qwen3-VL 返回空内容"
        last_text = text
        if attempt == 1 and _looks_like_question(text):
            fix_hint = ("\n\n【要求】不要提问、不要请求补充信息，"
                        "直接根据现有信息输出完整的最终结果正文。")
            _log("[Enhancer] 本地模型返回了追问, 带纠正提示重试")
            continue
        segs, total = _sum_segment_seconds(text)
        if target_sec and segs:
            diff = abs(total - target_sec)
            _log("[Enhancer] 本地 Qwen3-VL 段落 %s 合计 %.2fs / 目标 %.2fs (偏差 %.2fs, %d 段)"
                 % (segs, total, target_sec, diff, len(segs)))
            if diff > 0.5 and attempt == 1:
                fix_hint = (
                    "\n\n【上一次输出不合格】你上一版的分段时间码是 %s，合计 %.2f 秒，"
                    "但目标总时长是 %.2f 秒，偏差 %.2f 秒。\n"
                    "请重新输出：所有段落时长之和必须精确等于 %.2f 秒。"
                    % ("、".join("%gs" % v for v in segs), total, target_sec, diff, target_sec)
                )
                _log("[Enhancer] 时长不符, 带纠正提示重试")
                continue
            if diff > 0.5:
                _log_summary("[Enhancer] 警告: 段落合计 %.1fs, 与目标 %.1fs 偏差 %.1fs"
                             % (total, target_sec, total - target_sec))
        elif target_sec:
            _log("[Enhancer] 未解析到时间码段落, 无法校验时长 | 正文 %d 字" % len(text))

        _log_summary("[Enhancer] 本地 Qwen3-VL 优化完成 %.1fs | 原文 %d 字 -> 新文 %d 字"
                     % (time.time() - started, len(prompt), len(text)))
        return text, {}, None
    return last_text, {}, None


_SEG_TIME_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:秒|s|sec|secs|seconds?)\s*[:：]", re.M | re.I)


def _sum_segment_seconds(text):
    """解析行首时间码（如 3.5秒：），返回 (各段时长列表, 合计)"""
    vals = [float(x) for x in _SEG_TIME_RE.findall(text or "")]
    return vals, round(sum(vals), 2)


def _build_user_text(prompt, image_urls, n_videos, n_audios, duration=None, ratio=None,
                     extra_instruction=None):
    n_images = len(image_urls)
    parts = []
    parts.append("【素材清单】")
    if duration:
        try:
            t = float(duration)
            parts.append("目标总时长: %g 秒（镜头切点必须严格递增，并落在 0 到该时长之间；最后一镜延续到片尾）"
                         % t)
        except (TypeError, ValueError):
            parts.append("目标总时长: %s 秒（镜头切点必须严格递增，并落在 0 到该时长之间）" % duration)
    if ratio:
        parts.append("目标画幅: %s（正文里不要写画幅参数）" % ratio)
    parts.append("参考图 %d 张，按顺序对应接口参数：" % n_images)
    for i, url in enumerate(image_urls[:9], 1):
        raw_url = str(url or "")
        if raw_url.startswith("inline://"):
            name = "上传图%d" % i
        else:
            name = raw_url.split("?")[0].rstrip("/").split("/")[-1] or ("图%d" % i)
        parts.append("  参考图%d = <Picture %d> = %s" % (i, i, name))
    if n_videos:
        parts.append("参考视频 %d 个" % n_videos)
    if n_audios:
        parts.append("参考音频 %d 个（按顺序对应 <Audio 1> 起）" % n_audios)
    parts.append("")
    parts.append("【原始剧本】")
    parts.append(prompt.strip())
    if extra_instruction:
        parts.append("")
        parts.append("【补充约束（优先级高于系统规则中冲突的条款）】")
        parts.append(str(extra_instruction).strip())
    parts.append("")
    parts.append("请严格按系统规则输出，不要任何前言或解释。")
    return "\n".join(parts)


def _lmstudio_first_model(base_url, timeout=8, api_key=""):
    """未指定模型时，从 /v1/models 取第一个可用模型 id（支持带 Key 的兼容端点）"""
    try:
        headers = {"Authorization": "Bearer " + api_key} if api_key else {}
        r = httpx.get(base_url.rstrip("/") + "/models", headers=headers, timeout=timeout)
        if r.status_code < 400:
            items = (r.json() or {}).get("data") or []
            for it in items:
                mid = str(it.get("id") or "")
                if mid and "embedding" not in mid.lower():
                    return mid
    except Exception:
        pass
    return ""


# LM Studio 同一时间只允许一个优化请求，避免加载/卸载互相踩踏
_LMSTUDIO_LOCK = threading.Lock()


def _lms_exe(cfg):
    path = str(cfg.get("lms_path") or "").strip()
    if path:
        path = _paths.resolve(path)
        if os.path.isfile(path):
            return path
    if os.environ.get("UPDREAM_PORTABLE_ISOLATED") == "1":
        # 初始化包只使用显式路径，不扫描本机 PATH 与用户目录
        return ""
    found = shutil.which("lms")
    if found:
        return found
    default = os.path.expanduser(r"~\.lmstudio\bin\lms.exe")
    return default if os.path.isfile(default) else ""


def _lms_run(cfg, args, timeout=300):
    exe = _lms_exe(cfg)
    if not exe:
        return -1, "未找到 lms 命令"
    try:
        p = subprocess.run(
            [exe] + args, capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()
    except Exception as e:
        return -1, str(e)


def _lms_model_info(base_url, model):
    api = base_url.rstrip("/")
    if api.endswith("/v1"):
        api = api[:-3]
    try:
        r = httpx.get(api + "/api/v0/models", timeout=5)
        if r.status_code < 400:
            for it in (r.json() or {}).get("data") or []:
                if str(it.get("id") or "") == model:
                    return it
    except Exception:
        pass
    return {}


def _lms_state(base_url, model):
    return str(_lms_model_info(base_url, model).get("state") or "")


def _strip_image_parts(payload):
    """文本模型不支持图片输入：去掉 image_url，避免 mtmd 解码失败"""
    removed = 0
    for msg in payload.get("messages") or []:
        content = msg.get("content")
        if isinstance(content, list):
            kept = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    removed += 1
                else:
                    kept.append(part)
            msg["content"] = kept
    return removed


def _lms_ensure_loaded(base_url, cfg, model):
    """优化前按需加载；已加载/加载中则跳过"""
    if not bool(cfg.get("load_before", True)):
        return
    state = _lms_state(base_url, model)
    # 除“未加载”外的任何状态都视为已在显存/正在加载，避免重复 load
    if state and state.lower() not in ("not-loaded", "not_loaded", "unloaded", "notloaded"):
        return
    ctx = int(cfg.get("context") or 8192)
    ttl = int(cfg.get("ttl") or 0)
    args = ["load", model, "-y", "-c", str(ctx)]
    gpu = str(cfg.get("gpu") or "").strip()
    if gpu:
        args += ["--gpu", gpu]
    if ttl > 0:
        args += ["--ttl", str(ttl)]
    _log("[Enhancer] LM Studio 按需加载: %s（context=%d, ttl=%ss）" % (model, ctx, ttl))
    rc, out = _lms_run(cfg, args, timeout=300)
    if rc == 0:
        _log("[Enhancer] LM Studio 模型已加载: %s" % model)
    else:
        _log("[Enhancer] LM Studio 加载失败(rc=%s)，改由服务自动加载: %s"
             % (rc, out[:200]))


def _lms_unload(cfg, model):
    """优化完成后卸载，把显存让给 ComfyUI"""
    if not bool(cfg.get("unload_after", True)):
        return
    rc, out = _lms_run(cfg, ["unload", model], timeout=120)
    if rc == 0:
        _log("[Enhancer] LM Studio 已卸载 %s，显存已释放" % model)
    else:
        _log("[Enhancer] LM Studio 卸载失败(rc=%s): %s" % (rc, out[:200]))


def _lmstudio_post(base_url, headers, payload, timeout, cfg, model):
    with _LMSTUDIO_LOCK:
        _lms_ensure_loaded(base_url, cfg, model)
        info = _lms_model_info(base_url, model)
        mtype = str(info.get("type") or "").lower()
        if mtype and mtype not in ("vlm", "vision", "multimodal"):
            removed = _strip_image_parts(payload)
            if removed:
                _log("[Enhancer] LM Studio 模型 %s 不是视觉模型（type=%s），已忽略 %d 张参考图"
                     % (model, mtype, removed))
        try:
            return httpx.post(base_url + "/chat/completions", headers=headers,
                              json=payload, timeout=timeout)
        finally:
            _lms_unload(cfg, model)


def enhance_prompt(prompt, images, videos, audios, cfg, api_key, downloader,
                   logger=None, duration=None, ratio=None, logger_detail=None,
                   extra_instruction=None):
    """调用 LLM 把剧本转成奇点漫剧 SeeDance2.0 分镜格式

    参数:
        prompt     原始剧本 / 自然语言描述
        images     参考图 URL 列表（按顺序对应 图1..图N）
        videos     参考视频 URL 列表
        audios     参考音频 URL 列表
        cfg        workflows.json 里的 settings.prompt_enhancer_cloud / prompt_enhancer_local
        api_key    请求头带来的 Key（仅作 LLM Key 缺失时的兜底；视频提交仍用原 Key）
        downloader 下载函数，签名 (url) -> (bytes, ctype, err)
        logger     控制台摘要日志函数
        duration   目标时长（秒），用于对齐分镜时间戳
        ratio      目标画幅，如 9:16
        logger_detail 文件细节日志函数
    """
    global _logger, _logger_detail
    if logger:
        _logger = logger
    if logger_detail:
        _logger_detail = logger_detail
    if not (prompt or "").strip():
        return prompt, {}, None

    if (cfg.get("backend") or "").strip().lower() == "comfyui":
        _log_summary("[Enhancer] 已收到任务，本地 Qwen3-VL 优化中（首次要加载本地视觉模型，可能需要 1~2 分钟）| 原文 %d 字"
                     % len(prompt))
        return _enhance_comfyui(prompt, images, videos, audios, cfg,
                                duration=duration, ratio=ratio, downloader=downloader,
                                extra_instruction=extra_instruction)

    is_lmstudio = (cfg.get("backend") or "").strip().lower() == "lmstudio"
    is_local_lmstudio = False
    if is_lmstudio:
        base_url = (cfg.get("base_url") or "http://127.0.0.1:1234/v1").rstrip("/")
        is_local_lmstudio = ("127.0.0.1:1234" in base_url or "localhost:1234" in base_url)
        if is_local_lmstudio:
            _log_summary("[Enhancer] 已收到任务，本地 LM Studio 优化中 | %s | 原文 %d 字"
                         % (base_url, len(prompt)))
        else:
            _log_summary("[Enhancer] 已收到任务，OpenAI 兼容端点优化中 | %s | 原文 %d 字"
                         % (base_url, len(prompt)))
        llm_key = cfg.get("api_key") or "lm-studio"
        key_src = "LM Studio 本地" if is_local_lmstudio else "OpenAI 兼容端点"
    else:
        _log_summary("[Enhancer] 已收到任务，云端 RunningHub LLM 优化中（约 5~20 秒）| 原文 %d 字"
                     % len(prompt))
        # LLM 专用 Key（企业 Key）与视频生成 Key 分离
        llm_key, key_src = _resolve_llm_key(cfg, fallback=api_key)
        if not llm_key:
            if os.environ.get("UPDREAM_PORTABLE_ISOLATED") == "1":
                return None, {}, "未配置 RunningHub LLM Key：请在设置中填写 API Key（初始化包不会读取本机密钥）"
            return None, {}, "未配置 LLM 专用 Key：请在 settings.prompt_enhancer_cloud 填 api_key，或设置环境变量 RUNNINGHUB_ENTERPRISE_KEY，或在 ~/.runninghub/keys.json 写入 enterprise"
        base_url = (cfg.get("base_url") or "https://llm.runninghub.cn/v1").rstrip("/")
    _log("[Enhancer] LLM Key 来源: %s (%s)" % (key_src, _mask(llm_key)))

    rules, err = _load_rules(cfg)
    if err:
        return None, {}, err
    rules = _rules_with_contract(rules)

    media_cache = {}
    valid_images = []
    image_parts = []
    max_images = int(cfg.get("max_images", 6))
    max_side = int(cfg.get("max_image_side", 1024))

    for idx, url in enumerate(images[:max_images], 1):
        if not url or not str(url).startswith(("http://", "https://", "inline://")):
            continue
        raw, ctype, derr = downloader(url)
        if derr:
            return None, {}, "优化提示词时下载参考图%d失败: %s" % (idx, derr)
        media_cache[url] = (raw, ctype or "image/png")
        try:
            uri = _to_data_uri(raw, max_side)
        except Exception as e:
            return None, {}, "参考图%d无法解码: %s" % (idx, str(e)[:150])
        valid_images.append(url)
        image_parts.append({"type": "image_url", "image_url": {"url": uri}})

    user_content = [{
        "type": "text",
        "text": _build_user_text(prompt, valid_images, len(videos), len(audios),
                                 duration=duration, ratio=ratio,
                                 extra_instruction=extra_instruction),
    }] + image_parts

    model_name = cfg.get("model") or ""
    if not model_name and is_lmstudio:
        model_name = _lmstudio_first_model(base_url, api_key=llm_key)
        if model_name:
            _log("[Enhancer] 未指定模型，自动使用: %s" % model_name)
    if not model_name:
        model_name = "deepseek/deepseek-v4.1-flash"

    def _cfg_num(key, default, cast=float):
        """配置里显式写成 null / 空串时回退默认值，避免 float(None)。"""
        value = cfg.get(key)
        if value is None or value == "":
            return cast(default)
        try:
            return cast(value)
        except (TypeError, ValueError):
            return cast(default)

    payload = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": rules},
            {"role": "user", "content": user_content},
        ],
        "temperature": _cfg_num("temperature", 0.7),
        "max_tokens": _cfg_num("max_tokens", 8000, int),
        "stream": False,
    }
    if is_local_lmstudio:
        # LM Studio 默认关闭思考，避免 reasoning 吃掉上下文导致正文为空
        payload["reasoning_effort"] = cfg.get("reasoning_effort") or "none"
    headers = {"Authorization": "Bearer " + (llm_key or ""), "Content-Type": "application/json"}
    timeout = _cfg_num("timeout", 180)

    started = time.time()
    last_err = ""
    base_max_tokens = int(payload["max_tokens"])
    time_retry_used = False
    question_retry_used = False
    try:
        target_sec = float(duration) if duration not in (None, "") else None
    except (TypeError, ValueError):
        target_sec = None

    for attempt in range(1, 3):
        if attempt == 2:
            # 云端推理模型可能把预算耗在 reasoning 上, 重试时自动翻倍；
            # LM Studio 受本地上下文限制，不翻倍
            payload["max_tokens"] = (base_max_tokens if is_local_lmstudio
                                     else min(base_max_tokens * 2, 32000))
            _log("[Enhancer] 第2次尝试, max_tokens=%d" % payload["max_tokens"])
        try:
            if is_local_lmstudio:
                resp = _lmstudio_post(base_url, headers, payload, timeout,
                                      cfg, model_name)
            else:
                resp = httpx.post(base_url + "/chat/completions", headers=headers,
                                  json=payload, timeout=timeout)
            if resp.status_code >= 400:
                last_err = "LLM 返回 HTTP %s: %s" % (resp.status_code, resp.text[:300])
                if is_local_lmstudio and ("terminated" in last_err or "unloaded" in last_err):
                    last_err += ("（LM Studio 模型被终止/卸载：多为显存或 KV cache 不足，"
                                 "或多个请求并发；请换小模型，或在 LM Studio 将最大并发预测设为 1）")
                if resp.status_code in (400, 401, 403, 404):
                    break
                continue
            data = resp.json()
            choices = data.get("choices") or []
            msg = (choices[0].get("message") or {}) if choices else {}
            text = _sanitize_text((msg.get("content") or "").strip())
            if not text:
                finish = choices[0].get("finish_reason") if choices else None
                usage = data.get("usage") or {}
                reasoning_len = len(msg.get("reasoning_content") or "")
                last_err = ("LLM 返回空内容 (finish_reason=%s, completion_tokens=%s, reasoning长度=%d, max_tokens=%s)"
                            % (finish, usage.get("completion_tokens"), reasoning_len,
                               payload.get("max_tokens")))
                _log("[Enhancer] %s | 输入 %d 字" % (last_err, len(prompt)))
                continue

            if attempt == 1 and not question_retry_used and _looks_like_question(text):
                question_retry_used = True
                payload["messages"] = [
                    {"role": "system", "content": rules},
                    {"role": "user", "content": user_content + [{
                        "type": "text",
                        "text": "\n\n【要求】不要提问、不要请求补充信息，"
                                "直接根据现有信息输出完整的最终结果正文。"}]},
                ]
                _log("[Enhancer] 模型返回了追问, 带纠正提示重试")
                continue

            # 时长硬校验: 段落时长之和必须等于目标时长
            segs, total = _sum_segment_seconds(text)
            if target_sec and segs:
                diff = abs(total - target_sec)
                _log("[Enhancer] 段落 %s 合计 %.2fs / 目标 %.2fs (偏差 %.2fs, %d 段, 正文 %d 字)"
                     % (segs, total, target_sec, diff, len(segs), len(text)))
                if diff > 0.5 and not time_retry_used:
                    time_retry_used = True
                    fix_hint = (
                        "\n\n【上一次输出不合格】你上一版的分段时间码是 %s，合计 %.2f 秒，"
                        "但目标总时长是 %.2f 秒，偏差 %.2f 秒。\n"
                        "请重新输出：所有段落时长之和必须精确等于 %.2f 秒；"
                        "段数按剧情需要自由切分（不设上限，允许 0.8-1.5 秒的极短快切）；"
                        "不得丢失任何台词和关键动作。"
                        % ("、".join("%gs" % v for v in segs), total, target_sec, diff, target_sec)
                    )
                    payload["messages"] = [
                        {"role": "system", "content": rules},
                        {"role": "user", "content": user_content + [{"type": "text", "text": fix_hint}]},
                    ]
                    _log("[Enhancer] 时长不符, 带纠正提示重试")
                    continue
                if diff > 0.5:
                    _log_summary("[Enhancer] 警告: 段落合计 %.1fs, 与目标 %.1fs 偏差 %.1fs"
                                 % (total, target_sec, diff))
            elif target_sec:
                _log("[Enhancer] 未解析到时间码段落, 无法校验时长 | 正文 %d 字" % len(text))

            _log_summary("[Enhancer] 优化完成 %.1fs | 原文 %d 字 -> 新文 %d 字 | 参考图 %d 张"
                         % (time.time() - started, len(prompt), len(text), len(image_parts)))
            return text, media_cache, None
        except Exception as e:
            last_err = "%s: %s" % (type(e).__name__, str(e)[:200])
            if attempt < 2:
                time.sleep(2)

    return None, media_cache, "提示词优化失败: %s" % last_err
