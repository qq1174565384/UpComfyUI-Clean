# -*- coding: utf-8 -*-
"""
RunningHub 云端 / 本地 ComfyUI 视频生成中转服务 - Seedance 2.5 协议

云端走 RunningHub 工作流，本地走同款 ComfyUI 工作流；
在 WebUI 里一键切换，UPdream 侧协议与地址完全不变。
可直接连接 UPdream 桌面客户端。

UPdream 配置:
  协议类型: seedance
  生成类型: video
  API-Key : 你的 RunningHub API Key
  API 地址: http://127.0.0.1:8000
  模型    : doubao-seedance-2-5-260628

Web UI: http://127.0.0.1:8000/  (切换工作流)

依赖: pip install httpx
"""

import os
import shutil
import sys
import json
import time
import math
import hashlib
import random
import re
import uuid
import argparse
import subprocess
import threading
from pathlib import Path
from urllib.parse import urlencode, urlparse, parse_qs
from urllib.request import url2pathname
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx


# ============================ 兼容 pythonw ============================

if sys.stdout is None or sys.stderr is None:
    _log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proxy_runninghub.log")
    _log_file = open(_log_path, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = _log_file
    if sys.stderr is None:
        sys.stderr = _log_file

# ============================ 日志 ============================
# 所有运行时数据都放在项目 data 目录，移动整个目录后仍然可用
_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
_CACHE_DIR = os.path.join(_DATA_DIR, "cache")
LONGVIDEO_ROOT = os.path.join(_DATA_DIR, "outputs", "longvideo")
CLOUD_SUBMIT_DEBUG_PATH = os.path.join(_CACHE_DIR, "updream_cloud_submit_last.json")


# ============================ 常量 ============================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# 便携版 Python 的 ._pth 会隔离 sys.path，不包含脚本目录，
# 这里手动补上，保证能 import prompt_enhancer 等同目录模块
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
import long_video  # noqa: E402  长视频模式（拆段/并发生成/拼接）
import updream_wan3  # noqa: E402  Updream CLI wan-3.0 后端
from updream_core import cli_models  # noqa: E402  CLI 模型注册表（8010 配置）
from updream_core import paths as _udpaths  # noqa: E402  可迁移路径
from updream_core import runtime_plan  # noqa: E402  8010 端口级运行时决策
from updream_core import adapters  # noqa: E402  适配器契约（映射/变体/CLI 槽位）
from updream_core import envelope as _envelope  # noqa: E402  标准输出信封（只增不改）
from updream_core import workflow_tuning  # noqa: E402  内置工作流质量/速度调节
from updream_proxy.logs import log_debug, log_info, log_error  # noqa: E402
from updream_proxy.logs import LOG_PATH as _LOG_PATH  # noqa: E402
from updream_proxy.media_math import (  # noqa: E402
    RATIO_MAP, COMFY_RATIO_MAP, COMFY_DEFAULT_MEGAPIXELS,
    COMFY_RESOLUTION_MP_MAP, COMFY_TIER_ALIASES, COMFY_TIER_SHORT_SIDE,
    IMAGE_RATIOS, VIDEO_EXTS, IMAGE_EXTS, MIME_EXT,
    comfy_tier, comfy_aspect, comfy_selector_dims, comfy_target_dims,
    nearest_image_ratio, image_ratio_from_size, image_ratio_from_bytes,
    image_resolution_from_request, image_megapixels,
    size_to_megapixels, resolution_megapixels,
)
from updream_proxy.runninghub_client import (  # noqa: E402
    _safe_json, _rh_headers, _download_media_bytes,
    rh_upload_media, url_to_base64_data_uri, rh_upload_bytes,
    rh_submit_workflow, rh_submit_standard_api,
    MAGI2_SUBMIT_PATH, MAGI2_RATIOS,
    magi2_ratio, magi2_duration, magi2_payload, rh_submit_magi2,
    rh_query_task, AUDIO_EXTS, rh_app_fields, rh_filter_node_info_for_app,
    annotate_video_prompt,
)
WORKFLOWS_FILE = os.environ.get("UPDREAM_CONFIG") or os.path.join(BASE_DIR, "workflows.json")
RULES_HISTORY_DIR = os.path.join(BASE_DIR, "rules_history")
TEMPLATES_DIR = os.path.join(BASE_DIR, "prompt_templates")
UI_LABELS_FILE = os.path.join(BASE_DIR, "ui_labels.json")
LOCAL_MODE_ORDER = ("standard", "ultrafast4v80")
# 仅 8000 云端可选的额外模式：Updream CLI wan-3.0、RunningHub Magi-2
CLOUD_EXTRA_MODES = ("updream_wan3.0", "magi2")
ALL_VIDEO_MODES = LOCAL_MODE_ORDER + CLOUD_EXTRA_MODES
LOCAL_UPSCALE_ORDER = ("off", "rtx", "seedvr2", "relayvsr")
LOCAL_MODE_DEFAULT_LABELS = {
    "standard": "标准（102s）",
    "ultrafast4v80": "H3 UltraFast v80 5步（118s）",
    "updream_wan3.0": "Updream Wan3.0",
    "magi2": "Magi-2 参考生视频",
}
LOCAL_UPSCALE_DEFAULT_LABELS = {
    "off": "关闭",
    "rtx": "RTX 超分补帧",
    "seedvr2": "SeedVR2（3B/7B）",
    "relayvsr": "RelayVSR（2×/4×）",
}
UI_TEXTS_FILE = os.path.join(BASE_DIR, "ui_texts.json")
UI_TEXTS_DEFAULT = {
    "page_title_local_video": "本地视频生成 · H3（ComfyUI）",
    "page_title_local_image": "本地图片生成 · 多模型（ComfyUI）",
    "page_title_cloud_video": "云端视频生成 · H3（RunningHub）",
    "page_title_cloud_image": "云端图片生成 · GPT-Image-2（RunningHub）",
    "current_pipeline": "当前流水线：",
    "comfy_title": "ComfyUI 本地连接",
    "comfy_hint": "保存后立即生效，无需重启。安装路径供一键启动脚本自动拉起 ComfyUI，留空则不自动启动。",
    "comfy_addr": "地址",
    "comfy_port": "端口",
    "comfy_dir": "安装路径",
    "comfy_save": "保存",
    "comfy_test": "测试连接",
    "rules_title": "视频提示词优化",
    "rules_hint": ("模板即当前生效规则：选择即应用，编辑后点「保存」直接更新该模板并生效。"
                   "「新增模板」另存当前内容；「删除模板」移除选中的自定义模板（内置模板不可删）；"
                   "「恢复默认」回到该模板的初始内容并生效。模板和优化引擎由各端口共用。"),
    "rules_title_image": "图片提示词优化",
    "rules_hint_image": ("模板即当前生效规则：选择即应用，编辑后点「保存」直接更新该模板并生效。"
                         "图片优化配置与规则由云端 8002 与本地 8004 共用；"
                         "优化失败会自动回退原文，不影响出图。"),
    "rules_template": "模板",
    "rules_add": "新增模板",
    "rules_delete": "删除模板",
    "rules_rename": "重命名",
    "rules_restore": "恢复默认",
    "rules_save": "保存",
    "cache_clear": "清空提示词缓存",
    "cache_clear_hint": "命中缓存会跳过优化并复用上次 seed；清空后下次重新优化并重新随机",
    "engine_label": "优化引擎",
    "engine_cloud": "云端 RunningHub LLM",
    "engine_local": "本地 Qwen3-VL（ComfyUI）",
    "engine_lmstudio": "本地 LM Studio",
    "engine_hint": "各端口共用，切换后下一个任务生效",
    "model_label": "云端模型",
    "model_hint": "仅云端引擎使用；本地引擎固定 Qwen3-VL-4B / LM Studio 模型",
    "lmstudio_url": "服务地址",
    "lmstudio_model": "模型",
    "lmstudio_model_ph": "留空自动取第一个",
    "lmstudio_unload": "优化后卸载模型（释放显存给 ComfyUI）",
    "lmstudio_save": "保存",
    "lmstudio_hint": "OpenAI 兼容接口；需要视觉模型才能读参考图；保存后下一个任务生效",
    "local_mode_title": "本地视频模式",
    "local_mode_hint": ("标准模式质量最稳；「H3 UltraFast v80 5步」是社区加速版（Spectrum + 4 步 LoRA + 0.2MP 起点，"
                        "收尾仅 Lanczos 对齐，不含 RTX 超分），缺依赖时 ComfyUI 会直接报错。"
                        "括号内为本机 5s 480P 实测耗时。<br>选择写入 <code>settings.local_h3_variant</code>，下次启动保留。"),
    "video_mode_label": "视频模式",
    "wan3_ignore": "忽略 UPdream 分辨率（480P 生成 + RunningHub 超分）",
    "wan3_ignore_hint": ("仅对「Updream Wan3.0」生效：勾选后不读取 UPdream 传入的分辨率，"
                         "固定 480P 生成，完成后强制走 RunningHub 超分；"
                         "不勾选则按 UPdream 传参生成，超分沿用全局超分设置。"),
    "upscale_label": "超分（第二阶段，仅 480P/720P）",
    "upscale_hint": ("生成完成后单独跑，不改主工作流；1080P 参数与 720P 一致。"
                     "RTX 可选补帧/超分并调节点参数；SeedVR2 可选 3B/7B；RelayVSR 可选 2×/4×。"
                     "文案可在 <code>ui_texts.json</code> 修改，保存后刷新本页生效。"),
    "up_rtx_interp": "补帧",
    "up_rtx_sr": "超分",
    "up_rtx_hint": "RTX：可同时勾选补帧与超分；先超分、后补帧，帧率按倍率同步。",
    "up_rtx_interp_title": "RTXVideoFrameGeneration（补帧）",
    "up_generation_type": "generation_type",
    "up_generation_type_hint": "按帧率倍数补帧，或指定相邻两帧之间的时间点",
    "up_multiplier": "multiplier",
    "up_multiplier_hint": "输出帧率倍数，2 表示帧数翻倍",
    "up_timestep": "timestep",
    "up_timestep_hint": "插值位置，0.5 为两帧中点",
    "up_interp_mode": "mode",
    "up_interp_mode_hint": "补帧质量，HIGH 更慢更稳",
    "up_auto_shot": "automatic_shot_change_detection",
    "up_auto_shot_hint": "自动识别镜头切换，避免跨镜头插帧",
    "up_shot_change": "shot_change",
    "up_shot_change_hint": "强制把每一对输入当作镜头切换",
    "up_interp_encoding": "image_encoding",
    "up_encoding_hint": "10-bit 保留更多精度，不改变 SDR/HDR",
    "up_rtx_sr_title": "RTXVideoSuperResolution（超分）",
    "up_resize_type": "resize_type",
    "up_resize_type_hint": "按倍数放大，或指定目标宽高",
    "up_rtx_scale": "scale",
    "up_rtx_scale_hint": "输出尺寸倍数",
    "up_width": "width",
    "up_height": "height",
    "up_width_hint": "目标宽度（64–8192，8 的倍数）",
    "up_height_hint": "目标高度（64–8192，8 的倍数）",
    "up_quality": "quality",
    "up_quality_hint": "超分模型档位；DENOISE/DEBLUR 保持原尺寸",
    "up_strength": "strength",
    "up_strength_hint": "超分效果强度，1 为满强度",
    "up_sr_encoding": "image_encoding",
    "up_seedvr2_hint": "SeedVR2：视频修复模型，先预放大再重建细节。",
    "up_seedvr2_model": "model",
    "up_seedvr2_model_hint": "3B 更快，7B 质量更高",
    "up_seedvr2_scale": "scale（预放大倍率）",
    "up_seedvr2_scale_hint": "送入 SeedVR2 前的预放大倍率",
    "up_color_correction": "color_correction_method",
    "up_color_correction_hint": "与原始帧的色彩对齐方式，lab 最忠实",
    "up_temporal_overlap": "temporal_overlap",
    "up_temporal_overlap_hint": "切片间重叠的 latent 帧，减少接缝",
    "up_chunking_mode": "chunking_mode",
    "up_chunking_mode_hint": "auto 按显存自动切片，manual 固定帧数",
    "up_frames_per_chunk": "frames_per_chunk（4n+1）",
    "up_frames_per_chunk_hint": "每片帧数，需为 4n+1",
    "up_relayvsr_hint": "RelayVSR：扩散式视频超分，variant 决定输出倍率。",
    "up_relay_variant": "variant",
    "up_relay_variant_hint": "2× 更快，4× 更清晰",
    "up_relay_detail": "detail",
    "up_relay_detail_hint": "保留的模型细节量，1 为完整输出",
    "cloud_mode_title": "云端视频模式",
    "cloud_mode_hint": ("标准版：原有云端加速版工作流。<br>"
                        "H3 UltraFast v80 5步：社区极速工作流（Spectrum + 4 步 LoRA + 0.2MP 起点 + RTX 2x 超分），"
                        "走 RunningHub AI App 2124734550730428418。<br>"
                        "两个版本共用本端口和同一套云端提示词优化规则；选择写入 "
                        "<code>settings.cloud_h3_variant</code>，下次启动保留。"),
    "cloud_video_mode_label": "视频模式",
    "cloud_mode_standard": "标准",
    "cloud_mode_ultrafast4v80": "H3 UltraFast v80 5步",
    "cloud_hint_standard": "原云端加速版工作流",
    "cloud_hint_ultrafast4v80": "社区极速版：Spectrum + 4 步 LoRA + 0.2MP + RTX 2x 超分",
    "cloud_image_title": "云端图片模式",
    "cloud_image_hint": ("RunningHub GPT-Image-2 低价版：支持纯提示词文生图与参考图编辑。"
                         "请求由本端口转发到 RunningHub 执行，结果再经本端口回传给 UPdream。"),
    "image_mode_title": "本地图片模型",
    "image_mode_hint": ("标准：p-h3-image 8 步，质量最稳。<br>"
                        "快速：p-h3-image 6 步蒸馏，采样约快 25%。<br>"
                        "Qwen 2.1：无审查，文生图 / 图片编辑，8 步 CFG1。<br>"
                        "选择写入 workflows.json 的 <code>settings.local_image_mode</code>，下一个任务生效。"),
    "image_mode_label": "图片模式",
    "image_mode_standard": "p-h3-image 标准（8 步）",
    "image_mode_fast": "p-h3-image 快速（6 步）",
    "image_mode_qwen": "Qwen 2.1 Turbo（无审查）",
    "long_video_title": "长视频模式",
    "long_video_hint": ("提示词以「长视频：」开头时，忽略 UPdream 传来的时长："
                        "每段 4~8 秒，可包含 2~3 个连贯镜头；"
                        "先由 LLM 拆成多个分段，逐段生成并超分，最后拼接成一条视频回传。"
                        "拆段输出格式由程序固定，下方规则只控制创作层面的切分方式。"),
    "long_video_enabled": "启用长视频",
    "long_video_force_all": "所有任务强制走长视频",
    "long_video_force_hint": "勾选后不再需要「长视频：」前缀（普通单段任务也会被拆段）",
    "long_video_rules_label": "拆解规则文件",
    "long_video_rules_save": "保存拆解规则",
}


def load_ui_texts():
    """读取 ui_texts.json：texts 覆盖内置文案，overrides 做页面原文替换"""
    data = {}
    try:
        with open(UI_TEXTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
    except FileNotFoundError:
        pass
    except Exception as e:
        log_debug("[UI] ui_texts.json 无效，使用内置文案: %s" % e)
    texts = dict(UI_TEXTS_DEFAULT)
    for k, v in (data.get("texts") or {}).items():
        if k in texts and isinstance(v, str):
            texts[k] = v
    overrides = {}
    for k, v in (data.get("overrides") or {}).items():
        if isinstance(k, str) and k.strip() and isinstance(v, str):
            overrides[k] = v
    return texts, overrides


def _apply_ui_overrides(html, overrides):
    """按原文替换；原文含换行/多空格时用空白不敏感匹配"""
    for old, new in overrides.items():
        if old == new:
            continue
        if old in html:
            html = html.replace(old, new)
            continue
        parts = old.split()
        if len(parts) > 1:
            pattern = r"\s+".join(re.escape(p) for p in parts)
            html = re.sub(pattern, lambda m: new, html)
    return html


def load_ui_labels():
    """读取 ui_labels.json 的显示文案；只影响下拉文字，value 与工作流映射不变"""
    data = {}
    try:
        with open(UI_LABELS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
    except FileNotFoundError:
        pass
    except Exception as e:
        log_debug("[UI] ui_labels.json 无效，使用内置文案: %s" % e)
    modes = dict(LOCAL_MODE_DEFAULT_LABELS)
    upscales = dict(LOCAL_UPSCALE_DEFAULT_LABELS)
    for k, v in (data.get("local_video_modes") or {}).items():
        if k in modes and isinstance(v, str) and v.strip():
            modes[k] = v.strip()
    for k, v in (data.get("local_upscale") or {}).items():
        if k in upscales and isinstance(v, str) and v.strip():
            upscales[k] = v.strip()
    return {"local_video_modes": modes, "local_upscale": upscales}


def _html_label(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _js_json(obj):
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")
RULES_DEFAULT_NAME = "prompt_rules_default.md"
# 提示词优化配置：cloud/local 各自独立开关与引擎，但共用一套视频规则内容；
# image 为图片专用配置，8002 云端图片与 8004 本地图片共用同一份。
ENHANCER_SCOPES = ("cloud", "local", "image")
ENHANCER_CFG_KEYS = {"cloud": "prompt_enhancer_cloud",
                     "local": "prompt_enhancer_local",
                     "image": "prompt_enhancer_image"}
ENHANCER_DEFAULT_RULES = {"cloud": "prompt_rules_video.md",
                          "local": "prompt_rules_video.md",
                          "image": "prompt_rules_image.md"}
# 规则正文 / 历史快照 / 命名版本按组共享
RULE_GROUPS = {"cloud": "video", "local": "video", "image": "image"}
RULES_DEFAULT_DIR = "defaults"

# 图片同步等待上限（秒）。4K 图生图实测 200-280 秒，偶尔超过 300 秒，
# 所以默认给到 15 分钟；可用环境变量 RH_IMAGE_TIMEOUT 覆盖。
IMAGE_SYNC_TIMEOUT = int(os.environ.get("RH_IMAGE_TIMEOUT", "900") or 900)

# 比例 / 尺寸 / 百万像素工具见 updream_proxy.media_math（入口处已重导出）

_config_lock = threading.RLock()
_global_config = {
    "settings": {},
    "base": {},
    "workflows": [],
    "ports": [],
    "templates": {},
    "active_workflow": None,
}
PINNED_WORKFLOW_ID = None  # 固定工作流 ID (多端口模式)
ACTIVE_PORT = None         # 当前进程监听端口（用于记住本端口的选择）
_PORT_ACTIVE_ID = None     # 本端口在 WebUI 里切换后的工作流
_comfy_task_ids = set()    # 本地 ComfyUI 的任务 ID，查询时据此分流
_task_backend = {}         # task_id -> local|cloud，端口双后端时防止查询走错链路
_comfy_jobs = {}           # 待超分任务: 阶段1 prompt_id -> {stage, prompt_id, plan, ...}
_cloud_jobs = {}           # 云端两阶段超分: RunningHub 生成 taskId -> {stage, plan, gen_url, ...}
_long_jobs = {}            # 长视频任务: 本地 taskId(lv...) -> {status, stage, done, total, ...}
_long_lock = threading.RLock()


# ============================ 配置加载 ============================

def _wf_type(wf):
    return (wf or {}).get("type", "video")


def _find_workflow(wid):
    if not wid:
        return None
    return next((w for w in _global_config["workflows"] if w["id"] == wid), None)


def _pinned_workflow():
    return _find_workflow(PINNED_WORKFLOW_ID)


def _apply_config_locked(data):
    # 整个目录搬走后旧绝对路径可能失效，首次加载时就地改写为项目内相对路径
    if not getattr(_apply_config_locked, "_paths_checked", False):
        _udpaths.normalize_config_paths(data)
        _apply_config_locked._paths_checked = True
    if (data.get("settings") or {}).get("portable_isolated"):
        os.environ["UPDREAM_PORTABLE_ISOLATED"] = "1"
    _global_config["settings"] = data.get("settings", {})
    _global_config["base"] = data.get("base", {}) or {}
    _init_comfyui_settings()
    # 云端与本地工作流都加载，按端口/类型在列表里过滤
    _global_config["workflows"] = data.get("workflows", [])
    _global_config["ports"] = data.get("ports", []) or []
    _global_config["templates"] = data.get("templates", {}) or {}
    _global_config["registry"] = data.get("registry", {}) or {}
    active_id = _global_config["settings"].get("active_workflow_id", "")
    _global_config["active_workflow"] = (
        _find_workflow(active_id)
        or (_global_config["workflows"][0] if _global_config["workflows"] else None)
    )


def _reload_if_changed_locked():
    """每次读取都以磁盘为准，保证多个端口之间配置实时同步"""
    try:
        with open(WORKFLOWS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return
    _apply_config_locked(data)


def load_config():
    with _config_lock:
        with open(WORKFLOWS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        _apply_config_locked(data)


def apply_port_selection(port):
    """每个端口固定使用 --workflow-id 指定的工作流，WebUI 不再提供切换"""
    global ACTIVE_PORT
    ACTIVE_PORT = port


def _refine_variant(wf):
    """H3 变体组：按 WebUI 的 video_mode 选具体变体；直接绑定的变体优先。"""
    return adapters.select_variant_group(
        _global_config["workflows"], wf, get_output_policy()["video_mode"])


def _port_workflow():
    """按 8010 端口默认绑定取工作流；端口不存在时回退旧逻辑。"""
    try:
        wid, _kind = runtime_plan.static_preference(ACTIVE_PORT)
    except Exception as exc:
        log_debug("[Runtime] 端口 %s 静态选择失败: %s" % (ACTIVE_PORT, exc))
        return None
    return _find_workflow(wid) if wid else None


def _port_mapping_override():
    """当前端口在 8010「映射设置」里保存的 mapping 覆盖。"""
    if not ACTIVE_PORT:
        return {}
    port_id = str(ACTIVE_PORT)
    for port in _global_config.get("ports") or []:
        if str(port.get("id")) != port_id:
            continue
        mapping = port.get("mapping")
        return dict(mapping) if isinstance(mapping, dict) else {}
    return {}


def _port_cli_mapping_override():
    """当前端口在 8010 保存的 CLI 参数映射（标准槽位 -> --param 名）。"""
    if not ACTIVE_PORT:
        return {}
    port_id = str(ACTIVE_PORT)
    for port in _global_config.get("ports") or []:
        if str(port.get("id")) != port_id:
            continue
        mapping = port.get("cli_mapping")
        return dict(mapping) if isinstance(mapping, dict) else {}
    return {}


def _apply_port_mapping(wf):
    """返回工作流浅拷贝，端口 mapping 覆盖工作流 mapping（列表整体替换）。"""
    return adapters.apply_port_mapping(wf, _port_mapping_override())


def _cli_profile():
    """按端口 cli_model 取 CLI 模型档案；未选时回退 wan-3.0 旧配置。"""
    try:
        policy = runtime_plan.port_policy(ACTIVE_PORT) or {}
    except Exception:
        policy = {}
    model_key = str((policy.get("cli_model") or {}).get("model") or "").strip()
    profile = cli_models.get_model(model_key) if model_key else None
    wan3_cfg = get_updream_wan3_config()
    if not profile:
        profile = cli_models.get_model("wan-3.0") or {
            "key": "wan-3.0", "cli_model": wan3_cfg.get("model") or "wan-3.0",
            "label": "Wan 3.0", "defaults": {}, "params": {},
            "resolutions": updream_wan3.ALLOWED_RESOLUTIONS,
            "resolution_format": "upper", "draft": False,
        }
        profile["cli_model"] = wan3_cfg.get("model") or profile.get("cli_model")
    profile["slot_map"] = adapters.runtime_cli_slot_map(
        profile, _port_cli_mapping_override())
    profile["cli"] = wan3_cfg.get("cli") or ""
    return profile


def _workflow_tuning_settings(workflow_id):
    """读取工作流保存的质量/速度调节（registry.<id>.tuning）。"""
    if not workflow_id:
        return {}
    with _config_lock:
        _reload_if_changed_locked()
        entry = (_global_config.get("registry") or {}).get(str(workflow_id)) or {}
        tuning = entry.get("tuning")
        return tuning if isinstance(tuning, dict) else {}


def get_active_workflow():
    with _config_lock:
        _reload_if_changed_locked()
        # 1) 本端口在 WebUI 的运行时选择
        wf = _find_workflow(_PORT_ACTIVE_ID)
        if wf:
            return _apply_port_mapping(wf)
        # 2) 8010 端口默认绑定（优先于启动参数 --workflow-id）
        wf = _port_workflow() or _pinned_workflow()
        if wf:
            bound_id = wf.get("id")
            wf = _refine_variant(wf)
            if wf.get("id") != bound_id:
                # 变体切换后节点编号不同，端口映射覆盖会指向不存在的节点
                return wf
            return _apply_port_mapping(wf)
        return _apply_port_mapping(_global_config["active_workflow"])


def _default_runninghub_key():
    """云端工作流可用 Key：显式配置 / 环境变量 / keys.json。"""
    try:
        key, _source = runtime_plan.runninghub_key()
        return key
    except Exception:
        return ""


def _port_long_video_cfg(settings=None):
    """端口级长视频配置覆盖全局设置（8010 端口页优先）。"""
    cfg = long_video.long_video_config(settings or get_settings())
    try:
        policy = runtime_plan.port_policy(ACTIVE_PORT)
    except Exception:
        policy = None
    lv = (policy or {}).get("long_video") or {}
    if lv:
        if "enabled" in lv:
            cfg["enabled"] = bool(lv.get("enabled"))
        cfg["force_all"] = str(lv.get("mode") or "keyword") == "force"
        keyword = str(lv.get("keyword") or "").strip()
        if keyword:
            cfg["keyword"] = keyword
        try:
            limit = int(lv.get("max_total_seconds") or 0)
        except (TypeError, ValueError):
            limit = 0
        if limit:
            cfg["max_total_seconds"] = limit
    return cfg


def _port_long_video_llm_cfg(settings=None):
    """长视频拆段 LLM：优先使用长视频模板的 LLM 设置，否则跟随系统。"""
    settings = settings or get_settings()
    try:
        policy = runtime_plan.port_policy(ACTIVE_PORT) or {}
    except Exception:
        policy = {}
    template = _template_by_id("long_video", (policy.get("long_video") or {}).get("template"))
    cfg = dict(settings.get("prompt_enhancer_cloud") or {})
    base = _global_config.get("base") or {}
    endpoint_id = str(template.get("llm_endpoint") or "").strip()
    override = None
    if endpoint_id:
        row = _find_llm_endpoint(settings, endpoint_id)
        if row and (row.get("kind") or "openai") != "comfyui":
            override = _endpoint_enhancer_cfg(row, base)
            _apply_template_llm_overrides(override, template)
    else:
        system_cfg = _system_enhancer_cfg(settings, base)
        if system_cfg and system_cfg.get("backend") != "comfyui":
            override = system_cfg
    if override:
        for key, value in override.items():
            if key not in ("backend", "llm", "comfyui_url"):
                cfg[key] = value
    return cfg


def get_settings():
    with _config_lock:
        _reload_if_changed_locked()
        return dict(_global_config["settings"])


def list_workflows():
    with _config_lock:
        _reload_if_changed_locked()
        wfs = _global_config["workflows"]
        pinned = _pinned_workflow()
        # 多端口模式: 展示与固定工作流同类型的所有工作流（云端 + 本地）
        if pinned:
            wfs = [w for w in wfs if _wf_type(w) == _wf_type(pinned)]
        active_id = None
        if _PORT_ACTIVE_ID:
            active_id = _PORT_ACTIVE_ID
        elif pinned:
            active_id = pinned["id"]
        elif _global_config["active_workflow"]:
            active_id = _global_config["active_workflow"]["id"]
        return [{
            "id": w["id"], "name": w["name"], "backend": w.get("backend", "runninghub"),
            "type": _wf_type(w),
            "description": w.get("description", ""), "active": w["id"] == active_id,
        } for w in wfs]


# ============================ 流水线运行时接入（影子 / 正式） ============================

_PIPELINE_GRAY_STATS = {"total": 0, "match": 0, "mismatch": 0, "skip": 0, "last": ""}
_PIPELINE_GRAY_LOCK = threading.Lock()


def pipeline_gray_cfg():
    """读取 settings.pipeline_gray 运行时开关；缺省关闭。

    mode: shadow（只对照不生效） / active（命中端口正式采用流水线产物）。
    """
    raw = (get_settings() or {}).get("pipeline_gray") or {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "enabled": bool(raw.get("enabled")),
        "mode": str(raw.get("mode") or "shadow"),
        "backends": [str(x) for x in (raw.get("backends") or ["cloud"])],
        "ports": [str(x) for x in (raw.get("ports") or [])],
        "max_logs": int(raw.get("max_logs") or 20),
    }


def pipeline_gray_snapshot():
    """灰度对照计数快照（供诊断/日志排查）。"""
    with _PIPELINE_GRAY_LOCK:
        return dict(_PIPELINE_GRAY_STATS)


def _first_diff(left, right):
    """返回两段结构第一处差异的简述（字典按路径下钻）。"""
    def walk(a, b, path=""):
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(set(a) | set(b)):
                label = ("%s.%s" % (path, key)).lstrip(".")
                if key not in a:
                    return "缺少键: %s" % label
                if key not in b:
                    return "多出键: %s" % label
                if a[key] != b[key]:
                    found = walk(a[key], b[key], label)
                    if found:
                        return found
            return ""
        if isinstance(a, list) and isinstance(b, list):
            for index, (x, y) in enumerate(zip(a, b)):
                if x != y:
                    if not path:
                        return "第 %d 项不一致: %s != %s" % (
                            index, str(x)[:120], str(y)[:120])
                    found = walk(x, y, "%s[%d]" % (path, index))
                    if found:
                        return found
            if len(a) != len(b):
                if not path:
                    return "长度不一致: %d != %d" % (len(a), len(b))
                return "%s 长度不一致: %d != %d" % (path, len(a), len(b))
            return ""
        if a != b:
            return "%s 不一致: %s != %s" % (path or "值", str(a)[:120], str(b)[:120])
        return ""
    return walk(left, right)


def _pipeline_gray_enter(backend, port_id, label, modes=("shadow", "active")):
    """灰度前置检查：开关 / 模式 / 后端 / 端口白名单 / 步骤注册。"""
    cfg = pipeline_gray_cfg()
    if not cfg["enabled"] or cfg["mode"] not in modes:
        return None
    if backend not in cfg["backends"]:
        return None
    if cfg["ports"] and str(port_id) not in cfg["ports"]:
        return None
    try:
        from updream_core import pipeline, pipeline_steps  # noqa: F401 触发步骤注册
    except Exception as exc:
        with _PIPELINE_GRAY_LOCK:
            _PIPELINE_GRAY_STATS["skip"] += 1
            _PIPELINE_GRAY_STATS["last"] = "导入失败: %s" % exc
        log_error("[Gray]  %s | 流水线对照导入失败: %s" % (label or port_id, exc))
        return None
    with _PIPELINE_GRAY_LOCK:
        _PIPELINE_GRAY_STATS["total"] += 1
    return cfg


def _pipeline_gray_finish(cfg, label, same, detail="", elapsed=0.0):
    """记录一次对照结果；一致走 debug，差异走 error（按 max_logs 限流）。"""
    if same:
        with _PIPELINE_GRAY_LOCK:
            _PIPELINE_GRAY_STATS["match"] += 1
            _PIPELINE_GRAY_STATS["last"] = "一致"
        log_debug("[Gray] %s | 流水线对照一致 (%.2fms)" % (label, elapsed))
        return True
    with _PIPELINE_GRAY_LOCK:
        _PIPELINE_GRAY_STATS["mismatch"] += 1
        _PIPELINE_GRAY_STATS["last"] = detail[:300]
        should_log = _PIPELINE_GRAY_STATS["mismatch"] <= cfg["max_logs"]
    if should_log:
        log_error("[Gray]  %s | 流水线对照不一致: %s" % (label, detail))
    return False


def _run_cloud_pipeline(port_id, wf, mapping, prompt, images, videos, audios,
                        ratio, duration, megapixels, resolution, seed, policy):
    """按端口绑定重算云端参数（未绑定回退 default_v1）。"""
    from updream_core import pipeline_runtime
    started = time.time()
    payload = pipeline_runtime.build_cloud_payload(
        port_id, wf, mapping, prompt, images, videos, audios,
        ratio, duration, megapixels, resolution, seed, policy)
    payload["elapsed"] = round((time.time() - started) * 1000, 2)
    return payload


def _run_comfy_pipeline(port_id, wf, template, prompt, image_names, audio_names,
                        ratio, duration, megapixels, resolution, seed):
    """按端口绑定重算本地工作流（未绑定回退 default_v1）。"""
    from updream_core import pipeline_runtime
    started = time.time()
    payload = pipeline_runtime.build_comfy_payload(
        port_id, wf, template, prompt, image_names, audio_names,
        ratio, duration, megapixels, resolution, seed)
    payload["elapsed"] = round((time.time() - started) * 1000, 2)
    return payload


def _gray_exception(label, exc):
    """记录一次流水线执行异常（计入不一致并限流输出）。"""
    with _PIPELINE_GRAY_LOCK:
        _PIPELINE_GRAY_STATS["mismatch"] += 1
        _PIPELINE_GRAY_STATS["last"] = "执行异常: %s" % exc
    log_error("[Gray]  %s | 流水线执行异常: %s" % (label, exc))


def pipeline_shadow_cloud_nodes(port_id, wf, mapping, prompt, images, videos,
                                audios, ratio, duration, megapixels, resolution,
                                seed, policy, actual_nodes, label=""):
    """影子对照：按端口绑定重算 nodeInfoList，只比对不生效。"""
    label = label or str(port_id)
    cfg = _pipeline_gray_enter("cloud", port_id, label)
    if cfg is None:
        return None
    try:
        payload = _run_cloud_pipeline(port_id, wf, mapping, prompt, images, videos,
                                      audios, ratio, duration, megapixels,
                                      resolution, seed, policy)
    except Exception as exc:
        _gray_exception(label, exc)
        return None
    shadow_nodes = payload.get("nodes")
    same = shadow_nodes == actual_nodes
    detail = "" if same else _first_diff(shadow_nodes, actual_nodes)
    return _pipeline_gray_finish(cfg, label, same, detail, payload["elapsed"])


def pipeline_apply_cloud_nodes(port_id, wf, mapping, prompt, images, videos,
                               audios, ratio, duration, megapixels, resolution,
                               seed, policy, actual_nodes, label=""):
    """运行时入口：影子只对照；正式一致时采用流水线产物，否则回退旧逻辑。"""
    label = label or str(port_id)
    cfg = pipeline_gray_cfg()
    if cfg["mode"] == "active":
        # 正式模式的参数处理已在请求入口完成，这里不再重建后端参数
        return actual_nodes
    cfg = _pipeline_gray_enter("cloud", port_id, label)
    if cfg is None:
        return actual_nodes
    try:
        payload = _run_cloud_pipeline(port_id, wf, mapping, prompt, images, videos,
                                      audios, ratio, duration, megapixels,
                                      resolution, seed, policy)
    except Exception as exc:
        _gray_exception(label, exc)
        return actual_nodes
    nodes = payload.get("nodes")
    same = nodes == actual_nodes
    detail = "" if same else _first_diff(nodes, actual_nodes)
    _pipeline_gray_finish(cfg, label, same, detail, payload["elapsed"])
    return actual_nodes


def pipeline_shadow_comfy_workflow(port_id, wf, template, prompt, image_names,
                                   audio_names, ratio, duration, megapixels,
                                   resolution, seed, actual_workflow, label=""):
    """影子对照：按端口绑定重算工作流 JSON，只比对不生效。"""
    label = label or str(port_id)
    cfg = _pipeline_gray_enter("local", port_id, label)
    if cfg is None:
        return None
    try:
        payload = _run_comfy_pipeline(port_id, wf, template, prompt, image_names,
                                      audio_names, ratio, duration, megapixels,
                                      resolution, seed)
    except Exception as exc:
        _gray_exception(label, exc)
        return None
    shadow_wf = payload.get("workflow")
    same = shadow_wf == actual_workflow
    detail = "" if same else _first_diff(shadow_wf, actual_workflow)
    return _pipeline_gray_finish(cfg, label, same, detail, payload["elapsed"])


def pipeline_apply_comfy_workflow(port_id, wf, template, prompt, image_names,
                                   audio_names, ratio, duration, megapixels,
                                   resolution, seed, actual_workflow, label=""):
    """运行时入口：影子只对照；正式模式由入口的参数处理接管，这里不再重建。"""
    label = label or str(port_id)
    cfg = pipeline_gray_cfg()
    if cfg["mode"] == "active":
        return actual_workflow
    cfg = _pipeline_gray_enter("local", port_id, label)
    if cfg is None:
        return actual_workflow
    try:
        payload = _run_comfy_pipeline(port_id, wf, template, prompt, image_names,
                                      audio_names, ratio, duration, megapixels,
                                      resolution, seed)
    except Exception as exc:
        _gray_exception(label, exc)
        return actual_workflow
    shadow_wf = payload.get("workflow")
    same = shadow_wf == actual_workflow
    detail = "" if same else _first_diff(shadow_wf, actual_workflow)
    _pipeline_gray_finish(cfg, label, same, detail, payload["elapsed"])
    return actual_workflow


# ============================ 参数处理（正式执行） ============================

def _pipeline_backend_name(wf):
    """端口后端 -> 流水线运行时后端名（CLI 同属本机执行，按 local 处理）。"""
    backend = str((wf or {}).get("backend") or "")
    if backend == "comfyui":
        return "local"
    if backend == "updream_cli":
        return "local"
    return "cloud"


def pipeline_merge_transforms(wf, transforms):
    """把处理链登记的转换方式并进工作流映射，交给后端构建器换算一次。"""
    if not transforms:
        return wf
    merged = dict(wf or {})
    mapping = dict(merged.get("mapping") or {})
    mapping["transforms"] = {**(mapping.get("transforms") or {}), **transforms}
    merged["mapping"] = mapping
    return merged


def pipeline_process_request(port_id, wf, values, label=""):
    """按端口绑定流水线做参数处理；未启用 / 未绑定 / 无动作时返回 None。

    只改标准层取值（提示词、画幅、时长、画质、参考素材），不重建后端参数；
    转换类动作以 transforms 返回，由调用方合并进端口映射。
    """
    cfg = pipeline_gray_cfg()
    if not cfg["enabled"] or cfg["mode"] != "active":
        return None
    backend = _pipeline_backend_name(wf)
    if backend not in cfg["backends"]:
        return None
    if cfg["ports"] and str(port_id) not in cfg["ports"]:
        return None
    try:
        from updream_core import pipeline_runtime
        if not pipeline_runtime.has_binding(port_id):
            return None
        result = pipeline_runtime.apply_processing(str(port_id), backend, values)
    except Exception as exc:  # noqa: BLE001 - 处理失败不影响主链路
        log_error("[Pipeline] %s | 参数处理异常，回退原值: %s"
                  % (label or port_id, exc))
        return None
    if not result.get("applied"):
        return None
    log_debug("[Pipeline] %s | 参数处理已应用 | %s | 提示词 %d 字 | %ss | %s | 转换 %s"
              % (label or port_id, result.get("pipeline_id"),
                 len(result.get("prompt") or ""), result.get("duration"),
                 result.get("ratio") or "-",
                 ",".join("%s=%s" % item for item in (result.get("transforms") or {}).items())
                 or "无"))
    return result



# ============================ 提示词规则版本管理 ============================

def _enhancer_engine(settings=None):
    """云端 / 本地共用的提示词优化引擎：runninghub / comfyui / lmstudio"""
    settings = settings or get_settings()
    engine = str(settings.get("prompt_enhancer_engine") or "").strip().lower()
    if engine not in ("runninghub", "comfyui", "lmstudio"):
        engine = str((settings.get("prompt_enhancer_local") or {}).get("llm") or "").strip().lower()
    return engine if engine in ("runninghub", "comfyui", "lmstudio") else "runninghub"


LMSTUDIO_DEFAULT_URL = "http://127.0.0.1:1234/v1"


def get_lmstudio_config():
    cfg = dict(get_settings().get("prompt_enhancer_lmstudio") or {})
    return {
        "base_url": cfg.get("base_url") or LMSTUDIO_DEFAULT_URL,
        "model": cfg.get("model") or "",
        "timeout": int(cfg.get("timeout") or 300),
        "unload_after": bool(cfg.get("unload_after", True)),
        "load_before": bool(cfg.get("load_before", True)),
        "ttl": int(cfg.get("ttl") or 120),
        "context": int(cfg.get("context") or 8192),
    }


def set_lmstudio_config(base_url=None, model=None, unload_after=None,
                        load_before=None):
    """保存 LM Studio 服务地址、模型名与显存管理选项"""
    def _m(s):
        cfg = dict(s.get("prompt_enhancer_lmstudio") or {})
        if base_url is not None:
            cfg["base_url"] = str(base_url).strip().rstrip("/") or LMSTUDIO_DEFAULT_URL
        if model is not None:
            cfg["model"] = str(model).strip()
        if unload_after is not None:
            cfg["unload_after"] = bool(unload_after)
        if load_before is not None:
            cfg["load_before"] = bool(load_before)
        cfg.setdefault("api_key", "lm-studio")
        cfg.setdefault("unload_after", True)
        cfg.setdefault("load_before", True)
        cfg.setdefault("ttl", 120)
        cfg.setdefault("context", 8192)
        s["prompt_enhancer_lmstudio"] = cfg

    err = _mutate_settings(_m)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, **get_lmstudio_config()}


# 云端 RunningHub LLM 可选模型；写入 settings.prompt_enhancer_cloud.model，各视频端口共用
ENHANCER_MODELS = [
    {"id": "deepseek/deepseek-v4.1-flash", "label": "DeepSeek V4.1 Flash · 默认"},
    {"id": "bytedance/doubao-seed-2.1-pro", "label": "Doubao Seed 2.1 Pro"},
    {"id": "bytedance/doubao-seed-2.1-turbo", "label": "Doubao Seed 2.1 Turbo · 更快"},
]
DEFAULT_ENHANCER_MODEL = ENHANCER_MODELS[0]["id"]


def _enhancer_cfg(scope):
    """取某个作用域的提示词优化配置；引擎与规则模板由云端 / 本地共用"""
    settings = get_settings()
    base = dict(settings.get(ENHANCER_CFG_KEYS.get(scope, scope)) or {})
    engine = _enhancer_engine(settings)
    if engine == "comfyui":
        cfg = dict(settings.get("prompt_enhancer_local") or {})
        cfg["backend"] = "comfyui"
        cfg["comfyui_url"] = settings.get("comfyui_url") or cfg.get("comfyui_url") or "http://127.0.0.1:8188"
    elif engine == "lmstudio":
        cfg = dict(settings.get("prompt_enhancer_lmstudio") or {})
        cfg["backend"] = "lmstudio"
        cfg["base_url"] = (cfg.get("base_url") or LMSTUDIO_DEFAULT_URL).rstrip("/")
        cfg["api_key"] = cfg.get("api_key") or "lm-studio"
        cfg.setdefault("unload_after", True)
        cfg.setdefault("load_before", True)
        cfg.setdefault("ttl", 120)
        cfg.setdefault("context", 8192)
    else:
        cfg = dict(settings.get("prompt_enhancer_cloud") or {})
        cfg.pop("backend", None)
    for key in ("enabled", "rules_file", "max_images"):
        if key in base:
            cfg[key] = base[key]
    # 图片作用域不能继承引擎配置里的视频规则/开关；只有图片配置显式指定才覆盖
    if scope == "image":
        cfg["enabled"] = bool(base.get("enabled"))
        if not base.get("rules_file"):
            cfg["rules_file"] = ENHANCER_DEFAULT_RULES["image"]
    # 规则文件缺省值按作用域补全（image 必须落到 prompt_rules_image.md，
    # 否则 prompt_enhancer 会回落到视频规则）
    cfg.setdefault("rules_file", ENHANCER_DEFAULT_RULES.get(scope, "prompt_rules_video.md"))
    if "timeout" in base and engine != "lmstudio":
        cfg["timeout"] = base["timeout"]
    cfg["llm"] = engine
    return cfg


LLM_ENDPOINT_DEFAULTS = [
    {"id": "lmstudio", "name": "LM Studio（本地）",
     "base_url": "http://127.0.0.1:1234/v1", "kind": "openai"},
    {"id": "runninghub", "name": "RunningHub 云端 LLM",
     "base_url": "https://llm.runninghub.cn/v1", "kind": "openai"},
    {"id": "comfyui", "name": "ComfyUI 本地 LLM（Qwen3-VL）",
     "base_url": "", "kind": "comfyui"},
]


def _llm_endpoint_rows(settings):
    """内置端点 + 用户新增端点；同 id 的配置覆盖内置默认值。"""
    stored = {}
    for row in (settings or {}).get("llm_endpoints") or []:
        if isinstance(row, dict) and row.get("id"):
            stored[str(row["id"])] = row
    rows = []
    for default in LLM_ENDPOINT_DEFAULTS:
        row = dict(default)
        row.update(stored.pop(default["id"], {}) or {})
        row["id"] = default["id"]
        row.setdefault("kind", default["kind"])
        rows.append(row)
    for row in stored.values():
        row = dict(row)
        row.setdefault("kind", "openai")
        rows.append(row)
    return rows


def _find_llm_endpoint(settings, endpoint_id):
    endpoint_id = str(endpoint_id or "").strip()
    if not endpoint_id:
        return None
    for row in _llm_endpoint_rows(settings):
        if str(row.get("id")) == endpoint_id:
            return row
    return None


def _endpoint_api_key(row, base):
    key = str((row or {}).get("api_key") or "").strip()
    if key:
        return key
    endpoint_id = str((row or {}).get("id") or "")
    if endpoint_id == "runninghub":
        key, _source = runtime_plan.runninghub_key({"base": base or {}})
        return key or ""
    if endpoint_id == "lmstudio":
        return "lm-studio"
    return ""


def _endpoint_enhancer_cfg(row, base):
    """把 LLM 端点转换成提示词优化/长视频拆段可用的配置。"""
    kind = str((row or {}).get("kind") or "openai").strip().lower()
    if kind == "comfyui":
        comfy = (base or {}).get("comfyui") or {}
        return {
            "backend": "comfyui",
            "llm": "comfyui",
            "comfyui_url": str(comfy.get("url") or "http://127.0.0.1:8188"),
        }
    cfg = {
        "backend": "lmstudio",
        "llm": "lmstudio",
        "base_url": str(row.get("base_url") or "").strip().rstrip("/"),
        "api_key": _endpoint_api_key(row, base),
        "allow_env_key": (str(row.get("id") or "") == "runninghub"
                          or "llm.runninghub.cn" in str(row.get("base_url") or "")),
    }
    if row.get("model"):
        cfg["model"] = str(row["model"])
    elif "llm.runninghub.cn" in cfg["base_url"]:
        cfg["model"] = DEFAULT_ENHANCER_MODEL
    else:
        cfg["model"] = ""
    for key in ("temperature", "max_tokens", "timeout"):
        if row.get(key) is not None:
            cfg[key] = row[key]
    return cfg


def _apply_template_llm_overrides(cfg, template):
    """模板级模型与高级参数（仅在选择具体端点时生效）。"""
    if not cfg or not template:
        return cfg
    model = str(template.get("llm_model") or "").strip()
    if model:
        cfg["model"] = model
    for source, target in (("llm_temperature", "temperature"),
                           ("llm_max_tokens", "max_tokens"),
                           ("llm_timeout", "timeout")):
        value = template.get(source)
        if value is not None and value != "":
            cfg[target] = value
    if template.get("llm_unload_after") is not None:
        cfg["unload_after"] = bool(template.get("llm_unload_after"))
    return cfg


def _system_enhancer_cfg(settings=None, base=None):
    """「跟随系统」：优先使用运行状态里的运行环境 LLM 配置。"""
    settings = settings if settings is not None else get_settings()
    base = base if base is not None else (_global_config.get("base") or {})
    llm = dict((base or {}).get("llm") or {})
    endpoint_id = str(llm.get("endpoint_id") or "").strip()
    row = _find_llm_endpoint(settings, endpoint_id) if endpoint_id else None
    if row:
        cfg = _endpoint_enhancer_cfg(row, base)
        if llm.get("model"):
            cfg["model"] = str(llm["model"])
        for key in ("temperature", "max_tokens", "timeout"):
            if llm.get(key) is not None and llm.get(key) != "":
                cfg[key] = llm[key]
        return cfg
    base_url = str(llm.get("base_url") or "").strip()
    if not base_url:
        return None
    if str(llm.get("engine") or "").strip().lower() == "comfyui":
        return {"backend": "comfyui", "llm": "comfyui", "comfyui_url": base_url}
    api_key = str(llm.get("api_key") or "").strip()
    if not api_key and "llm.runninghub.cn" in base_url:
        api_key, _source = runtime_plan.runninghub_key({"base": base or {}})
    if not api_key and ("127.0.0.1:1234" in base_url or "localhost:1234" in base_url):
        api_key = "lm-studio"
    cfg = {
        "backend": "lmstudio",
        "llm": "lmstudio",
        "base_url": base_url.rstrip("/"),
        "api_key": api_key,
        "allow_env_key": "llm.runninghub.cn" in base_url,
    }
    if llm.get("model"):
        cfg["model"] = str(llm["model"])
    for key in ("temperature", "max_tokens", "timeout"):
        if llm.get(key) is not None and llm.get(key) != "":
            cfg[key] = llm[key]
    return cfg


def _template_by_id(kind, template_id):
    tid = str(template_id or "").strip()
    if not tid:
        return {}
    with _config_lock:
        _reload_if_changed_locked()
        for tpl in (_global_config.get("templates") or {}).get(kind) or []:
            if str(tpl.get("id")) == tid:
                return dict(tpl)
    return {}


def _port_enhancer_cfg(scope):
    """执行期提示词优化配置：当前端口的开关与模板优先于全局设置"""
    cfg = _enhancer_cfg(scope)
    try:
        policy = runtime_plan.port_policy(ACTIVE_PORT) or {}
    except Exception:
        policy = {}
    enh = policy.get("enhancer") or {}
    if "enabled" in enh:
        cfg["enabled"] = bool(enh.get("enabled"))
    template = _template_by_id("prompt", enh.get("template"))
    tpl_file = str(template.get("file") or "").strip()
    if tpl_file:
        cfg["rules_file"] = tpl_file
    settings = get_settings()
    base = _global_config.get("base") or {}
    endpoint_id = str(template.get("llm_endpoint") or "").strip()
    override = None
    if endpoint_id:
        row = _find_llm_endpoint(settings, endpoint_id)
        if row:
            override = _endpoint_enhancer_cfg(row, base)
            _apply_template_llm_overrides(override, template)
    if override is None:
        override = _system_enhancer_cfg(settings, base)
    if override:
        cfg.update(override)
    return cfg


def _free_comfyui_vram_for_llm(cfg):
    """本地 LLM 优化前先让 ComfyUI 卸载模型，避免显存争抢（队列忙时跳过）"""
    engine = str(cfg.get("llm") or cfg.get("backend") or "").strip().lower()
    if engine not in ("lmstudio", "comfyui"):
        return
    base = comfy_base_url().rstrip("/")
    try:
        queue = httpx.get(base + "/queue", timeout=5).json()
        if queue.get("queue_running"):
            log_debug("[Enhancer] ComfyUI 有任务在跑，跳过显存清理")
            return
        r = httpx.post(base + "/free",
                       json={"unload_models": True, "free_memory": True}, timeout=15)
        if r.status_code < 400:
            log_info("[Enhancer] 已清理 ComfyUI 显存，避免与本地 LLM 争抢")
        else:
            log_debug("[Enhancer] ComfyUI 显存清理返回 HTTP %s" % r.status_code)
    except Exception as e:
        log_debug("[Enhancer] ComfyUI 显存清理失败（忽略）: %s" % e)


def _clean_image_prompt(text):
    """图片提示词只保留正文：去掉参考图解读、负面提示词与导演备注等附加段"""
    s = str(text or "").strip()
    if not s:
        return ""
    s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s).strip()
    # 有 PROMPT 标记时只取标记之后的正文
    m = re.search(r"(?:📌\s*)?PROMPT[^：:\n]*[：:]\s*", s, re.I)
    if m:
        s = s[m.end():]
    # 遇到负面提示词/导演备注等段落即截断
    cut = re.search(
        r"(?im)^\s*(?:🚫|💡)?\s*(?:NEGATIVE(?:\s*PROMPT)?|反向提示词|负面提示词|导演备注)\s*[：:]",
        s)
    if cut:
        s = s[:cut.start()]
    # 去掉残留的标题行
    s = re.sub(r"(?im)^\s*(?:【[^】]*】|📌.*|🚫.*|💡.*)\s*$", "", s)
    return "\n".join(line.strip() for line in s.splitlines() if line.strip()).strip()


def _clean_video_prompt(text):
    """视频提示词去掉导演备注、负面提示词等非画面内容，保留分镜正文"""
    s = str(text or "").strip()
    if not s:
        return ""
    out = []
    for line in s.splitlines():
        t = line.strip()
        if re.match(
                r"^(?:🚫|💡|📝)?\s*(?:NEGATIVE(?:\s*PROMPT)?|反向提示词|负面提示词|"
                r"导演备注|导演说明|DIRECTOR'?S?\s*NOTES?|NOTES?)\s*[：:]",
                t, re.I):
            continue
        out.append(line.rstrip())
    return "\n".join(out).strip()


def _enhance_prompt_guarded(*args, **kwargs):
    """提示词优化入口：本地 LLM 前自动释放 ComfyUI 显存"""
    cfg = args[4] if len(args) > 4 else (kwargs.get("cfg") or {})
    _free_comfyui_vram_for_llm(cfg)
    from prompt_enhancer import enhance_prompt
    return enhance_prompt(*args, **kwargs)


# ============================ 提示词缓存 ============================

PROMPT_CACHE_FILE = os.path.join(BASE_DIR, "prompt_cache.json")
PROMPT_CACHE_LIMIT = 100
_prompt_cache_lock = threading.Lock()
_prompt_cache_mem = {"loaded": False, "entries": {}}


def _prompt_cache_read_disk():
    try:
        with open(PROMPT_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        entries = data.get("entries") if isinstance(data, dict) else None
        if isinstance(entries, dict):
            return entries
    except (OSError, ValueError):
        pass
    return {}


def _prompt_cache_write_disk(entries):
    tmp = PROMPT_CACHE_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "entries": entries}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, PROMPT_CACHE_FILE)
    except OSError as e:
        log_debug("[Cache] 缓存写入失败: %s" % e)
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _prompt_cache_rule_hash(scope, cfg):
    name = cfg.get("rules_file") or ENHANCER_DEFAULT_RULES.get(scope, "prompt_rules.md")
    path = name if os.path.isabs(name) else os.path.join(BASE_DIR, name)
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _prompt_cache_key(scope, prompt, duration, ratio, cfg,
                      n_images=0, n_videos=0, n_audios=0, media_sig=""):
    """同一提示词 + 影响优化输出的参数 + 参考图内容 -> 稳定 key"""
    payload = {
        "v": 2,
        "prompt": (prompt or "").strip(),
        "duration": str(duration),
        "ratio": str(ratio or "").strip().lower(),
        "engine": str(cfg.get("llm") or cfg.get("backend") or "").strip().lower(),
        "model": str(cfg.get("model") or cfg.get("qwen3vl_model") or "").strip(),
        "quant": str(cfg.get("qwen3vl_quantization") or "").strip(),
        "rules": _prompt_cache_rule_hash(scope, cfg),
        "max_images": int(cfg.get("max_images") or 0),
        "temperature": str(cfg.get("temperature", "")),
        "n_images": int(n_images or 0),
        "n_videos": int(n_videos or 0),
        "n_audios": int(n_audios or 0),
        "media_sig": media_sig or "",
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def prompt_cache_lookup(key):
    """命中返回条目副本；内存未命中时回落到磁盘（各端口共享）"""
    if not key:
        return None
    with _prompt_cache_lock:
        entries = _prompt_cache_mem["entries"]
        if not _prompt_cache_mem["loaded"]:
            entries.update(_prompt_cache_read_disk())
            _prompt_cache_mem["loaded"] = True
        entry = entries.get(key)
        if entry is None:
            entry = _prompt_cache_read_disk().get(key)
            if entry is not None:
                entries[key] = entry
        if entry is None:
            return None
        entry["hits"] = int(entry.get("hits") or 0) + 1
        entry["ts"] = time.time()
        return dict(entry)


def prompt_cache_store(key, raw_prompt, enhanced_prompt, seed=None):
    """写入缓存并按 ts LRU 裁剪；多进程写入按 ts 合并"""
    if not key or not enhanced_prompt:
        return None
    entry = {
        "raw": raw_prompt or "",
        "prompt": enhanced_prompt,
        "seed": int(seed) if seed is not None else None,
        "ts": time.time(),
        "hits": 0,
    }
    with _prompt_cache_lock:
        merged = _prompt_cache_read_disk()
        for k, v in _prompt_cache_mem["entries"].items():
            if k not in merged or (v.get("ts") or 0) >= (merged[k].get("ts") or 0):
                merged[k] = v
        merged[key] = entry
        items = sorted(merged.items(), key=lambda kv: kv[1].get("ts") or 0, reverse=True)
        merged = dict(items[:PROMPT_CACHE_LIMIT])
        _prompt_cache_mem["entries"] = merged
        _prompt_cache_mem["loaded"] = True
        _prompt_cache_write_disk(merged)
    log_debug("[Cache] 已缓存 %d 字提示词 | seed=%s | 共 %d 条"
              % (len(enhanced_prompt), entry["seed"], len(merged)))
    return entry


def prompt_cache_clear():
    with _prompt_cache_lock:
        disk = _prompt_cache_read_disk()
        cleared = max(len(_prompt_cache_mem["entries"]), len(disk))
        _prompt_cache_mem["entries"] = {}
        _prompt_cache_mem["loaded"] = True
        _prompt_cache_write_disk({})
    return {"ok": True, "cleared": cleared}


def _scope_for_workflow(wf):
    if _wf_type(wf or {}) == "image":
        return "image"
    return "local" if (wf or {}).get("backend") == "comfyui" else "cloud"


def _rules_path(scope):
    cfg = _enhancer_cfg(scope)
    name = cfg.get("rules_file") or ENHANCER_DEFAULT_RULES.get(scope, "prompt_rules.md")
    return name if os.path.isabs(name) else os.path.join(BASE_DIR, name)


def _rules_lang(scope):
    """当前规则文件的语言：文件名带 _en 视为英文版"""
    name = os.path.basename(_rules_path(scope)).lower()
    return "en" if "_en" in name else "zh"


def _rules_default_path(scope, basename=None):
    base = basename or os.path.basename(_rules_path(scope))
    return os.path.join(_rules_history_dir(scope), RULES_DEFAULT_DIR, base)


def _rules_history_dir(scope):
    return os.path.join(RULES_HISTORY_DIR, RULE_GROUPS.get(scope, scope))


def _rules_history_files(scope):
    """历史快照(不含默认备份)，按修改时间倒序"""
    d = _rules_history_dir(scope)
    if not os.path.isdir(d):
        return []
    files = [os.path.join(d, f) for f in os.listdir(d)
             if f.startswith("prompt_rules_") and f.endswith(".md")
             and f != RULES_DEFAULT_NAME]
    return sorted(files, key=lambda p: os.path.getmtime(p), reverse=True)


def _read_file(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _write_rules(text, scope):
    with open(_rules_path(scope), "w", encoding="utf-8") as f:
        f.write(text)


def _snapshot_rules(scope):
    """把当前规则存一份带时间戳的快照到 rules_history/<scope>"""
    d = _rules_history_dir(scope)
    os.makedirs(d, exist_ok=True)
    try:
        text = _read_file(_rules_path(scope))
    except OSError:
        return None
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dst = os.path.join(d, "prompt_rules_%s.md" % ts)
    n = 1
    while os.path.exists(dst):
        dst = os.path.join(d, "prompt_rules_%s_%d.md" % (ts, n))
        n += 1
    with open(dst, "w", encoding="utf-8") as f:
        f.write(text)
    # 只保留最近 100 版
    files = _rules_history_files(scope)
    if len(files) > 100:
        for old in files[100:]:
            try:
                os.remove(old)
            except OSError:
                pass
    return dst


def get_rules_info(scope):
    cfg = _enhancer_cfg(scope)
    path = _rules_path(scope)
    try:
        content = _read_file(path)
    except OSError as e:
        return {"ok": False, "error": "规则文件读取失败: %s" % e}
    default_path = _rules_default_path(scope)
    legacy_default = os.path.join(_rules_history_dir(scope), RULES_DEFAULT_NAME)
    active_version = ""
    ensure_builtin_versions(scope)
    for _v in _load_rules_versions(scope):
        if (_v.get("content") or "").strip() == content.strip():
            active_version = _v.get("name") or ""
            break
    return {
        "ok": True,
        "scope": scope,
        "version": active_version,
        "enabled": bool(cfg.get("enabled")),
        "llm": _enhancer_engine(),
        "engine": _enhancer_engine(),
        "model": str((get_settings().get("prompt_enhancer_cloud") or {}).get("model") or DEFAULT_ENHANCER_MODEL),
        "models": ENHANCER_MODELS,
        "lmstudio": get_lmstudio_config(),
        "file": os.path.basename(path),
        "content": content,
        "path": path,
        "lang": _rules_lang(scope),
        "lang_supported": scope in ("cloud", "local", "image"),
        "has_default": os.path.exists(default_path) or os.path.exists(legacy_default),
        "history_count": len(_rules_history_files(scope)),
        "length": len(content),
    }


def save_rules(text, scope):
    _snapshot_rules(scope)
    _write_rules(text, scope)
    return {"ok": True, "scope": scope, "length": len(text),
            "history_count": len(_rules_history_files(scope))}


def restore_rules_default(scope):
    default_path = _rules_default_path(scope)
    if not os.path.exists(default_path):
        default_path = os.path.join(_rules_history_dir(scope), RULES_DEFAULT_NAME)
    if not os.path.exists(default_path):
        return {"ok": False, "error": "默认备份不存在，请先运行一次服务生成备份"}
    text = _read_file(default_path)
    _snapshot_rules(scope)
    _write_rules(text, scope)
    return {"ok": True, "scope": scope, "content": text, "length": len(text)}


def restore_rules_prev(scope):
    files = _rules_history_files(scope)
    if not files:
        return {"ok": False, "error": "没有历史版本可还原"}
    text = _read_file(files[0])
    _snapshot_rules(scope)
    _write_rules(text, scope)
    return {"ok": True, "scope": scope, "content": text, "length": len(text),
            "from": os.path.basename(files[0]),
            "remaining": len(_rules_history_files(scope))}


# ---------- 命名版本（规则库） ----------

def _rules_versions_path(scope):
    return os.path.join(_rules_history_dir(scope), "versions.json")


def _normalize_version(v):
    content = v.get("content") if isinstance(v.get("content"), str) else ""
    baseline = v.get("baseline")
    if not isinstance(baseline, str) or not baseline:
        baseline = content
    hist = v.get("history")
    if not isinstance(hist, list):
        hist = []
    hist = [h for h in hist if isinstance(h, str)][-20:]
    builtin = bool(v.get("builtin"))
    source = v.get("source")
    if not isinstance(source, str) or not source:
        source = (v.get("name") or "") if builtin else ""
    return {"name": v.get("name"), "saved_at": v.get("saved_at", ""),
            "content": content, "baseline": baseline, "history": hist,
            "builtin": builtin, "source": source}


def _load_rules_versions(scope):
    try:
        with open(_rules_versions_path(scope), "r", encoding="utf-8") as f:
            data = json.load(f)
        items = data.get("versions") if isinstance(data, dict) else data
        if isinstance(items, list):
            return [_normalize_version(v) for v in items
                    if isinstance(v, dict) and v.get("name")]
    except (OSError, ValueError):
        pass
    return []


def _write_rules_versions(scope, versions):
    versions = [_normalize_version(v) for v in versions]
    d = _rules_history_dir(scope)
    os.makedirs(d, exist_ok=True)
    tmp = _rules_versions_path(scope) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"versions": versions}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, _rules_versions_path(scope))


def _clean_version_name(name):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(name or "").strip())
    return s[:40].strip()


def ensure_builtin_versions(scope):
    """把 prompt_templates/<video|image>/*.md 作为内置命名版本导入（只补缺，不覆盖）"""
    group = RULE_GROUPS.get(scope, scope)
    if group not in ("video", "image"):
        return
    d = os.path.join(TEMPLATES_DIR, group)
    if not os.path.isdir(d):
        return
    versions = _load_rules_versions(scope)
    names = {v.get("name") for v in versions}
    sources = {v.get("source") for v in versions if v.get("source")}
    changed = False
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for fname in sorted(os.listdir(d)):
        if not fname.lower().endswith(".md"):
            continue
        name = _clean_version_name(os.path.splitext(fname)[0])
        if not name or name in names or name in sources:
            continue
        try:
            content = _read_file(os.path.join(d, fname))
        except OSError:
            continue
        if not content.strip():
            continue
        versions.append({"name": name, "saved_at": now, "content": content,
                         "baseline": content, "history": [], "builtin": True,
                         "source": name})
        names.add(name)
        sources.add(name)
        changed = True
    if changed:
        _write_rules_versions(scope, versions)


def list_rules_versions(scope):
    """命名版本列表，按保存时间倒序（不含正文）"""
    ensure_builtin_versions(scope)
    items = [{"name": v.get("name"),
              "saved_at": v.get("saved_at", ""),
              "length": len(v.get("content") or ""),
              "builtin": bool(v.get("builtin")),
              "has_prev": bool(v.get("history"))}
             for v in _load_rules_versions(scope)]
    return sorted(items, key=lambda x: (x.get("saved_at", ""), x.get("name", "")),
                  reverse=True)


def get_rules_version(scope, name):
    ensure_builtin_versions(scope)
    name = _clean_version_name(name)
    hit = next((v for v in _load_rules_versions(scope) if v.get("name") == name), None)
    if not hit:
        return {"ok": False, "error": "版本不存在: %s" % name}
    return {"ok": True, "scope": scope, "name": name,
            "content": hit.get("content") or "",
            "length": len(hit.get("content") or ""),
            "saved_at": hit.get("saved_at", ""),
            "builtin": bool(hit.get("builtin")),
            "has_prev": bool(hit.get("history")),
            "has_default": (hit.get("content") or "") != (hit.get("baseline") or "")}


def save_rules_version(scope, name, content):
    """保存 / 更新一个命名版本（只改版本库，不改当前生效规则）"""
    name = _clean_version_name(name)
    if not name:
        return {"ok": False, "error": "版本名称不能为空"}
    if not isinstance(content, str) or not content.strip():
        return {"ok": False, "error": "规则内容不能为空"}
    ensure_builtin_versions(scope)
    versions = _load_rules_versions(scope)
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    hit = next((v for v in versions if v.get("name") == name), None)
    if hit:
        old = hit.get("content") or ""
        if old != content:
            hist = list(hit.get("history") or [])
            hist.append(old)
            hit["history"] = hist[-20:]
        hit["content"] = content
        hit["saved_at"] = now
    else:
        versions.append({"name": name, "saved_at": now, "content": content,
                         "baseline": content, "history": [], "builtin": False})
    _write_rules_versions(scope, versions[-80:])
    return {"ok": True, "scope": scope, "name": name, "content": content,
            "length": len(content), "versions": list_rules_versions(scope)}


def restore_rules_version_default(scope, name):
    """把命名版本恢复到它的初始基线（只改版本库）"""
    name = _clean_version_name(name)
    ensure_builtin_versions(scope)
    versions = _load_rules_versions(scope)
    hit = next((v for v in versions if v.get("name") == name), None)
    if not hit:
        return {"ok": False, "error": "版本不存在: %s" % name}
    baseline = hit.get("baseline") or ""
    if not baseline:
        return {"ok": False, "error": "该版本没有默认内容"}
    if (hit.get("content") or "") == baseline:
        return {"ok": True, "scope": scope, "name": name, "content": baseline,
                "length": len(baseline), "versions": list_rules_versions(scope)}
    hist = list(hit.get("history") or [])
    hist.append(hit.get("content") or "")
    hit["history"] = hist[-20:]
    hit["content"] = baseline
    hit["saved_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _write_rules_versions(scope, versions)
    return {"ok": True, "scope": scope, "name": name, "content": baseline,
            "length": len(baseline), "versions": list_rules_versions(scope)}


def restore_rules_version_prev(scope, name):
    """把命名版本恢复到它自己的上一版（只改版本库）"""
    name = _clean_version_name(name)
    ensure_builtin_versions(scope)
    versions = _load_rules_versions(scope)
    hit = next((v for v in versions if v.get("name") == name), None)
    if not hit:
        return {"ok": False, "error": "版本不存在: %s" % name}
    hist = list(hit.get("history") or [])
    if not hist:
        return {"ok": False, "error": "该模板没有上一版"}
    prev = hist.pop()
    hit["history"] = hist
    hit["content"] = prev
    hit["saved_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _write_rules_versions(scope, versions)
    return {"ok": True, "scope": scope, "name": name, "content": prev,
            "length": len(prev), "versions": list_rules_versions(scope)}


def use_rules_version(scope, name, content=None):
    """把某个版本（或文本框当前内容）应用为共享生效规则"""
    name = _clean_version_name(name)
    if content is None:
        hit = next((v for v in _load_rules_versions(scope) if v.get("name") == name), None)
        if not hit:
            return {"ok": False, "error": "版本不存在: %s" % name}
        content = hit.get("content") or ""
    if not isinstance(content, str) or not content.strip():
        return {"ok": False, "error": "规则内容不能为空"}
    _snapshot_rules(scope)
    _write_rules(content, scope)
    return {"ok": True, "scope": scope, "name": name, "content": content,
            "length": len(content), "versions": list_rules_versions(scope),
            "history_count": len(_rules_history_files(scope))}


def delete_rules_version(scope, name):
    """只删版本库里的命名版本，不动当前生效规则；内置模板不可删"""
    name = _clean_version_name(name)
    versions = _load_rules_versions(scope)
    hit = next((v for v in versions if v.get("name") == name), None)
    if not hit:
        return {"ok": False, "error": "版本不存在: %s" % name}
    if hit.get("builtin"):
        return {"ok": False, "error": "内置模板不能删除；可编辑后另存为新版本"}
    remaining = [v for v in versions if v.get("name") != name]
    _write_rules_versions(scope, remaining)
    return {"ok": True, "scope": scope, "name": name,
            "versions": list_rules_versions(scope)}


def rename_rules_version(scope, name, new_name):
    """给命名版本改名；内置模板不改名（避免下次启动被重新导入成两份）"""
    old = _clean_version_name(name)
    new = _clean_version_name(new_name)
    if not old or not new:
        return {"ok": False, "error": "模板名称不能为空"}
    if old == new:
        return {"ok": True, "scope": scope, "name": new, "old_name": old,
                "versions": list_rules_versions(scope)}
    ensure_builtin_versions(scope)
    versions = _load_rules_versions(scope)
    hit = next((v for v in versions if v.get("name") == old), None)
    if not hit:
        return {"ok": False, "error": "版本不存在: %s" % old}
    if any(v.get("name") == new for v in versions):
        return {"ok": False, "error": "模板名称已存在: %s" % new}
    hit["name"] = new
    hit["saved_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _write_rules_versions(scope, versions)
    return {"ok": True, "scope": scope, "name": new, "old_name": old,
            "versions": list_rules_versions(scope)}


class _SettingsFileLock:
    """跨进程写锁：多个端口同时改 settings 时串行化读改写"""

    def __enter__(self):
        self._fp = open(WORKFLOWS_FILE + ".lock", "a+")
        try:
            import msvcrt
            self._fp.seek(0)
            msvcrt.locking(self._fp.fileno(), msvcrt.LK_LOCK, 1)
        except Exception:
            pass
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            import msvcrt
            self._fp.seek(0)
            msvcrt.locking(self._fp.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        try:
            self._fp.close()
        except Exception:
            pass
        return False


def _save_settings(settings):
    """把 settings 合并写回 workflows.json（带跨进程锁），返回错误字符串或 None"""
    try:
        with _SettingsFileLock():
            with open(WORKFLOWS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            merged = dict(data.get("settings") or {})
            merged.update(settings or {})
            data["settings"] = merged
            tmp = WORKFLOWS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, WORKFLOWS_FILE)
    except Exception as e:
        return "写入 workflows.json 失败: %s" % e
    load_config()
    return None


def _mutate_settings(mutator):
    """基于磁盘最新 settings 做定向修改，避免多端口进程内存过期互相覆盖"""
    try:
        with _SettingsFileLock():
            with open(WORKFLOWS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            s = data.get("settings")
            if not isinstance(s, dict):
                s = {}
            mutator(s)
            data["settings"] = s
            tmp = WORKFLOWS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, WORKFLOWS_FILE)
    except Exception as e:
        return "写入 workflows.json 失败: %s" % e
    load_config()
    return None


def _mutate_config(mutator):
    """基于磁盘最新配置做定向修改（跨进程锁），返回错误字符串或 None"""
    try:
        with _SettingsFileLock():
            with open(WORKFLOWS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            mutator(data)
            tmp = WORKFLOWS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, WORKFLOWS_FILE)
    except Exception as e:
        return "写入 workflows.json 失败: %s" % e
    load_config()
    return None


def _update_enhancer_cfg(scope, **updates):
    """更新某套提示词优化配置并写回 workflows.json"""
    key = ENHANCER_CFG_KEYS.get(scope)
    if not key:
        return {"ok": False, "error": "未知作用域: %s" % scope}

    def _m(s):
        cfg = dict(s.get(key) or {})
        cfg.update(updates)
        s[key] = cfg

    err = _mutate_settings(_m)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "scope": scope}


def _set_port_enhancer_enabled(enabled):
    """把开关同步到当前端口配置，避免端口页与端口管理状态不一致"""
    try:
        policy = runtime_plan.port_policy(ACTIVE_PORT)
    except Exception:
        policy = None
    if not policy:
        return
    port_id = str(policy.get("id") or "")

    def _m(data):
        for port in data.get("ports") or []:
            if str(port.get("id")) == port_id:
                port.setdefault("enhancer", {})["enabled"] = bool(enabled)
                break

    _mutate_config(_m)


def set_enhancer_enabled(scope, enabled):
    """开关某套提示词优化，写回 workflows.json；端口页操作同时更新端口配置"""
    r = _update_enhancer_cfg(scope, enabled=bool(enabled))
    if r.get("ok"):
        r["enabled"] = bool(enabled)
        _set_port_enhancer_enabled(bool(enabled))
    return r


def set_enhancer_engine(engine):
    """切换云端 / 本地共用的提示词优化引擎，写回 workflows.json"""
    engine = (engine or "").strip().lower()
    if engine not in ("runninghub", "comfyui", "lmstudio"):
        return {"ok": False, "error": "engine 只能是 runninghub、comfyui 或 lmstudio"}
    def _m(s):
        s["prompt_enhancer_engine"] = engine
        local = dict(s.get("prompt_enhancer_local") or {})
        local["llm"] = engine
        s["prompt_enhancer_local"] = local
        if engine == "lmstudio":
            lm = dict(s.get("prompt_enhancer_lmstudio") or {})
            lm.setdefault("base_url", LMSTUDIO_DEFAULT_URL)
            lm.setdefault("api_key", "lm-studio")
            lm.setdefault("unload_after", True)
            lm.setdefault("load_before", True)
            lm.setdefault("ttl", 120)
            lm.setdefault("context", 8192)
            s["prompt_enhancer_lmstudio"] = lm

    err = _mutate_settings(_m)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "engine": engine}


def set_enhancer_model(model):
    """切换云端 RunningHub 提示词优化模型，写回 workflows.json"""
    model = (model or "").strip()
    if model not in [m["id"] for m in ENHANCER_MODELS]:
        return {"ok": False, "error": "不支持的优化模型: %s" % model}
    r = _update_enhancer_cfg("cloud", model=model)
    if r.get("ok"):
        r["model"] = model
    return r


def set_local_image_mode(mode):
    """切换本地图片出图模式（standard / fast / qwen），写回 workflows.json"""
    mode = str(mode or "").strip().lower()
    if mode not in ("standard", "fast", "qwen"):
        return {"ok": False, "error": "不支持的图片模式"}
    if mode not in ("standard", "fast") and (ACTIVE_PORT or 0) != 8004:
        return {"ok": False, "error": "该图片模式仅在 8004 端口可用"}
    with _config_lock:
        s = _global_config["settings"]
        s["local_image_mode"] = mode
        settings = json.loads(json.dumps(s, ensure_ascii=False))
    err = _save_settings(settings)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "mode": mode}


def _policy_mode_name(mode):
    """模式 -> 当前工作流显示名（本地/云端共用）"""
    for group in ("local_h3", "cloud_h3"):
        for w in _global_config["workflows"]:
            if (w.get("variant_group") == group
                    and (w.get("variant") or "standard") == mode):
                return w.get("name") or mode
    return mode


def set_video_mode(mode):
    """切换两端共用的视频模式（输出策略），本地/云端一起生效"""
    mode = (mode or "").strip().lower()
    if mode not in ALL_VIDEO_MODES:
        return {"ok": False, "error": "mode 只能是 %s" % " / ".join(ALL_VIDEO_MODES)}
    def _m(s):
        p = dict(s.get("output_policy") or {})
        p["video_mode"] = mode
        s["output_policy"] = p
        # 同步旧键，兼容仍在读旧键的旧版页面/脚本
        s["local_h3_variant"] = mode
        s["cloud_h3_variant"] = mode
    err = _mutate_settings(_m)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "mode": mode, "name": _policy_mode_name(mode)}


def set_local_h3_variant(mode):
    """兼容旧接口：本地模式现在写入两端共用的 output_policy.video_mode"""
    return set_video_mode(mode)


def get_updream_wan3_config():
    s = get_settings()
    cfg = s.get("updream_wan3") if isinstance(s.get("updream_wan3"), dict) else {}
    return {
        "ignore_resolution": bool(cfg.get("ignore_resolution", False)),
        "model": str(cfg.get("model") or "wan-3.0"),
        "cli": str(cfg.get("cli") or ""),
        "project": str(cfg.get("project") or ""),
    }


def set_updream_wan3_config(ignore_resolution=None, model=None, cli=None, project=None):
    def _m(s):
        cfg = dict(s.get("updream_wan3") or {})
        if ignore_resolution is not None:
            cfg["ignore_resolution"] = bool(ignore_resolution)
        if model:
            cfg["model"] = str(model).strip()
        if cli is not None:
            cfg["cli"] = str(cli).strip()
        if project is not None:
            cfg["project"] = str(project).strip()
        s["updream_wan3"] = cfg
    err = _mutate_settings(_m)
    if err:
        return {"ok": False, "error": err}
    out = {"ok": True}
    out.update(get_updream_wan3_config())
    return out


def set_cloud_h3_variant(mode):
    """兼容旧接口：云端模式现在写入两端共用的 output_policy.video_mode"""
    return set_video_mode(mode)


def set_local_upscale(mode, factor=None, params=None):
    """切换超分方案（off/rtx/seedvr2/relayvsr）并保存参数，两端共用"""
    raw_mode = (mode or "").strip().lower()
    legacy_variant = {"seedvr2_7b": "7b", "relayvsr4": "4x"}.get(raw_mode)
    mode = comfy_normalize_upscale_mode(raw_mode)
    if mode not in ("off", "rtx", "seedvr2", "relayvsr"):
        return {"ok": False, "error": "mode 只能是 off / rtx / seedvr2 / relayvsr"}
    all_params = {}

    def _m(s):
        p = dict(s.get("output_policy") or {})
        saved = dict(p.get("upscale_params") or {})
        if mode != "off":
            base = dict(saved.get(mode) or {})
            if legacy_variant:
                if mode == "seedvr2":
                    base["model"] = legacy_variant
                else:
                    base["variant"] = legacy_variant
            if factor is not None:
                try:
                    base["scale"] = float(factor)
                except (TypeError, ValueError):
                    pass
            if isinstance(params, dict):
                base.update(params)
            saved[mode] = comfy_sanitize_upscale_params(mode, base)
        p["upscale"] = mode
        p["upscale_params"] = saved
        s["output_policy"] = p
        s["local_upscale"] = mode
        s.pop("local_upscale_factor", None)
        s["local_upscale_params"] = saved
        for m in ("rtx", "seedvr2", "relayvsr"):
            all_params[m] = comfy_sanitize_upscale_params(m, saved.get(m) or {})

    err = _mutate_settings(_m)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "mode": mode,
            "params": all_params.get(mode), "all_params": all_params}


def set_local_user_mp(megapixels, ignore_resolution=None):
    """手动 megapixels + 忽略 updream 分辨率，两端共用（仅 user megapixels 模式生效）"""
    try:
        mp = float(megapixels)
    except (TypeError, ValueError):
        return {"ok": False, "error": "megapixels 必须是 0.1–4.0 之间的数字"}
    if not (0.1 <= mp <= 4.0):
        return {"ok": False, "error": "megapixels 必须在 0.1–4.0 之间"}
    mp = round(mp, 4)
    ignore = bool(ignore_resolution) if ignore_resolution is not None else None

    def _m(s):
        p = dict(s.get("output_policy") or {})
        p["user_megapixels"] = mp
        if ignore is not None:
            p["ignore_resolution"] = ignore
        s["output_policy"] = p
        s["local_user_megapixels"] = mp
        if ignore is not None:
            s["local_ignore_resolution"] = ignore

    err = _mutate_settings(_m)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "megapixels": mp,
            "ignore_resolution": bool(get_output_policy()["ignore_resolution"])}


def set_long_video_config(enabled=None, force_all=None):
    """长视频开关（写 settings.long_video；其余固定参数只落盘，不在界面暴露）"""
    def _m(s):
        cfg = dict(long_video.LONG_VIDEO_DEFAULTS)
        cfg.update(dict(s.get("long_video") or {}))
        if enabled is not None:
            cfg["enabled"] = bool(enabled)
        if force_all is not None:
            cfg["force_all"] = bool(force_all)
            if force_all:
                cfg["enabled"] = True
        s["long_video"] = cfg

    err = _mutate_settings(_m)
    if err:
        return {"ok": False, "error": err}
    cfg = long_video.long_video_config(get_settings())
    return {"ok": True, "enabled": cfg["enabled"], "force_all": cfg["force_all"]}


def long_video_api_info():
    """WebUI 长视频卡：开关 + 拆段规则文件内容"""
    cfg = long_video.long_video_config(get_settings())
    path = long_video.ensure_rules_file(cfg)
    content, err = long_video.read_rules(cfg)
    return {"ok": not err,
            "enabled": cfg["enabled"],
            "force_all": cfg["force_all"],
            "rules_file": os.path.basename(path),
            "rules_path": path,
            "rules_content": content,
            "error": err or ""}


def init_rules_backup(scope):
    """首次启动时按规则文件生成默认备份（中文/英文各自独立）"""
    d = _rules_history_dir(scope)
    os.makedirs(d, exist_ok=True)
    default_dir = os.path.join(d, RULES_DEFAULT_DIR)
    os.makedirs(default_dir, exist_ok=True)

    names = {os.path.basename(_rules_path(scope)),
             "prompt_rules_video.md", "prompt_rules_video_en.md",
             "prompt_rules_image.md"}

    for fname in names:
        dst = os.path.join(default_dir, fname)
        if os.path.exists(dst):
            continue
        try:
            text = _read_file(os.path.join(BASE_DIR, fname))
        except OSError:
            continue
        with open(dst, "w", encoding="utf-8") as f:
            f.write(text)
        log_info("[Rules] 已生成 %s 默认备份: %s" % (scope, dst))

    # 兼容旧版单文件备份
    legacy = os.path.join(d, RULES_DEFAULT_NAME)
    if not os.path.exists(legacy):
        try:
            text = _read_file(_rules_path(scope))
        except OSError:
            return
        with open(legacy, "w", encoding="utf-8") as f:
            f.write(text)


# ============================ 通用工具 ============================

def parse_seedance_content(content_list):
    prompt = ""
    images, videos, audios = [], [], []
    for item in content_list or []:
        if not isinstance(item, dict):
            continue
        itype = item.get("type")
        if itype == "text":
            prompt = item.get("text", "")
        elif itype == "image_url":
            iu = item.get("image_url")
            if isinstance(iu, dict):
                url = iu.get("url")
            elif isinstance(iu, str):
                url = iu
            else:
                url = None
            if url:
                images.append(url)
        elif itype == "video_url":
            vu = item.get("video_url")
            if isinstance(vu, dict):
                url = vu.get("url")
            elif isinstance(vu, str):
                url = vu
            else:
                url = None
            if url:
                videos.append(url)
        elif itype == "audio_url":
            au = item.get("audio_url")
            if isinstance(au, dict):
                url = au.get("url")
            elif isinstance(au, str):
                url = au
            else:
                url = None
            if url:
                audios.append(url)
    return prompt, images, videos, audios


# RunningHub HTTP 客户端与 Magi-2 报文体见 updream_proxy.runninghub_client（入口处已重导出）


def rh_build_node_info_list(mapping, prompt, images, videos, audios, ratio, duration,
                            body_megapixels=None, body_resolution="", wf=None, seed=None,
                            policy=None):
    m = mapping
    nodes = []
    direct = m.get("direct_api", False)
    # direct_api 模式: nodeId=参数名, fieldName="value"
    FIELD = "value" if direct else None
    policy = policy or get_output_policy()
    wf = wf or {}
    tiers = wf.get("resolution_tiers") or {}
    tier = comfy_tier(body_resolution)
    profile = tiers.get(tier) or tiers.get("default") or {}
    # 手动 megapixels：仅在“忽略 updream 分辨率”时跳过档位
    manual_mp = None
    if m.get("manual_megapixels") and policy.get("ignore_resolution", True):
        manual_mp = max(0.1, min(float(policy.get("user_megapixels") or 0.98), 4.0))

    if m.get("prompt_node"):
        field = m.get("prompt_field", FIELD or "value")
        nodes.append({"nodeId": m["prompt_node"], "fieldName": field, "fieldValue": prompt})

    mp_used = None
    if m.get("resolution_node"):
        if direct:
            # aspectRatio 用简单比例 "9:16"
            simple_ratio = (ratio or "16:9").strip()
            if ":" not in simple_ratio:
                simple_ratio = RATIO_MAP.get(simple_ratio, "16:9")
                if "(" in simple_ratio:
                    simple_ratio = simple_ratio.split(" ")[0]
            nodes.append({"nodeId": m["resolution_node"], "fieldName": FIELD, "fieldValue": simple_ratio})
            # resolution 质量字段 (标准API: 480p/768p/1080p)
            res_field = m.get("resolution_field")
            if res_field:
                std_res_map = {"480p": "480p", "480": "480p", "720p": "768p", "720": "768p",
                               "768p": "768p", "1080p": "1080p", "1080": "1080p"}
                res_val = std_res_map.get(str(body_resolution).lower().strip(),
                                          m.get("default_resolution", "1080p"))
                nodes.append({"nodeId": res_field, "fieldName": FIELD, "fieldValue": res_val})
        else:
            ratio_map = (COMFY_RATIO_MAP
                         if (m.get("ratio_labels") == "comfy"
                             or _mapping_transform(m, "ratio") == "ratio_comfy")
                         else RATIO_MAP)
            ar = ratio_map.get(str(ratio or "16:9").strip(), "16:9 (Widescreen)")
            ratio_field = m.get("resolution_ratio_field", "aspect_ratio")
            if ratio_field == "aspectRatio":
                simple_ratio = (ratio or "16:9").strip()
                if ":" not in simple_ratio:
                    simple_ratio = RATIO_MAP.get(simple_ratio, "16:9")
                    if "(" in simple_ratio:
                        simple_ratio = simple_ratio.split(" ")[0]
                nodes.append({"nodeId": m["resolution_node"], "fieldName": ratio_field, "fieldValue": simple_ratio})
            else:
                nodes.append({"nodeId": m["resolution_node"], "fieldName": ratio_field, "fieldValue": ar})
            res_field = m.get("resolution_field")
            if res_field:
                default_res = m.get("default_resolution", "2k")
                res_val = body_resolution if body_resolution else default_res
                nodes.append({"nodeId": m["resolution_node"], "fieldName": res_field, "fieldValue": res_val})
            mp_node = m.get("megapixels_node")
            if mp_node:
                mp_field = m.get("megapixels_field", "select")
                default_mp = m.get("default_megapixels", 0.5)
                res_lower = str(body_resolution).lower().strip()
                if res_lower in ("480p", "480", "sd"):
                    select_val = 1
                elif res_lower in ("720p", "720", "hd"):
                    select_val = 2
                elif body_megapixels is not None:
                    select_val = 1 if float(body_megapixels) <= 0.5 else 2
                else:
                    select_val = 1 if float(default_mp) <= 0.5 else 2
                nodes.append({"nodeId": mp_node, "fieldName": mp_field, "fieldValue": select_val})
                nodes.append({"nodeId": mp_node, "fieldName": "sel_mode", "fieldValue": False})
            elif not res_field:
                mp_field = m.get("resolution_mp_field", "megapixels")
                default_mp = m.get("default_megapixels", 0.5)
                mp_map = {str(k).lower().strip(): v for k, v in (m.get("resolution_mp_map") or {}).items()}
                res_lower = str(body_resolution or "").lower().strip()
                fixed_mp = profile.get("fixed_megapixels", m.get("fixed_megapixels"))
                # 优先级：手动 MP > 档位表 > 固定档位 > 请求 MP > 默认
                if manual_mp is not None:
                    mp_val = manual_mp
                elif res_lower in mp_map:
                    mp_val = mp_map[res_lower]
                elif fixed_mp is not None:
                    mp_val = fixed_mp
                elif body_megapixels is not None:
                    mp_val = body_megapixels
                else:
                    mp_val = default_mp
                nodes.append({"nodeId": m["resolution_node"], "fieldName": mp_field, "fieldValue": mp_val})
                mp_used = float(mp_val)
                # 双遍工作流的一采选择器：像素数按比例缩小
                sec_id = str(m.get("secondary_resolution_node") or "")
                if sec_id:
                    try:
                        sec_mp = round(mp_used * float(m.get("secondary_megapixels_ratio", 0.385)), 4)
                    except (TypeError, ValueError):
                        sec_mp = round(mp_used * 0.385, 4)
                    nodes.append({"nodeId": sec_id, "fieldName": m.get("resolution_field", "aspect_ratio"),
                                  "fieldValue": ar})
                    nodes.append({"nodeId": sec_id, "fieldName": mp_field, "fieldValue": sec_mp})
                    nodes.append({"nodeId": sec_id, "fieldName": "multiple", "fieldValue": 32})
                nodes.append({"nodeId": m["resolution_node"], "fieldName": "multiple", "fieldValue": 32})

    if m.get("duration_node"):
        try:
            if str(m.get("duration_unit") or "").lower() == "seconds":
                dur = float(duration) if duration is not None else 5.0
                dur = max(1.0, min(dur, 30.0))
                if dur.is_integer():
                    dur = int(dur)
            else:
                dur = comfy_frames(duration)
                if direct:
                    dur = max(4, min(int(duration or 5), 15))
        except (TypeError, ValueError):
            dur = 5
        field = m.get("duration_field", FIELD or "value")
        nodes.append({"nodeId": m["duration_node"], "fieldName": field, "fieldValue": dur})

    if m.get("seed_node") and seed is not None:
        nodes.append({"nodeId": m["seed_node"],
                      "fieldName": m.get("seed_field", "noise_seed"),
                      "fieldValue": int(seed)})

    # 收尾缩放：禁用裁切/拉伸，保持模型原生尺寸（只覆盖宽高，不改连线）
    post = m.get("postprocess") or wf.get("postprocess") or {}
    post_id = str(post.get("final_resize_node") or "")
    fixed_short = profile.get("fixed_short_side", m.get("fixed_short_side"))
    if post_id and mp_used is not None and (tier or fixed_short):
        target = comfy_target_dims(ratio, body_resolution or "", fixed_short)
        gen = comfy_selector_dims(ratio, mp_used) if target else None
        if gen:
            # 屏蔽收尾裁切/拉伸：保持模型原生尺寸，不再套目标比例
            for k, v in (("width", gen[0]), ("height", gen[1]), ("crop", "disabled")):
                nodes.append({"nodeId": post_id, "fieldName": k, "fieldValue": v})

    # 默认固定参数 (如 audioMode=native)
    for k, v in (m.get("default_params") or {}).items():
        nodes.append({"nodeId": k, "fieldName": FIELD or "value", "fieldValue": v})

    # 参考图
    for i, img in enumerate(images[:len(m.get("ref_image_nodes") or [])]):
        fn = FIELD if direct else "image"
        nodes.append({"nodeId": m["ref_image_nodes"][i], "fieldName": fn, "fieldValue": img})
    # 参考视频
    for i, vid in enumerate(videos[:len(m.get("ref_video_nodes") or [])]):
        fn = FIELD if direct else "video"
        nodes.append({"nodeId": m["ref_video_nodes"][i], "fieldName": fn, "fieldValue": vid})
    # 参考音频 (direct_api 模式: 第一个作为 driveAudio 必填)
    for i, aud in enumerate(audios[:len(m.get("ref_audio_nodes") or [])]):
        fn = FIELD if direct else "audio"
        nodes.append({"nodeId": m["ref_audio_nodes"][i], "fieldName": fn, "fieldValue": aud})
    return nodes


# ============================ 生成数量（多图） ============================

MAX_IMAGE_COUNT = 10


def image_request_count(body):
    """从请求体取生成数量（OpenAI n / count / num_images），夹在 1..10。"""
    if not isinstance(body, dict):
        return 1
    raw = body.get("n", body.get("count", body.get("num_images", 1)))
    if isinstance(raw, bool):
        return 1
    try:
        count = int(raw)
    except (TypeError, ValueError):
        return 1
    if count < 1:
        return 1
    try:
        cap = int(get_settings().get("image_max_count") or MAX_IMAGE_COUNT)
    except (TypeError, ValueError):
        cap = MAX_IMAGE_COUNT
    cap = max(1, min(cap, MAX_IMAGE_COUNT))
    return min(count, cap)


def image_seed_for(body, index, mapping):
    """多图时给每张换一个种子；没有种子映射时返回 None。"""
    if not (mapping.get("seed_node") and mapping.get("seed_field")):
        return None
    base = body.get("seed") if isinstance(body, dict) else None
    try:
        base = int(base)
    except (TypeError, ValueError):
        base = None
    if base is None:
        return random.randint(0, 2 ** 31 - 1)
    return base + int(index)


def run_image_batch(count, one):
    """串行执行 N 次单图生成；one(index) -> (url, error)。"""
    total = max(1, int(count or 1))
    urls = []
    for index in range(total):
        url, error = one(index)
        if error:
            return None, "第 %d/%d 张失败：%s" % (index + 1, total, error)
        if not url:
            return None, "第 %d/%d 张没有返回图片" % (index + 1, total)
        urls.append(url)
    return urls, None


# ============================ 本地 ComfyUI 后端 ============================

def comfy_base_url():
    return (get_settings().get("comfyui_url") or "http://127.0.0.1:8188").rstrip("/")


def _init_comfyui_settings():
    """兼容旧配置：从 comfyui_url 反推 host/port，补齐缺失字段"""
    s = _global_config["settings"]
    parsed = None
    try:
        parsed = urlparse(s.get("comfyui_url") or "")
    except Exception:
        parsed = None
    if not s.get("comfyui_host"):
        s["comfyui_host"] = (parsed.hostname if parsed and parsed.hostname else "127.0.0.1")
    if not s.get("comfyui_port"):
        s["comfyui_port"] = (parsed.port if parsed and parsed.port else 8188)
    s.setdefault("comfyui_dir", "")


def resolve_comfyui_dir(directory):
    """安装路径支持相对写法（相对 runninghub_api 目录），整体搬移文件夹不会失效"""
    directory = (directory or "").strip().strip('"')
    if not directory:
        return ""
    if os.path.isabs(directory):
        return directory
    return os.path.normpath(os.path.join(BASE_DIR, directory))


def get_comfyui_config():
    s = get_settings()
    host = s.get("comfyui_host") or "127.0.0.1"
    try:
        port = int(s.get("comfyui_port") or 8188)
    except (TypeError, ValueError):
        port = 8188
    return {
        "host": host,
        "port": port,
        "url": (s.get("comfyui_url") or "http://%s:%d" % (host, port)).rstrip("/"),
        "dir": s.get("comfyui_dir") or "",
    }


def save_comfyui_config(host, port, directory):
    host = (host or "").strip()
    if host.startswith("http://") or host.startswith("https://"):
        parsed = urlparse(host)
        host = parsed.hostname or ""
        if parsed.port and not port:
            port = parsed.port
    host = host or "127.0.0.1"
    try:
        port = int(port)
    except (TypeError, ValueError):
        return False, "端口必须是数字", None
    if not (1 <= port <= 65535):
        return False, "端口范围 1-65535", None
    directory = (directory or "").strip().strip('"')
    url = "http://%s:%d" % (host, port)
    with _config_lock:
        s = _global_config["settings"]
        s["comfyui_host"] = host
        s["comfyui_port"] = port
        s["comfyui_url"] = url
        s["comfyui_dir"] = directory
        settings = json.loads(json.dumps(s, ensure_ascii=False))
    try:
        with open(WORKFLOWS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        merged = dict(data.get("settings") or {})
        merged.update(settings or {})
        data["settings"] = merged
        with open(WORKFLOWS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return False, "写入 workflows.json 失败: %s" % e, None
    return True, None, {"host": host, "port": port, "url": url, "dir": directory}


def probe_comfyui(host, port, timeout=3):
    try:
        port = int(port or 8188)
    except (TypeError, ValueError):
        return False, None, "端口必须是数字"
    url = "http://%s:%d" % ((host or "127.0.0.1").strip(), port)
    try:
        r = httpx.get(url + "/system_stats", timeout=timeout)
        if r.status_code == 200:
            return True, url, None
        return False, url, "HTTP %s" % r.status_code
    except Exception as e:
        return False, url, "无法连接: %s" % e


def comfy_check_available(timeout=5):
    url = comfy_base_url()
    try:
        r = httpx.get(url + "/system_stats", timeout=timeout)
        if r.status_code == 200:
            return True, url, None
        return False, url, "HTTP %s" % r.status_code
    except Exception as e:
        return False, url, "无法连接 ComfyUI: %s" % e


def comfy_wait_available(max_wait=60, interval=3):
    """ComfyUI 启动较慢，提交前最多等 max_wait 秒"""
    waited = 0
    while True:
        ok, url, err = comfy_check_available(timeout=3)
        if ok or waited >= max_wait:
            return ok, url, err
        time.sleep(interval)
        waited += interval


def _guess_ext(mime, default="png"):
    mime = (mime or "").split(";")[0].strip().lower()
    if mime in MIME_EXT:
        return MIME_EXT[mime]
    ext = mime.split("/")[-1] if "/" in mime else ""
    return ext if ext and len(ext) <= 5 else default


def comfy_upload_bytes(raw, filename, timeout=180):
    """上传参考图/音频到 ComfyUI 的 input 目录，返回可被 LoadImage/LoadAudio 引用的文件名"""
    url = comfy_base_url() + "/upload/image"
    try:
        r = httpx.post(url, files={"image": (filename, raw)},
                       data={"overwrite": "true", "type": "input"}, timeout=timeout)
    except Exception as e:
        return None, "上传到 ComfyUI 失败: %s" % e
    if r.status_code >= 400:
        return None, "上传到 ComfyUI 失败 HTTP %s: %s" % (r.status_code, r.text[:200])
    try:
        d = r.json()
    except Exception:
        return None, "ComfyUI 上传响应非 JSON: %s" % r.text[:200]
    name = d.get("name")
    if not name:
        return None, "ComfyUI 上传响应缺少 name: %s" % r.text[:200]
    sub = d.get("subfolder") or ""
    return (sub + "/" + name) if sub else name, None


def comfy_submit_workflow(workflow, timeout=120, extra_workflow=None):
    url = comfy_base_url() + "/prompt"
    client_id = "updream-" + uuid.uuid4().hex[:12]
    body = {"prompt": workflow, "client_id": client_id}
    if extra_workflow:
        # 让 ComfyUI 把 UI 版工作流写进输出文件元数据，可在界面里直接 Load 出节点
        body["extra_data"] = {"extra_pnginfo": {"workflow": extra_workflow}}
    try:
        r = httpx.post(url, json=body, timeout=timeout)
    except Exception as e:
        return None, "提交到 ComfyUI 失败: %s" % e
    if r.status_code >= 400:
        return None, "ComfyUI 拒绝工作流 HTTP %s: %s" % (r.status_code, r.text[:600])
    try:
        d = r.json()
    except Exception:
        return None, "ComfyUI 响应非 JSON: %s" % r.text[:300]
    node_errors = d.get("node_errors") or {}
    if node_errors:
        return None, "工作流节点校验失败: %s" % json.dumps(node_errors, ensure_ascii=False)[:800]
    prompt_id = d.get("prompt_id")
    if not prompt_id:
        return None, "ComfyUI 响应缺少 prompt_id: %s" % r.text[:300]
    return prompt_id, None


def _is_api_link(value):
    return (isinstance(value, list) and len(value) == 2
            and all(isinstance(x, int) for x in value))


def comfy_load_ui_workflow(wf):
    """读取与 API 工作流配套的 UI 版 JSON"""
    ui_file = str((wf or {}).get("ui_file") or "").strip()
    if not ui_file:
        return None
    path = ui_file if os.path.isabs(ui_file) else os.path.join(BASE_DIR, ui_file)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        log_debug("[ComfyUI] UI 工作流读取失败: %s (%s)" % (path, e))
        return None


def comfy_patch_ui_workflow(ui_wf, api_wf):
    """把本次实际参数回填到 UI 图（节点 id 与 API 一致）"""
    if not isinstance(ui_wf, dict) or not isinstance(api_wf, dict):
        return ui_wf
    nodes = {str(n.get("id")): n for n in (ui_wf.get("nodes") or [])}
    for nid, api_node in api_wf.items():
        ui_node = nodes.get(str(nid))
        if not ui_node:
            continue
        wv = ui_node.get("widgets_values")
        if not isinstance(wv, list) or not wv:
            continue
        inputs = api_node.get("inputs") or {}
        ntype = str(ui_node.get("type") or "")
        if ntype == "CLIPTextEncode" and isinstance(inputs.get("text"), str):
            wv[0] = inputs["text"]
        elif ntype in ("LoadImage", "LoadAudio"):
            val = inputs.get("image") if ntype == "LoadImage" else inputs.get("audio")
            if isinstance(val, str):
                wv[0] = val
        elif ntype == "ResolutionSelector":
            if isinstance(inputs.get("aspect_ratio"), str):
                wv[0] = inputs["aspect_ratio"]
            if len(wv) > 1 and isinstance(inputs.get("megapixels"), (int, float)):
                wv[1] = inputs["megapixels"]
        elif "value" in inputs and isinstance(inputs["value"], (str, int, float)) \
                and not _is_api_link(inputs["value"]):
            # PrimitiveString / PrimitiveStringMultiline / 各类常量节点
            wv[0] = inputs["value"]
        elif "noise_seed" in inputs and not _is_api_link(inputs["noise_seed"]):
            wv[0] = inputs["noise_seed"]
        elif "seed" in inputs and not _is_api_link(inputs["seed"]):
            wv[0] = inputs["seed"]
    return ui_wf


def comfy_save_ui_workflow(task_id, ui_wf):
    """按任务 id 存一份 UI 工作流到 ComfyUI 的 workflows 目录，方便直接在界面打开"""
    if not ui_wf or not task_id:
        return None
    base = str(get_settings().get("comfyui_dir") or "ComfyUI_windows_portable")
    if not os.path.isabs(base):
        base = os.path.join(BASE_DIR, base)
    dest = os.path.join(base, "ComfyUI", "user", "default", "workflows", "Updream")
    try:
        os.makedirs(dest, exist_ok=True)
        path = os.path.join(dest, "%s.json" % task_id)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ui_wf, f, ensure_ascii=False, indent=2)
        files = [os.path.join(dest, n) for n in os.listdir(dest) if n.endswith(".json")]
        files.sort(key=os.path.getmtime, reverse=True)
        for old in files[100:]:
            try:
                os.remove(old)
            except OSError:
                pass
        return path
    except Exception as e:
        log_debug("[ComfyUI] UI 工作流保存失败: %s" % e)
        return None


def _comfy_find_video(entry):
    outputs = (entry or {}).get("outputs") or {}
    # LongForge 的成片在 longforge UI 元数据里，不在 videos/images 数组
    for out in outputs.values():
        if not isinstance(out, dict):
            continue
        for item in out.get("longforge") or []:
            if not isinstance(item, dict):
                continue
            preview = item.get("preview") or ((item.get("head") or {}).get("preview") or {}).get("file")
            if not preview:
                continue
            rel = str(preview).replace("\\", "/")
            if "/comfyui/output/" in rel.lower():
                rel = rel[rel.lower().index("/comfyui/output/") + len("/comfyui/output/"):]
            elif rel.lower().startswith("comfyui/output/"):
                rel = rel[len("comfyui/output/"):]
            rel = rel.lstrip("/")
            name = rel.rsplit("/", 1)[-1]
            sub = rel[:-len(name)].rstrip("/")
            if name.lower().endswith(VIDEO_EXTS):
                return {"filename": name, "subfolder": sub, "type": "output"}
    best = None
    best_area = -1
    for _nid, out in outputs.items():
        if not isinstance(out, dict):
            continue
        for key in ("videos", "images", "gifs", "h3_video"):
            vals = out.get(key)
            if not isinstance(vals, list):
                continue
            for v in vals:
                if not (isinstance(v, dict) and str(v.get("filename", "")).lower().endswith(VIDEO_EXTS)):
                    continue
                md = v.get("metadata") or {}
                try:
                    area = int(md.get("width") or 0) * int(md.get("height") or 0)
                except (TypeError, ValueError):
                    area = 0
                # 多输出（如双采：一采草稿 + 二采成片）时优先返回分辨率最高的成片
                if best is None or area > best_area:
                    best, best_area = v, area
    return best


def _comfy_find_image(entry):
    outputs = (entry or {}).get("outputs") or {}
    for _nid, out in outputs.items():
        if not isinstance(out, dict):
            continue
        for key in ("images", "gifs"):
            vals = out.get(key)
            if not isinstance(vals, list):
                continue
            for v in vals:
                if isinstance(v, dict) and str(v.get("filename", "")).lower().endswith(IMAGE_EXTS):
                    return v
    return None


def comfy_query_task(prompt_id):
    url = comfy_base_url() + "/history/" + prompt_id
    try:
        r = httpx.get(url, timeout=60)
    except httpx.ConnectError as e:
        # 只有连接被拒绝才说明 ComfyUI 真的退出了
        return "failed", None, "无法连接 ComfyUI: %s" % e
    except Exception:
        # 读取超时/瞬时卡顿不代表任务失败，ComfyUI 可能仍在生成，继续等
        log_debug("history 查询超时，%s 继续 running" % prompt_id)
        return "running", None, None
    if r.status_code >= 400:
        return "running", None, "查询 ComfyUI 失败 HTTP %s" % r.status_code
    try:
        d = r.json()
    except Exception:
        return "running", None, None
    entry = (d or {}).get(prompt_id)
    if not entry:
        return "running", None, None
    status = entry.get("status") or {}
    if status.get("status_str") == "error":
        return "failed", None, str(status.get("messages") or "ComfyUI 执行出错")[:400]
    video = _comfy_find_video(entry)
    if video:
        return "success", video, None
    return "running", None, None


def comfy_query_image(prompt_id):
    """与 comfy_query_task 相同，但只认图片产物（文生图/图片编辑）"""
    url = comfy_base_url() + "/history/" + prompt_id
    try:
        r = httpx.get(url, timeout=60)
    except httpx.ConnectError as e:
        return "failed", None, "无法连接 ComfyUI: %s" % e
    except Exception:
        log_debug("history 查询超时，%s 继续 running" % prompt_id)
        return "running", None, None
    if r.status_code >= 400:
        return "running", None, "查询 ComfyUI 失败 HTTP %s" % r.status_code
    try:
        d = r.json()
    except Exception:
        return "running", None, None
    entry = (d or {}).get(prompt_id)
    if not entry:
        return "running", None, None
    status = entry.get("status") or {}
    if status.get("status_str") == "error":
        return "failed", None, str(status.get("messages") or "ComfyUI 执行出错")[:400]
    image = _comfy_find_image(entry)
    if image:
        return "success", image, None
    return "running", None, None


def comfy_frames(duration):
    """秒 -> 帧数: 24fps，并对齐到 MiniMax H3 要求的 17n+5（约 5-15 秒）"""
    try:
        sec = float(duration)
    except (TypeError, ValueError):
        sec = 5.0
    sec = max(5.0, min(sec, 15.0))
    frames = max(5, int(round(sec * 24)))
    return frames + (5 - frames % 17) % 17


def comfy_resolution(ratio, megapixels, resolution, max_megapixels=4.0, default_megapixels=COMFY_DEFAULT_MEGAPIXELS):
    ar = COMFY_RATIO_MAP.get(str(ratio or "16:9").strip(), "16:9 (Widescreen)")
    # 画质档位优先: 480p/720p/1080p 直接换算像素数，档位外的值再退回 megapixels
    res = str(resolution or "").lower().strip()
    mp = COMFY_RESOLUTION_MP_MAP.get(res)
    if mp is None and megapixels is not None:
        try:
            mp = float(megapixels)
        except (TypeError, ValueError):
            mp = None
    if mp is None:
        mp = default_megapixels
    return ar, max(0.1, min(mp, float(max_megapixels)))



COMFY_UPSCALE_SCHEMES = {
    "seedvr2_3b": ("seedvr2_3b_int8_convrot.safetensors", "seedvr2_ema_vae_fp16.safetensors"),
    "seedvr2_7b": ("seedvr2_7b_fp8_e4m3fn.safetensors", "seedvr2_ema_vae_fp16.safetensors"),
    "relayvsr2": ("relayvsr_x2_lightx2v_int8_convrot.safetensors", "relayvsr_flash_vae_x2_fp32.safetensors"),
    "relayvsr4": ("relayvsr_x4_int8_convrot.safetensors", "relayvsr_flash_vae_x4_fp32.safetensors"),
}

COMFY_VSR_QUALITY = (
    "BICUBIC", "LOW", "MEDIUM", "HIGH", "ULTRA",
    "DENOISE_LOW", "DENOISE_MEDIUM", "DENOISE_HIGH", "DENOISE_ULTRA",
    "DEBLUR_LOW", "DEBLUR_MEDIUM", "DEBLUR_HIGH", "DEBLUR_ULTRA",
    "HIGHBITRATE_LOW", "HIGHBITRATE_MEDIUM", "HIGHBITRATE_HIGH", "HIGHBITRATE_ULTRA",
    "STREAMING_MEDIUM", "STREAMING_ULTRA",
)
COMFY_UPSCALE_ENCODINGS = ("8-bit RGB", "10-bit RGB (RGB10A2)")

COMFY_UPSCALE_DEFAULTS = {
    "rtx": {
        "interp": False, "sr": True,
        "generation_type": "frame rate multiplier", "multiplier": 2, "timestep": 0.5,
        "interp_mode": "MEDIUM", "automatic_shot_change_detection": True,
        "shot_change": False, "interp_encoding": "8-bit RGB",
        "resize_type": "scale by multiplier", "scale": 2.0, "width": 1920, "height": 1080,
        "quality": "ULTRA", "strength": 1.0, "sr_encoding": "8-bit RGB",
    },
    "seedvr2": {
        "model": "3b", "scale": 2.0, "color_correction": "lab",
        "temporal_overlap": 5, "chunking_mode": "auto", "frames_per_chunk": 49,
    },
    "relayvsr": {"variant": "2x", "detail": 1.0},
}


def comfy_normalize_upscale_mode(mode):
    """把旧版选项值归一到 off / rtx / seedvr2 / relayvsr"""
    m = str(mode or "off").strip().lower()
    if m in ("", "off", "none", "false"):
        return "off"
    if m.startswith("seedvr2"):
        return "seedvr2"
    if m.startswith("relayvsr"):
        return "relayvsr"
    if m == "rtx":
        return "rtx"
    return "off"


def _upscale_num(value, lo, hi, default, cast=float, step=None):
    try:
        n = cast(value)
    except (TypeError, ValueError):
        n = default
    n = max(lo, min(hi, n))
    if step:
        n = round(n / step) * step
    return n


def comfy_sanitize_upscale_params(mode, raw):
    """校验并补齐超分参数，保证写进 ComfyUI 的值都在节点允许范围内"""
    base = dict(COMFY_UPSCALE_DEFAULTS.get(mode) or {})
    raw = raw or {}
    if mode == "rtx":
        for k in ("interp", "sr", "automatic_shot_change_detection", "shot_change"):
            if k in raw:
                base[k] = bool(raw.get(k))
        if raw.get("generation_type") in ("frame rate multiplier", "specific timestep"):
            base["generation_type"] = raw["generation_type"]
        if raw.get("interp_mode") in ("LOW", "MEDIUM", "HIGH"):
            base["interp_mode"] = raw["interp_mode"]
        if raw.get("interp_encoding") in COMFY_UPSCALE_ENCODINGS:
            base["interp_encoding"] = raw["interp_encoding"]
        if raw.get("resize_type") in ("scale by multiplier", "target dimensions"):
            base["resize_type"] = raw["resize_type"]
        if raw.get("quality") in COMFY_VSR_QUALITY:
            base["quality"] = raw["quality"]
        if raw.get("sr_encoding") in COMFY_UPSCALE_ENCODINGS:
            base["sr_encoding"] = raw["sr_encoding"]
        base["multiplier"] = int(_upscale_num(raw.get("multiplier", base["multiplier"]), 2, 16, base["multiplier"], int))
        base["timestep"] = round(_upscale_num(raw.get("timestep", base["timestep"]), 0.01, 0.99, base["timestep"]), 2)
        base["scale"] = round(_upscale_num(raw.get("scale", base["scale"]), 1.0, 4.0, base["scale"]), 2)
        base["width"] = int(_upscale_num(raw.get("width", base["width"]), 64, 8192, base["width"], int, 8))
        base["height"] = int(_upscale_num(raw.get("height", base["height"]), 64, 8192, base["height"], int, 8))
        base["strength"] = round(_upscale_num(raw.get("strength", base["strength"]), 0.0, 1.0, base["strength"]), 2)
    elif mode == "seedvr2":
        if str(raw.get("model", "")).lower() in ("3b", "7b"):
            base["model"] = str(raw["model"]).lower()
        if raw.get("color_correction") in ("lab", "wavelet", "adain", "none"):
            base["color_correction"] = raw["color_correction"]
        if raw.get("chunking_mode") in ("auto", "manual"):
            base["chunking_mode"] = raw["chunking_mode"]
        base["scale"] = round(_upscale_num(raw.get("scale", base["scale"]), 1.0, 4.0, base["scale"]), 2)
        base["temporal_overlap"] = int(_upscale_num(raw.get("temporal_overlap", base["temporal_overlap"]), 0, 16384, base["temporal_overlap"], int))
        base["frames_per_chunk"] = int(_upscale_num(raw.get("frames_per_chunk", base["frames_per_chunk"]), 1, 16384, base["frames_per_chunk"], int))
        base["frames_per_chunk"] = (base["frames_per_chunk"] - 1) // 4 * 4 + 1
    elif mode == "relayvsr":
        if str(raw.get("variant", "")).lower() in ("2x", "4x"):
            base["variant"] = str(raw["variant"]).lower()
        base["detail"] = round(_upscale_num(raw.get("detail", base["detail"]), 0.0, 1.0, base["detail"]), 2)
    return base


def comfy_upscale_params(mode):
    return dict((get_output_policy().get("upscale_params") or {}).get(mode) or {})


def comfy_all_upscale_params():
    return {m: comfy_upscale_params(m) for m in ("rtx", "seedvr2", "relayvsr")}


# ============================ 输出策略（各端口共用） ============================
# 只共享出片策略；执行层（ComfyUI 地址/路径、RunningHub Key/工作流 ID/实例）各自独立。
OUTPUT_POLICY_KEY = "output_policy"


def _default_output_policy():
    return {
        "video_mode": "standard",
        "user_megapixels": 0.98,
        "ignore_resolution": True,
        "upscale": "off",
        "upscale_params": {m: dict(COMFY_UPSCALE_DEFAULTS[m])
                           for m in ("rtx", "seedvr2", "relayvsr")},
        "default_duration": 5,
        "default_ratio": "16:9",
    }


def _normalize_output_policy(raw, settings):
    """合并 output_policy 与旧键，保证字段类型/范围合法"""
    p = _default_output_policy()
    src = dict(raw) if isinstance(raw, dict) else {}
    # 旧键迁移：仅当策略里没有该字段时
    if "video_mode" not in src:
        legacy_mode = (settings.get("local_h3_variant")
                       or settings.get("cloud_h3_variant") or "")
        if legacy_mode.lower() in ALL_VIDEO_MODES:
            p["video_mode"] = legacy_mode.lower()
    if "upscale" not in src:
        p["upscale"] = comfy_normalize_upscale_mode(settings.get("local_upscale", "off"))
    if "upscale_params" not in src:
        p["upscale_params"] = {m: dict((settings.get("local_upscale_params") or {}).get(m) or {})
                               for m in ("rtx", "seedvr2", "relayvsr")}
    if "user_megapixels" not in src:
        p["user_megapixels"] = settings.get("local_user_megapixels", p["user_megapixels"])
    if "ignore_resolution" not in src:
        p["ignore_resolution"] = settings.get("local_ignore_resolution", p["ignore_resolution"])
    p.update(src)

    mode = str(p.get("video_mode") or "standard").strip().lower()
    p["video_mode"] = mode if mode in ALL_VIDEO_MODES else "standard"
    up_mode = comfy_normalize_upscale_mode(p.get("upscale"))
    p["upscale"] = up_mode
    try:
        p["user_megapixels"] = round(max(0.1, min(float(p.get("user_megapixels")), 4.0)), 4)
    except (TypeError, ValueError):
        p["user_megapixels"] = 0.98
    p["ignore_resolution"] = bool(p.get("ignore_resolution", True))
    saved = p.get("upscale_params") if isinstance(p.get("upscale_params"), dict) else {}
    p["upscale_params"] = {
        m: comfy_sanitize_upscale_params(m, saved.get(m) or {})
        for m in ("rtx", "seedvr2", "relayvsr")
    }
    try:
        p["default_duration"] = max(1.0, min(float(p.get("default_duration", 5)), 30.0))
    except (TypeError, ValueError):
        p["default_duration"] = 5.0
    ratio = str(p.get("default_ratio") or "16:9").strip()
    p["default_ratio"] = ratio if ratio in RATIO_MAP else "16:9"
    return p


def get_output_policy():
    """读取两端共用的输出策略（未写入时按旧键迁移）"""
    settings = get_settings()
    return _normalize_output_policy(settings.get(OUTPUT_POLICY_KEY), settings)


def request_defaults():
    p = get_output_policy()
    return p["default_duration"], p["default_ratio"]


def set_output_policy(**updates):
    """更新输出策略字段（写 output_policy，并同步旧键）"""
    def _m(s):
        p = dict(s.get(OUTPUT_POLICY_KEY) or {})
        p.update(updates)
        s[OUTPUT_POLICY_KEY] = p
        norm = _normalize_output_policy(p, s)
        s["local_h3_variant"] = norm["video_mode"]
        s["cloud_h3_variant"] = norm["video_mode"]
        s["local_upscale"] = norm["upscale"]
        s["local_upscale_params"] = norm["upscale_params"]
        s["local_user_megapixels"] = norm["user_megapixels"]
        s["local_ignore_resolution"] = norm["ignore_resolution"]

    err = _mutate_settings(_m)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "policy": get_output_policy()}


def comfy_upscale_plan(resolution, wf):
    """超分计划：只对 480P/720P（1080P 视作 720P）生效；None 表示本任务不超分"""
    policy = get_output_policy()
    raw_mode = str(policy.get("upscale") or "off").strip().lower()
    mode = comfy_normalize_upscale_mode(raw_mode)
    if mode == "off":
        return None
    params = comfy_upscale_params(mode)
    # 旧版选项迁移：seedvr2_7b / relayvsr4
    if raw_mode == "seedvr2_7b":
        params["model"] = "7b"
    if raw_mode == "relayvsr4":
        params["variant"] = "4x"
    if mode == "rtx" and not params.get("interp") and not params.get("sr"):
        return None
    mapping = (wf or {}).get("mapping", {})
    tiers = (wf or {}).get("resolution_tiers") or {}
    tier = comfy_tier(resolution)
    profile = tiers.get(tier) or tiers.get("default") or {}
    if not tier:
        try:
            short = int(profile.get("fixed_short_side", mapping.get("fixed_short_side")) or 0)
        except (TypeError, ValueError):
            short = 0
        tier = "480p" if short == 480 else ("720p" if short == 720 else "")
    if tier not in ("480p", "720p", "1080p"):
        return None
    fps_factor = 1.0
    if mode == "rtx":
        factor = float(params.get("scale") or 2.0) if params.get("sr") else 1.0
        if params.get("sr") and params.get("resize_type") == "target dimensions":
            factor = min(4.0, max(1.0, float(params.get("width") or 1920) / 1280.0))
        if params.get("interp"):
            fps_factor = (2.0 if params.get("generation_type") == "specific timestep"
                          else float(params.get("multiplier") or 2))
    elif mode == "seedvr2":
        factor = float(params.get("scale") or 2.0)
    else:
        factor = 4.0 if params.get("variant") == "4x" else 2.0
    return {"mode": mode, "factor": factor, "tier": tier,
            "params": params, "fps_factor": fps_factor}


def _wan3_resolution(resolution, megapixels):
    """把 updream 的 resolution/megapixels 映射到 wan-3.0 的 480P/720P/1080P"""
    r = str(resolution or "").strip().lower()
    if r in ("480p", "480", "sd"):
        return "480P"
    if r in ("720p", "720", "hd"):
        return "720P"
    if r in ("1080p", "1080", "fhd", "2k", "4k", "uhd"):
        return "1080P"
    try:
        mp = float(megapixels)
    except (TypeError, ValueError):
        mp = None
    if mp is not None:
        if mp <= 0.55:
            return "480P"
        if mp <= 0.95:
            return "720P"
        return "1080P"
    return "720P"


def _wan3_ratio(ratio):
    r = str(ratio or "").strip()
    return r if r in updream_wan3.ALLOWED_RATIOS else "adaptive"


def _wan3_upscale_plan(wf, resolution, duration, force_rtx=False):
    """wan3 超分方案：勾选忽略分辨率时强制 RTX，不受全局 off 影响"""
    if not force_rtx:
        return cloud_upscale_plan(wf, resolution, duration)
    params = comfy_upscale_params("rtx")
    if not params or (not params.get("sr") and not params.get("interp")):
        return None
    tier = comfy_tier(resolution) or "480p"
    factor = float(params.get("scale") or 2.0) if params.get("sr") else 1.0
    if params.get("sr") and params.get("resize_type") == "target dimensions":
        factor = min(4.0, max(1.0, float(params.get("width") or 1920) / 1280.0))
    fps_factor = 1.0
    if params.get("interp"):
        fps_factor = (2.0 if params.get("generation_type") == "specific timestep"
                      else float(params.get("multiplier") or 2))
    return {"mode": "rtx", "factor": factor, "tier": tier,
            "params": params, "fps_factor": fps_factor}


def comfy_upscale_models_dir():
    root = resolve_comfyui_dir(get_settings().get("comfyui_dir") or "ComfyUI_windows_portable")
    return os.path.join(root, "ComfyUI", "models")


def comfy_upscale_stage_video(item):
    """把阶段1成片复制到 ComfyUI input 供 LoadVideo 引用；返回 (input 文件名, 错误)"""
    filename = (item or {}).get("filename") or ""
    if not filename:
        return None, "阶段1未返回视频文件名"
    root = resolve_comfyui_dir(get_settings().get("comfyui_dir") or "ComfyUI_windows_portable")
    sub = str(item.get("subfolder") or "").replace("\\", "/")
    ext = os.path.splitext(filename)[1] or ".mp4"
    name = "updream_up_%s%s" % (uuid.uuid4().hex[:10], ext)
    src = os.path.join(root, "ComfyUI", "output", sub.replace("/", os.sep), filename)
    dst = os.path.join(root, "ComfyUI", "input", name)
    try:
        if os.path.isfile(src) and os.path.isdir(os.path.dirname(dst)):
            shutil.copyfile(src, dst)
            return name, None
    except Exception as e:
        log_debug("[Upscale] 直接复制失败，改走 /view: %s" % e)
    # 回退：经代理从 ComfyUI 取视频再上传到 input
    params = {"filename": filename, "type": item.get("type") or "output"}
    if sub:
        params["subfolder"] = sub
    try:
        r = httpx.get(comfy_base_url() + "/view?" + urlencode(params), timeout=300)
    except Exception as e:
        return None, "读取阶段1成片失败: %s" % e
    if r.status_code >= 400:
        return None, "读取阶段1成片失败 HTTP %s" % r.status_code
    return comfy_upload_bytes(r.content, name)


def _port_post_backend(kind):
    """端口级超分/插帧执行后端：local / cloud；未设置返回空串（跟随任务后端）"""
    try:
        policy = runtime_plan.port_policy(ACTIVE_PORT) or {}
    except Exception:
        return ""
    backend = str((policy.get(kind) or {}).get("backend") or "").strip().lower()
    return backend if backend in ("local", "cloud") else ""


def _comfy_output_path(item):
    """把 ComfyUI 输出条目解析成本机文件路径（不存在返回 None）"""
    filename = (item or {}).get("filename") or ""
    if not filename:
        return None
    root = resolve_comfyui_dir(get_settings().get("comfyui_dir") or "ComfyUI_windows_portable")
    sub = str(item.get("subfolder") or "").replace("\\", "/")
    path = os.path.join(root, "ComfyUI", "output", sub.replace("/", os.sep), filename)
    return path if os.path.isfile(path) else None


def comfy_output_bytes(item):
    """读取 ComfyUI 成片字节：本地文件优先，失败回退 /view"""
    path = _comfy_output_path(item)
    if path:
        try:
            with open(path, "rb") as fh:
                return fh.read(), None
        except OSError as e:
            log_debug("[Upscale] 读取本地成片失败: %s" % e)
    params = {"filename": (item or {}).get("filename") or "",
              "type": (item or {}).get("type") or "output"}
    if (item or {}).get("subfolder"):
        params["subfolder"] = item["subfolder"]
    try:
        r = httpx.get(comfy_base_url() + "/view?" + urlencode(params), timeout=300)
    except Exception as e:
        return None, "读取成片失败: %s" % e
    if r.status_code >= 400:
        return None, "读取成片失败 HTTP %s" % r.status_code
    return r.content, None


def rh_submit_upscale_bytes(raw, plan, rh_base, api_key, filename="updream_up.mp4"):
    """本地成片上传 RunningHub 并提交超分工作流；返回 (RH taskId, 错误)"""
    cfg = cloud_upscale_config()
    key = cloud_upscale_variant_key(plan)
    if not key:
        return None, "未识别超分方案"
    workflow_id = cfg["workflow_ids"].get(key)
    if _is_placeholder(workflow_id):
        return None, "云端超分工作流未配置（%s）" % CLOUD_UPSCALE_VARIANT_LABELS.get(key, key)
    fname, err = rh_upload_bytes(rh_base, api_key, raw, filename=filename, mime="video/mp4")
    if err:
        return None, "成片上传失败: %s" % err
    node_info = cloud_upscale_node_info(key, plan, fname)
    if cfg["endpoint_type"] == "ai-app":
        node_info = rh_filter_node_info_for_app(rh_base, api_key, workflow_id, node_info)
    return rh_submit_workflow(rh_base, api_key, workflow_id, node_info,
                              cfg["instance_type"], cfg["endpoint_type"])


def comfy_upscale_local_file(local_path, plan, timeout=3600, label="本地超分"):
    """本地成片 -> ComfyUI 超分/插帧（上传 -> 提交 -> 同步等待）-> 返回新文件路径"""
    try:
        with open(local_path, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        return None, "读取成片失败: %s" % e
    ext = os.path.splitext(local_path)[1] or ".mp4"
    name = "updream_up_%s%s" % (uuid.uuid4().hex[:10], ext)
    staged, err = comfy_upload_bytes(raw, name)
    if err:
        return None, "上传 ComfyUI 失败: %s" % err
    up_wf = comfy_build_upscale_workflow(staged, plan)
    prompt_id, err = comfy_submit_workflow(up_wf)
    if err:
        return None, "超分提交失败: %s" % err
    deadline = time.time() + float(timeout or 3600)
    while True:
        status, item, qerr = comfy_query_task(prompt_id)
        if status == "success":
            break
        if status == "failed":
            return None, "超分失败: %s" % (qerr or "unknown")
        if time.time() >= deadline:
            return None, "超分超时"
        time.sleep(2)
    raw2, rerr = comfy_output_bytes(item)
    if rerr:
        return None, rerr
    out_ext = os.path.splitext((item or {}).get("filename") or "")[1] or ext
    out_path = os.path.splitext(local_path)[0] + ".up" + out_ext
    try:
        with open(out_path, "wb") as fh:
            fh.write(raw2)
    except OSError as e:
        return None, "写入超分成片失败: %s" % e
    log_info("[Upscale] %s | 完成 -> %s" % (label, os.path.basename(out_path)))
    return out_path, None


def comfy_upscale_chunk_frames(plan):
    """按方案/档位给超分切片，控制单次进显存的帧数"""
    mode = plan.get("mode")
    params = plan.get("params") or {}
    tier = plan.get("tier")
    if mode == "rtx":
        if not params.get("sr", True):
            return 0
        factor = float(plan.get("factor") or 2.0)
        if factor >= 3.5:
            return 12 if tier in ("720p", "1080p") else 24
        if tier == "1080p":
            return 48
        return 96 if factor < 3.0 else 48
    if mode == "relayvsr":
        if params.get("variant") == "4x":
            return 13 if tier in ("720p", "1080p") else 49
        return 49 if tier in ("720p", "1080p") else 97
    return 0


def comfy_upscale_batch_output(wf, outputs, base_id=80):
    """把多个切片结果拼成一个 IMAGE 批次"""
    if len(outputs) == 1:
        return outputs[0]
    inputs = {"inputcount": len(outputs)}
    for i, ref in enumerate(outputs, 1):
        inputs["image_%d" % i] = ref
    wf[str(base_id)] = {"class_type": "ImageBatchMulti", "inputs": inputs}
    return [str(base_id), 0]


def comfy_create_video_fps(wf_json):
    """从已构建的生成工作流里取 CreateVideo 的 fps，供补帧后同步倍率"""
    for node in (wf_json or {}).values():
        if isinstance(node, dict) and node.get("class_type") == "CreateVideo":
            try:
                return float((node.get("inputs") or {}).get("fps") or 24.0)
            except (TypeError, ValueError):
                return 24.0
    return 24.0


def comfy_upscale_label(plan):
    mode = plan.get("mode")
    params = plan.get("params") or {}
    factor = float(plan.get("factor") or 2.0)
    if mode == "rtx":
        parts = []
        if params.get("sr"):
            if params.get("resize_type") == "target dimensions":
                parts.append("SR%dx%d" % (int(params.get("width") or 1920),
                                          int(params.get("height") or 1080)))
            else:
                parts.append("SR%gx" % float(params.get("scale") or factor))
        if params.get("interp"):
            if params.get("generation_type") == "specific timestep":
                parts.append("FGt%s" % params.get("timestep"))
            else:
                parts.append("FG%gx" % float(params.get("multiplier") or 2))
        return "RTX_" + ("_".join(parts) if parts else "on")
    if mode == "seedvr2":
        return "SeedVR2_%s_%gx" % (str(params.get("model") or "3b").upper(), factor)
    return "RelayVSR_%s" % str(params.get("variant") or "2x")


def _upscale_ui_label(mode):
    """控制台显示与 WebUI 下拉一致的中文名称"""
    labels = load_ui_labels().get("local_upscale") or {}
    return labels.get(mode) or mode


# ============================ 云端超分（RunningHub 两阶段） ============================
# 阶段1 生成成功 -> 下载成片并上传到 RunningHub -> 提交超分工作流 -> 轮询 -> 返回最终成片
PLACEHOLDER_PREFIX = "REPLACE_WITH_"
CLOUD_UPSCALE_DEFAULT_CFG = {
    "workflow_ids": {"rtx_sr": "", "rtx_interp": "", "rtx_sr_interp": "",
                     "seedvr2": "", "relayvsr": ""},
    "instance_type": "default",
    "endpoint_type": "workflow",
}
CLOUD_UPSCALE_VARIANT_LABELS = {
    "rtx_sr": "RTX 超分（不补帧）",
    "rtx_interp": "RTX 补帧（不超分）",
    "rtx_sr_interp": "RTX 超分 + 补帧",
    "seedvr2": "SeedVR2",
    "relayvsr": "RelayVSR",
}


def cloud_upscale_config():
    """云端超分部署配置（工作流 ID 由用户部署后填入 settings.cloud_upscale）"""
    raw = get_settings().get("cloud_upscale") or {}
    cfg = {"workflow_ids": dict(CLOUD_UPSCALE_DEFAULT_CFG["workflow_ids"]),
           "instance_type": CLOUD_UPSCALE_DEFAULT_CFG["instance_type"],
           "endpoint_type": CLOUD_UPSCALE_DEFAULT_CFG["endpoint_type"]}
    if isinstance(raw, dict):
        ids = raw.get("workflow_ids")
        if isinstance(ids, dict):
            for k in cfg["workflow_ids"]:
                cfg["workflow_ids"][k] = str(ids.get(k) or "")
        cfg["instance_type"] = raw.get("instance_type") or cfg["instance_type"]
        cfg["endpoint_type"] = raw.get("endpoint_type") or cfg["endpoint_type"]
    return cfg


def _is_placeholder(value):
    return not value or str(value).startswith(PLACEHOLDER_PREFIX)


def cloud_deploy_status():
    """页面提示：哪些云端工作流 ID 还是占位/未填"""
    missing = []
    for w in _global_config["workflows"]:
        if w.get("backend") == "runninghub" and w.get("variant_group") == "cloud_h3":
            if _is_placeholder(w.get("workflow_id")):
                missing.append(w.get("name") or w.get("id"))
    up = cloud_upscale_config()["workflow_ids"]
    up_missing = [CLOUD_UPSCALE_VARIANT_LABELS.get(k, k)
                  for k, v in up.items() if _is_placeholder(v)]
    return {"missing_workflows": missing,
            "missing_upscale": up_missing,
            "upscale_ready": not up_missing}


def cloud_upscale_variant_key(plan):
    """超分方案 -> 需要部署的云端工作流键（RTX 按补帧/超分开关拆成 3 份图）"""
    mode = (plan or {}).get("mode")
    params = (plan or {}).get("params") or {}
    if mode == "rtx":
        sr = bool(params.get("sr"))
        interp = bool(params.get("interp"))
        if sr and interp:
            return "rtx_sr_interp"
        if sr:
            return "rtx_sr"
        if interp:
            return "rtx_interp"
        return None
    if mode in ("seedvr2", "relayvsr"):
        return mode
    return None


def cloud_upscale_node_info(key, plan, file_name):
    """按导出的超分图节点号生成 nodeInfoList（与 cloud_export 中的 JSON 对齐）"""
    params = (plan or {}).get("params") or {}
    nodes = [{"nodeId": "1", "fieldName": "file", "fieldValue": file_name}]
    if key in ("rtx_sr", "rtx_sr_interp"):
        # RH 的 RTXVideoSuperResolution 只有 quality / resize_type / resize_type.*，
        # 没有 strength / image_encoding（本地旧节点才有），下发会被判为未知字段
        sr = {
            "quality": params.get("quality") or "ULTRA",
        }
        if params.get("resize_type") == "target dimensions":
            sr["resize_type"] = "target dimensions"
            sr["resize_type.width"] = int(params.get("width") or 1920)
            sr["resize_type.height"] = int(params.get("height") or 1080)
        else:
            sr["resize_type"] = "scale by multiplier"
            sr["resize_type.scale"] = float(params.get("scale") or plan.get("factor") or 2.0)
        for k, v in sr.items():
            nodes.append({"nodeId": "3", "fieldName": k, "fieldValue": v})
    if key in ("rtx_interp", "rtx_sr_interp"):
        fg = {
            "mode": params.get("interp_mode") or "MEDIUM",
            "automatic_shot_change_detection": bool(
                params.get("automatic_shot_change_detection", True)),
            "shot_change": bool(params.get("shot_change", False)),
            "image_encoding": params.get("interp_encoding") or "8-bit RGB",
        }
        if params.get("generation_type") == "specific timestep":
            fg["generation_type"] = "specific timestep"
            fg["generation_type.timestep"] = float(params.get("timestep") or 0.5)
        else:
            fg["generation_type"] = "frame rate multiplier"
            fg["generation_type.multiplier"] = int(params.get("multiplier") or 2)
        for k, v in fg.items():
            nodes.append({"nodeId": "70", "fieldName": k, "fieldValue": v})
    elif key == "seedvr2":
        scheme = COMFY_UPSCALE_SCHEMES["seedvr2_7b" if params.get("model") == "7b"
                                     else "seedvr2_3b"]
        nodes += [
            {"nodeId": "6", "fieldName": "unet_name", "fieldValue": scheme[0]},
            {"nodeId": "5", "fieldName": "vae_name", "fieldValue": scheme[1]},
            {"nodeId": "3", "fieldName": "scale_by",
             "fieldValue": float(params.get("scale") or plan.get("factor") or 2.0)},
            {"nodeId": "12", "fieldName": "temporal_overlap",
             "fieldValue": int(params.get("temporal_overlap", 5))},
            {"nodeId": "12", "fieldName": "chunking_mode",
             "fieldValue": params.get("chunking_mode") or "auto"},
            {"nodeId": "11", "fieldName": "color_correction_method",
             "fieldValue": params.get("color_correction") or "lab"},
        ]
        if params.get("chunking_mode") == "manual":
            nodes.append({"nodeId": "12", "fieldName": "chunking_mode.frames_per_chunk",
                          "fieldValue": int(params.get("frames_per_chunk") or 49)})
    elif key == "relayvsr":
        scheme = COMFY_UPSCALE_SCHEMES["relayvsr4" if params.get("variant") == "4x"
                                     else "relayvsr2"]
        nodes += [
            {"nodeId": "3", "fieldName": "unet_name", "fieldValue": scheme[0]},
            {"nodeId": "4", "fieldName": "vae_name", "fieldValue": scheme[1]},
            {"nodeId": "7", "fieldName": "detail",
             "fieldValue": float(params.get("detail", 1.0))},
        ]
    try:
        fps = float(plan.get("fps") or 24.0) * float(plan.get("fps_factor") or 1.0)
    except (TypeError, ValueError):
        fps = 24.0
    nodes.append({"nodeId": "90", "fieldName": "fps", "fieldValue": round(fps, 4)})
    return nodes


def cloud_upscale_plan(wf, resolution, duration):
    """云端超分计划；skip_upscale 的条目（图内已含超分）返回 None"""
    if (wf or {}).get("skip_upscale"):
        return None
    plan = comfy_upscale_plan(resolution, wf)
    if not plan:
        return None
    try:
        sec = float(duration)
    except (TypeError, ValueError):
        sec = 5.0
    plan["frames"] = max(1, int(round(sec * 24)))
    plan["fps"] = 24.0
    return plan


def comfy_build_upscale_workflow(video_name, plan):
    """独立超分工作流：LoadVideo -> 方案图 -> CreateVideo(原音轨) -> SaveVideo"""
    mode = plan.get("mode")
    factor = float(plan.get("factor") or 2.0)
    frames = int(plan.get("frames") or 0)
    params = plan.get("params") or {}
    chunk = comfy_upscale_chunk_frames(plan)
    wf = {
        "1": {"class_type": "LoadVideo", "inputs": {"file": video_name}},
        "2": {"class_type": "GetVideoComponents", "inputs": {"video": ["1", 0]}},
    }
    models = comfy_upscale_models_dir()
    seed = random.randint(1, 2 ** 50)
    out = ["2", 0]
    if mode == "rtx":
        # 先超分再补帧：补帧在高分辨率上做一次，避免先补帧让超分帧数翻倍
        if params.get("sr"):
            sr_inputs = {
                "quality": params.get("quality") or "ULTRA",
                "strength": float(params.get("strength", 1.0)),
                "image_encoding": params.get("sr_encoding") or "8-bit RGB",
            }
            if params.get("resize_type") == "target dimensions":
                sr_inputs["resize_type"] = "target dimensions"
                sr_inputs["resize_type.width"] = int(params.get("width") or 1920)
                sr_inputs["resize_type.height"] = int(params.get("height") or 1080)
            else:
                sr_inputs["resize_type"] = "scale by multiplier"
                sr_inputs["resize_type.scale"] = float(params.get("scale") or factor)
            if chunk and frames > chunk:
                outputs = []
                nid = 100
                for start in range(0, frames, chunk):
                    # 最后一片取 4096，吞掉实际帧数与估算值的少量偏差，避免丢尾帧
                    length = 4096 if start + chunk >= frames else chunk
                    wf[str(nid)] = {"class_type": "ImageFromBatch", "inputs": {
                        "image": ["2", 0], "batch_index": start, "length": length}}
                    node_inputs = dict(sr_inputs)
                    node_inputs["images"] = [str(nid), 0]
                    wf[str(nid + 1)] = {"class_type": "RTXVideoSuperResolution",
                                        "inputs": node_inputs}
                    outputs.append([str(nid + 1), 0])
                    nid += 10
                out = comfy_upscale_batch_output(wf, outputs)
            else:
                node_inputs = dict(sr_inputs)
                node_inputs["images"] = ["2", 0]
                wf["3"] = {"class_type": "RTXVideoSuperResolution", "inputs": node_inputs}
                out = ["3", 0]
        if params.get("interp"):
            fg_inputs = {
                "images": out,
                "mode": params.get("interp_mode") or "MEDIUM",
                "automatic_shot_change_detection": bool(
                    params.get("automatic_shot_change_detection", True)),
                "shot_change": bool(params.get("shot_change", False)),
                "image_encoding": params.get("interp_encoding") or "8-bit RGB",
            }
            if params.get("generation_type") == "specific timestep":
                fg_inputs["generation_type"] = "specific timestep"
                fg_inputs["generation_type.timestep"] = float(params.get("timestep") or 0.5)
            else:
                fg_inputs["generation_type"] = "frame rate multiplier"
                fg_inputs["generation_type.multiplier"] = int(params.get("multiplier") or 2)
            wf["70"] = {"class_type": "RTXVideoFrameGeneration", "inputs": fg_inputs}
            out = ["70", 0]
    else:
        if mode == "seedvr2":
            scheme_key = "seedvr2_7b" if params.get("model") == "7b" else "seedvr2_3b"
        else:
            scheme_key = "relayvsr4" if params.get("variant") == "4x" else "relayvsr2"
        scheme = COMFY_UPSCALE_SCHEMES.get(scheme_key)
        if not scheme:
            return None, "未知超分方案: %s" % mode
        unet, vae = scheme
        for sub, name in (("diffusion_models", unet), ("vae", vae)):
            path = os.path.join(models, sub, name)
            if os.path.isdir(models) and not os.path.exists(path):
                return None, "超分模型未安装：models/%s/%s（方案 %s）" % (sub, name, mode)
        if mode == "seedvr2":
            wf["3"] = {"class_type": "ImageScaleBy", "inputs": {
                "image": ["2", 0], "upscale_method": "lanczos", "scale_by": factor}}
            wf["4"] = {"class_type": "SeedVR2Preprocess", "inputs": {"resized_images": ["3", 0]}}
            wf["5"] = {"class_type": "VAELoader", "inputs": {"vae_name": vae}}
            wf["6"] = {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}}
            wf["7"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["5", 0]}}
            # 长视频按时间切片采样，避免整段 latent 一次进 KSampler 导致 16G 显存 OOM
            chunk_inputs = {
                "latent": ["7", 0],
                "temporal_overlap": int(params.get("temporal_overlap", 5)),
                "chunking_mode": params.get("chunking_mode") or "auto",
            }
            if params.get("chunking_mode") == "manual":
                chunk_inputs["chunking_mode.frames_per_chunk"] = int(
                    params.get("frames_per_chunk") or 49)
            wf["12"] = {"class_type": "SeedVR2TemporalChunk", "inputs": chunk_inputs}
            wf["8"] = {"class_type": "SeedVR2Conditioning", "inputs": {
                "model": ["6", 0], "vae_conditioning": ["12", 0]}}
            wf["9"] = {"class_type": "KSampler", "inputs": {
                "model": ["6", 0], "positive": ["8", 0], "negative": ["8", 1],
                "latent_image": ["12", 0], "seed": seed, "steps": 1, "cfg": 1.0,
                "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}}
            wf["13"] = {"class_type": "SeedVR2TemporalMerge", "inputs": {
                "latents": ["9", 0], "temporal_overlap": ["12", 1]}}
            wf["10"] = {"class_type": "VAEDecode", "inputs": {"samples": ["13", 0], "vae": ["5", 0]}}
            wf["11"] = {"class_type": "SeedVR2PostProcessing", "inputs": {
                "images": ["10", 0], "original_resized_images": ["3", 0],
                "color_correction_method": params.get("color_correction") or "lab"}}
            out = ["11", 0]
        else:
            detail = float(params.get("detail", 1.0))
            wf["3"] = {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}}
            wf["4"] = {"class_type": "VAELoader", "inputs": {"vae_name": vae}}
            if chunk and frames > chunk:
                outputs = []
                nid = 100
                for start in range(0, frames, chunk):
                    length = 4096 if start + chunk >= frames else chunk
                    wf[str(nid)] = {"class_type": "ImageFromBatch", "inputs": {
                        "image": ["2", 0], "batch_index": start, "length": length}}
                    wf[str(nid + 1)] = {"class_type": "RelayVSRConditioning", "inputs": {
                        "model": ["3", 0], "images": [str(nid), 0]}}
                    wf[str(nid + 2)] = {"class_type": "KSampler", "inputs": {
                        "model": ["3", 0], "positive": [str(nid + 1), 0],
                        "negative": [str(nid + 1), 0], "latent_image": [str(nid + 1), 1],
                        "seed": seed, "steps": 1, "cfg": 1.0,
                        "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}}
                    wf[str(nid + 3)] = {"class_type": "VSRDecode", "inputs": {
                        "vae": ["4", 0], "samples": [str(nid + 2), 0],
                        "images": [str(nid), 0], "detail": detail}}
                    outputs.append([str(nid + 3), 0])
                    nid += 10
                out = comfy_upscale_batch_output(wf, outputs)
            else:
                wf["5"] = {"class_type": "RelayVSRConditioning", "inputs": {
                    "model": ["3", 0], "images": ["2", 0]}}
                wf["6"] = {"class_type": "KSampler", "inputs": {
                    "model": ["3", 0], "positive": ["5", 0], "negative": ["5", 0],
                    "latent_image": ["5", 1], "seed": seed, "steps": 1, "cfg": 1.0,
                    "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}}
                wf["7"] = {"class_type": "VSRDecode", "inputs": {
                    "vae": ["4", 0], "samples": ["6", 0], "images": ["2", 0], "detail": detail}}
                out = ["7", 0]
    fps = float(plan.get("fps") or 24.0) * float(plan.get("fps_factor") or 1.0)
    wf["90"] = {"class_type": "CreateVideo", "inputs": {
        "images": out, "fps": round(fps, 4), "audio": ["2", 1],
        "bit_depth": "auto", "color_space": "sRGB", "chroma_subsampling": "auto", "codec": "none"}}
    label = comfy_upscale_label(plan)
    prefix = "video/updream_upscale_%s_%s" % (str(plan.get("tier") or "").upper(), label)
    wf["91"] = {"class_type": "SaveVideo", "inputs": {
        "video": ["90", 0], "filename_prefix": prefix,
        "format": "auto", "format.codec": "auto", "codec": "auto", "fw_video_preview": ""}}
    return wf, None


def comfy_manual_megapixels(wf):
    """手动 megapixels 工作流在“忽略 updream 分辨率”时的实际值；不适用返回 None"""
    m = (wf or {}).get("mapping") or {}
    if not m.get("manual_megapixels"):
        return None
    policy = get_output_policy()
    if not bool(policy.get("ignore_resolution", True)):
        return None
    try:
        mp = float(policy.get("user_megapixels",
                              (wf or {}).get("default_megapixels", 0.98)))
    except (TypeError, ValueError):
        mp = float((wf or {}).get("default_megapixels", 0.98))
    return max(0.1, min(mp, 4.0))


def comfy_build_workflow(template, wf, prompt, image_names, audio_names, ratio, duration,
                         megapixels, resolution, seed=None):
    wf_json = json.loads(json.dumps(template))
    m = wf.get("mapping", {})

    prompt_node = wf_json.get(m.get("prompt_node", ""))
    if prompt_node is not None:
        prompt_node.setdefault("inputs", {})[m.get("prompt_field", "prompt")] = prompt

    # 画质档位配置：resolution_tiers 按 updream 传入的分辨率参数切换（480P/720P/1080P）
    tier = comfy_tier(resolution)
    tiers = wf.get("resolution_tiers") or {}
    profile = tiers.get(tier) or tiers.get("default") or {}

    # 手动 megapixels 工作流：勾选“忽略 updream 分辨率”时跳过档位，只用 WebUI 的值
    manual_mp = comfy_manual_megapixels(wf)
    manual_ignore = manual_mp is not None
    if manual_ignore:
        tier = ""
        profile = {}

    res_node = wf_json.get(m.get("resolution_node", ""))
    mp = None
    ar = None
    if res_node is not None:
        ar, mp = comfy_resolution(ratio, megapixels, resolution,
                                  wf.get("max_megapixels") or 4.0,
                                  wf.get("default_megapixels") or COMFY_DEFAULT_MEGAPIXELS)
        if manual_ignore:
            mp = manual_mp
        else:
            # 固定分辨率工作流：忽略 updream 的档位参数，按当前分辨率档位取值
            fixed_mp = profile.get("fixed_megapixels", m.get("fixed_megapixels"))
            if fixed_mp is not None:
                try:
                    mp = float(fixed_mp)
                except (TypeError, ValueError):
                    pass
            # 转换插件：分辨率档位 -> 百万像素（仅本地 ComfyUI，且未手工指定像素）
            if _mapping_transform(m, "megapixels") == "res_mp":
                tier_mp = resolution_megapixels(resolution)
                if tier_mp is not None:
                    mp = max(0.1, min(tier_mp, float(wf.get("max_megapixels") or 4.0)))
        res_node.setdefault("inputs", {})[m.get("resolution_field", "aspect_ratio")] = ar
        res_node["inputs"][m.get("megapixels_field", "megapixels")] = mp
        res_node["inputs"]["multiple"] = 32

    # 直接吃 width/height 的尺寸节点（FLUX.3 Klein / SDXL 等）
    dim_node = wf_json.get(str(m.get("dimension_node") or ""))
    if dim_node is not None:
        if mp is None:
            _, mp = comfy_resolution(ratio, megapixels, resolution,
                                     wf.get("max_megapixels") or 4.0,
                                     wf.get("default_megapixels") or COMFY_DEFAULT_MEGAPIXELS)
        dw, dh = comfy_selector_dims(ratio, mp)
        dim_node.setdefault("inputs", {})
        dw_field = m.get("width_field", "width")
        dh_field = m.get("height_field", "height")
        # 只覆盖已固定为正数的宽高；连线（由分辨率节点驱动）或 0（自动尺寸）保持原样
        cur_w = dim_node["inputs"].get(dw_field)
        cur_h = dim_node["inputs"].get(dh_field)
        if isinstance(cur_w, (int, float)) and not isinstance(cur_w, bool) and cur_w > 0:
            dim_node["inputs"][dw_field] = dw
        if isinstance(cur_h, (int, float)) and not isinstance(cur_h, bool) and cur_h > 0:
            dim_node["inputs"][dh_field] = dh

        # 双遍工作流的一采选择器：像素数按比例缩小
        sec = wf_json.get(str(m.get("secondary_resolution_node") or ""))
        if sec is not None:
            sec.setdefault("inputs", {})
            sec["inputs"][m.get("resolution_field", "aspect_ratio")] = ar
            sec["inputs"][m.get("megapixels_field", "megapixels")] = round(
                mp * float(m.get("secondary_megapixels_ratio", 0.385)), 4)
            sec["inputs"]["multiple"] = 32

    # 固定尺寸工作流: 按画质档位覆盖节点参数
    for nid, fields in (profile.get("overrides") or {}).items():
        node = wf_json.get(str(nid))
        if node is None:
            continue
        node.setdefault("inputs", {}).update(fields)

    # 收尾: 需要放大时走 RTX；不再按目标比例缩放/居中裁切，保持模型原生画面
    post = m.get("postprocess") or wf.get("postprocess") or {}
    fixed_short = profile.get("fixed_short_side", m.get("fixed_short_side"))
    if mp is not None and (tier or fixed_short) and post.get("final_resize_node"):
        target = comfy_target_dims(ratio, resolution, fixed_short)
        rn = wf_json.get(str(post["final_resize_node"]))
        if target and rn is not None:
            gen = comfy_selector_dims(ratio, mp)
            rtx_id = str(post.get("rtx_node") or "")
            src_id = str(post.get("post_source_node") or "")
            field = post.get("final_resize_source_field", "image")
            post_dims = gen
            if rtx_id and target[0] > gen[0] * 1.001:
                rtx = wf_json.get(rtx_id)
                scale = round(target[0] / float(gen[0]), 4)
                if rtx is not None:
                    rtx.setdefault("inputs", {})
                    rtx["inputs"]["scale"] = scale
                # RTX 输出按 8 取整
                post_dims = (max(8, round(gen[0] * scale / 8) * 8),
                             max(8, round(gen[1] * scale / 8) * 8))
                rn.setdefault("inputs", {})[field] = [rtx_id, 0]
            elif src_id:
                rn.setdefault("inputs", {})[field] = [src_id, 0]
            # 屏蔽收尾裁切/拉伸：收尾缩放保持当前输出尺寸，crop 关闭
            rn.setdefault("inputs", {})
            rn["inputs"]["width"] = post_dims[0]
            rn["inputs"]["height"] = post_dims[1]
            rn["inputs"]["crop"] = "disabled"

    dur_node = wf_json.get(m.get("duration_node", ""))
    if dur_node is not None:
        if _mapping_transform(m, "duration") == "sec_frames":
            # 转换插件：秒 -> 帧（按工作流 fps，默认 24，不做 17n+5 对齐）
            try:
                sec = float(duration)
            except (TypeError, ValueError):
                sec = 5.0
            try:
                fps = float(m.get("fps") or 24.0)
            except (TypeError, ValueError):
                fps = 24.0
            dur_val = max(1, int(round(sec * fps)))
        elif str(m.get("duration_unit") or "").lower() == "seconds":
            try:
                dur_val = float(duration)
            except (TypeError, ValueError):
                dur_val = 5.0
        else:
            dur_val = comfy_frames(duration)
        dur_node.setdefault("inputs", {})[m.get("duration_field", "length")] = dur_val

    seed_node = wf_json.get(m.get("seed_node", ""))
    if seed_node is not None:
        seed_value = random.randint(1, 2 ** 50) if seed is None else int(seed)
        seed_node.setdefault("inputs", {})[m.get("seed_field", "noise_seed")] = seed_value

    # 参考图: 未使用的槽位连节点一起删掉，否则 LoadImage 会因 "None" 校验失败
    ref_nodes = m.get("ref_image_nodes") or []
    removed = set()
    for i, nid in enumerate(ref_nodes):
        if i < len(image_names):
            n = wf_json.get(nid)
            if n is not None:
                n.setdefault("inputs", {})["image"] = image_names[i]
        else:
            wf_json.pop(nid, None)
            removed.add(str(nid))

    # 参考音频同理
    audio_nodes = m.get("ref_audio_nodes") or []
    for i, nid in enumerate(audio_nodes):
        if i < len(audio_names):
            n = wf_json.get(nid)
            if n is not None:
                n.setdefault("inputs", {})["audio"] = audio_names[i]
        else:
            wf_json.pop(nid, None)
            removed.add(str(nid))

    # 清掉所有指向已删节点（如 image_2..9 的 autogrow 槽位）的连线
    if removed:
        for node in wf_json.values():
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            for key in list(inputs.keys()):
                v = inputs[key]
                if isinstance(v, list) and len(v) == 2 and str(v[0]) in removed:
                    inputs.pop(key)

    # 扩展槽 extra_params：键值对写入固定节点（与 RunningHub 侧 default_params 同构）
    for nid, value in (m.get("default_params") or {}).items():
        node = wf_json.get(str(nid))
        if node is not None:
            node.setdefault("inputs", {})["value"] = value

    return wf_json


# ============================ 本地图片 (p-h3-image) ============================
# 比例吸附与百万像素换算见 updream_proxy.media_math（入口处已重导出）

def _active_port_config():
    """当前进程端口在 workflows.json 里的完整配置（找不到返回空 dict）。"""
    for port in (_global_config.get("ports") or []):
        if str(port.get("id")) == str(ACTIVE_PORT):
            return port or {}
    return {}


def _active_workflow_settings():
    cfg = _active_port_config()
    value = cfg.get("workflow_settings")
    return value if isinstance(value, dict) else {}


def _set_json_path(raw, path, key, value):
    """把 JSON 字符串里的某个字段改成指定值；失败时保留原样。"""
    try:
        data = json.loads(raw or "[]")
        cur = data
        for part in (path or []):
            cur = cur[int(part)]
        if key:
            cur[key] = value
        else:
            data = value
        return json.dumps(data, ensure_ascii=False)
    except (TypeError, ValueError, KeyError, IndexError):
        return raw


def comfy_apply_workflow_settings(wf_json, wf, settings):
    """按工作流的 ui_schema 把专属设置注入到 API 工作流。"""
    if not isinstance(settings, dict) or not settings:
        return wf_json
    schema = wf.get("ui_schema") or {}
    for group in schema.get("groups") or []:
        for field in group.get("fields") or []:
            key = str(field.get("key") or "")
            if not key or key not in settings:
                continue
            node = wf_json.get(str(field.get("node") or ""))
            if node is None:
                continue
            field_name = field.get("field") or "value"
            value = settings[key]
            if field.get("json_path") is not None:
                raw = node.setdefault("inputs", {}).get(field_name)
                node["inputs"][field_name] = _set_json_path(
                    raw, field.get("json_path"), field.get("json_key"), value)
            else:
                node.setdefault("inputs", {})[field_name] = value
    return wf_json


def comfy_apply_longforge_scene(wf_json, prompt, image_names, audio_names, settings):
    """LongForge 的项目节点吃 scene_data / media_state，不按普通 prompt 节点。"""
    settings = settings or {}
    scenes = settings.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        scenes = [{"name": "Scene 1", "prompt": prompt or ""}]
    clean = []
    for index, item in enumerate(scenes):
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        entry["name"] = str(entry.get("name") or "Scene %d" % (index + 1))
        entry["prompt"] = str(entry.get("prompt") or "")
        clean.append(entry)
    if not clean:
        clean = [{"name": "Scene 1", "prompt": prompt or ""}]
    if len(clean) == 1 and not clean[0].get("prompt", "").strip() and prompt:
        clean[0]["prompt"] = prompt
    project = wf_json.get("9")
    if project is not None:
        project.setdefault("inputs", {})
        project["inputs"]["scene_data"] = json.dumps(clean, ensure_ascii=False)
        for key in ("action", "run_mode"):
            if settings.get(key):
                project["inputs"][key] = settings[key]
    media = []
    for name in image_names or []:
        media.append({"kind": "picture", "file": name, "enabled": True})
    for name in audio_names or []:
        media.append({"kind": "audio", "file": name, "enabled": True})
    loader = wf_json.get("19")
    if loader is not None:
        loader.setdefault("inputs", {})["media_state"] = json.dumps(media, ensure_ascii=False)
    return wf_json


def _mapping_transform(mapping, slot):
    """读取端口映射里为某标准槽位选择的转换插件 id（未选择返回空串）。"""
    raw = (mapping or {}).get("transforms")
    if not isinstance(raw, dict):
        return ""
    return str(raw.get(slot) or "").strip()


# ============================ HTTP 服务 ============================

class ProxyHandler(BaseHTTPRequestHandler):
    """Suppress default HTTP logging to keep console clean."""

    def log_message(self, fmt, *args):
        """Override: redirect HTTP access logs to file, not console."""
        log_debug("HTTP " + (fmt % args))

    def _send_task_json(self, status, payload, media, raw=None, envelope_status=None):
        """任务结果/查询响应：旧键保持，附加标准输出信封。"""
        self._send_json(status, _envelope.attach(
            payload, media=media, status=envelope_status, raw=raw))

    def _send_json(self, status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            # 客户端已断开（Updream 刷新/取消轮询），忽略即可
            pass

    def _send_html(self, status, html):
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        ctype = self.headers.get("Content-Type", "")
        # 尝试 JSON
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            pass
        # 尝试 multipart/form-data
        if "multipart" in ctype:
            return self._parse_multipart_simple(raw, ctype)
        return None

    def _parse_multipart_simple(self, raw, content_type):
        """简单解析 multipart/form-data, 返回 dict (文本字段) 和 images 列表"""
        result = {}
        boundary = None
        for part in content_type.split(";"):
            part = part.strip()
            if part.startswith("boundary="):
                boundary = part[9:].strip('"')
                break
        if not boundary:
            return None
        delimiter = ("--" + boundary).encode()
        segments = raw.split(delimiter)
        for seg in segments:
            if not seg or seg == b"--\r\n" or seg == b"--":
                continue
            if b"\r\n\r\n" not in seg:
                continue
            header_part, _, body_part = seg.partition(b"\r\n\r\n")
            header_text = header_part.decode("utf-8", errors="replace")
            name = None
            filename = None
            ctype_field = None
            for line in header_text.split("\r\n"):
                line = line.strip()
                if line.lower().startswith("content-disposition:"):
                    for token in line.split(";"):
                        token = token.strip()
                        if token.startswith("name="):
                            name = token[5:].strip('"')
                        elif token.startswith("filename="):
                            filename = token[9:].strip('"')
                elif line.lower().startswith("content-type:"):
                    ctype_field = line.split(":", 1)[1].strip()
            if not name:
                continue
            value = body_part
            if value.endswith(b"\r\n"):
                value = value[:-2]
            if filename or ctype_field:
                result.setdefault("__files__", []).append(
                    (filename or "file", value, ctype_field or ""))
                fl = (filename or "").lower()
                cl = (ctype_field or "").lower()
                if cl.startswith("audio/") or os.path.splitext(fl)[1] in AUDIO_EXTS:
                    result.setdefault("__audios__", []).append(
                        (filename or "voice.wav", value, ctype_field or "audio/wav"))
                else:
                    # 图片字段: 存到 result["__images__"] 列表
                    if "__images__" not in result:
                        result["__images__"] = []
                    result["__images__"].append((filename or "image", value, ctype_field or "image/png"))
            else:
                try:
                    result[name] = value.decode("utf-8")
                except Exception:
                    result[name] = value.decode("latin-1")
        return result

    def _extract_api_key(self):
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            return auth[7:].strip()
        return ""

    def do_GET(self):
        path = self.path.rstrip("/")
        if path == "" or path == "/":
            self._handle_webui()
        elif path == "/api/workflows":
            self._send_json(200, {"workflows": list_workflows()})
        elif path.split("?")[0] == "/api/status":
            q = parse_qs(urlparse(self.path).query)
            self._handle_status(lite=bool(q.get("lite")))
        elif path.split("?")[0] == "/api/rules":
            q = parse_qs(urlparse(self.path).query)
            scope = (q.get("scope") or [""])[0]
            if scope not in ENHANCER_SCOPES:
                scope = _scope_for_workflow(get_active_workflow())
            self._send_json(200, get_rules_info(scope))
        elif path.split("?")[0] == "/api/rules/versions":
            q = parse_qs(urlparse(self.path).query)
            scope = (q.get("scope") or [""])[0]
            if scope not in ENHANCER_SCOPES:
                scope = _scope_for_workflow(get_active_workflow())
            self._send_json(200, {"ok": True, "scope": scope,
                                  "versions": list_rules_versions(scope)})
        elif path.split("?")[0] == "/api/rules/version":
            q = parse_qs(urlparse(self.path).query)
            scope = (q.get("scope") or [""])[0]
            if scope not in ENHANCER_SCOPES:
                scope = _scope_for_workflow(get_active_workflow())
            self._send_json(200, get_rules_version(scope, (q.get("name") or [""])[0]))
        elif path == "/api/comfyui":
            self._handle_comfyui_get()
        elif path == "/api/long-video":
            self._send_json(200, long_video_api_info())
        elif path in ("/models", "/v1/models"):
            self._send_json(200, {"object": "list", "data": [
                {"id": "gpt-image-2", "object": "model"},
                {"id": "gpt-image-2.5-flare", "object": "model"},
                {"id": "gpt-image-2.5-sunburst", "object": "model"},
            ]})
        elif path.split("?")[0] == "/comfy/view":
            self._handle_comfy_view()
        elif path.startswith("/files/longvideo/"):
            self._serve_long_video_file(path.rsplit("/", 1)[-1])
        elif "/contents/generations/tasks/" in path:
            task_id = path.rsplit("/", 1)[-1]
            self._handle_query(task_id)
        else:
            self._send_json(404, {"error": "Not Found", "path": self.path})

    def do_POST(self):
        path = self.path.rstrip("/")
        if path.endswith("/contents/generations/tasks"):
            self._handle_submit()
        elif path in ("/images/generations", "/v1/images/generations",
                      "/images/edits", "/v1/images/edits"):
            self._handle_openai_images()
        elif path == "/api/comfyui/save":
            self._handle_comfyui_save()
        elif path == "/api/comfyui/test":
            self._handle_comfyui_test()
        elif path == "/api/rules/save":
            body = self._read_body()
            if not body or not isinstance(body.get("content"), str):
                self._send_json(400, {"ok": False, "error": "缺少 content"})
                return
            scope = self._body_scope(body)
            if not scope:
                return
            log_info("[Rules] %s 规则已更新 (%d 字)" % (scope, len(body["content"])))
            self._send_json(200, save_rules(body["content"], scope))
        elif path == "/api/rules/restore-default":
            scope = self._body_scope(self._read_body() or {})
            if not scope:
                return
            r = restore_rules_default(scope)
            if r.get("ok"):
                log_info("[Rules] %s 已还原默认版本" % scope)
            self._send_json(200, r)
        elif path == "/api/rules/restore-prev":
            scope = self._body_scope(self._read_body() or {})
            if not scope:
                return
            r = restore_rules_prev(scope)
            if r.get("ok"):
                log_info("[Rules] %s 已还原上一版 (%s)" % (scope, r.get("from")))
            self._send_json(200, r)
        elif path == "/api/rules/save-version":
            body = self._read_body() or {}
            scope = self._body_scope(body)
            if not scope:
                return
            r = save_rules_version(scope, body.get("name"), body.get("content"))
            if r.get("ok"):
                log_info("[Rules] %s 已保存模板「%s」(%d 字，未应用)"
                         % (scope, r.get("name"), r.get("length")))
            self._send_json(200, r)
        elif path == "/api/rules/restore-version-default":
            body = self._read_body() or {}
            scope = self._body_scope(body)
            if not scope:
                return
            r = restore_rules_version_default(scope, body.get("name"))
            if r.get("ok"):
                log_info("[Rules] %s 模板「%s」已还原默认" % (scope, r.get("name")))
            self._send_json(200, r)
        elif path == "/api/rules/restore-version-prev":
            body = self._read_body() or {}
            scope = self._body_scope(body)
            if not scope:
                return
            r = restore_rules_version_prev(scope, body.get("name"))
            if r.get("ok"):
                log_info("[Rules] %s 模板「%s」已还原上一版" % (scope, r.get("name")))
            self._send_json(200, r)
        elif path == "/api/rules/use-version":
            body = self._read_body() or {}
            scope = self._body_scope(body)
            if not scope:
                return
            r = use_rules_version(scope, body.get("name"), content=body.get("content"))
            if r.get("ok"):
                log_info("[Rules] %s 已应用模板「%s」（%d 字）"
                         % (scope, r.get("name") or "文本框内容", r.get("length")))
            self._send_json(200, r)
        elif path == "/api/rules/delete-version":
            body = self._read_body() or {}
            scope = self._body_scope(body)
            if not scope:
                return
            r = delete_rules_version(scope, body.get("name"))
            if r.get("ok"):
                log_info("[Rules] %s 已删除版本「%s」" % (scope, r.get("name")))
            self._send_json(200, r)
        elif path == "/api/rules/rename-version":
            body = self._read_body() or {}
            scope = self._body_scope(body)
            if not scope:
                return
            r = rename_rules_version(scope, body.get("name"), body.get("new_name"))
            if r.get("ok"):
                log_info("[Rules] %s 模板「%s」已改名为「%s」"
                         % (scope, r.get("old_name"), r.get("name")))
            self._send_json(200, r)
        elif path == "/api/enhancer/toggle":
            body = self._read_body() or {}
            scope = self._body_scope(body)
            if not scope:
                return
            r = set_enhancer_enabled(scope, bool(body.get("enabled")))
            if r.get("ok"):
                log_info("[Enhancer] %s提示词优化已%s"
                         % ({"cloud": "云端", "local": "本地", "image": "图片"}.get(scope, scope),
                            "开启" if r["enabled"] else "关闭"))
            self._send_json(200, r)
        elif path == "/api/enhancer/engine":
            body = self._read_body() or {}
            engine = (body.get("engine") or "").strip().lower()
            if engine not in ("runninghub", "comfyui", "lmstudio"):
                self._send_json(400, {"ok": False, "error": "engine 只能是 runninghub、comfyui 或 lmstudio"})
                return
            r = set_enhancer_engine(engine)
            if r.get("ok"):
                names = {"runninghub": "云端 RunningHub LLM",
                         "comfyui": "本地 Qwen3-VL（ComfyUI）",
                         "lmstudio": "本地 LM Studio"}
                log_info("[Enhancer] 云端/本地优化引擎已切换为 %s" % names.get(engine, engine))
            self._send_json(200 if r.get("ok") else 400, r)
        elif path == "/api/enhancer/lmstudio":
            body = self._read_body() or {}
            r = set_lmstudio_config(body.get("base_url"), body.get("model"),
                                    body.get("unload_after"), body.get("load_before"))
            if r.get("ok"):
                log_info("[Enhancer] LM Studio 配置: %s | 模型 %s | 用完卸载 %s"
                         % (r.get("base_url"), r.get("model") or "自动",
                            "是" if r.get("unload_after") else "否"))
            self._send_json(200 if r.get("ok") else 400, r)
        elif path == "/api/enhancer/model":
            body = self._read_body() or {}
            r = set_enhancer_model((body.get("model") or "").strip())
            if r.get("ok"):
                log_info("[Enhancer] 云端优化模型已切换为 %s" % r["model"])
            self._send_json(200 if r.get("ok") else 400, r)
        elif path == "/api/prompt-cache/clear":
            r = prompt_cache_clear()
            log_info("[Cache] 已清空提示词缓存 %d 条" % r["cleared"])
            self._send_json(200, r)
        elif path in ("/api/video-mode", "/api/local-mode", "/api/cloud-mode"):
            body = self._read_body() or {}
            mode = (body.get("mode") or "").strip().lower()
            if mode not in ALL_VIDEO_MODES:
                self._send_json(400, {"ok": False, "error": "mode 只能是 %s"
                                      % " / ".join(ALL_VIDEO_MODES)})
                return
            if mode in CLOUD_EXTRA_MODES and (ACTIVE_PORT or 0) not in (0, 8000):
                self._send_json(400, {"ok": False, "error": "该模式仅云端 8000 可用"})
                return
            r = set_video_mode(mode)
            if r.get("ok"):
                log_info("[Task] 视频模式（本地+云端共用）已切换为 %s"
                         % (r.get("name") or mode))
            self._send_json(200, r)
        elif path == "/api/local-upscale":
            body = self._read_body() or {}
            r = set_local_upscale(body.get("mode"), body.get("factor"), body.get("params"))
            if r.get("ok"):
                up_label = (load_ui_labels().get("local_upscale") or {}).get(r.get("mode"), r.get("mode"))
                log_info("[Task] 超分方案（本地+云端共用）已设为 %s | %s"
                         % (up_label, json.dumps(r.get("params") or {}, ensure_ascii=False)))
            self._send_json(200, r)
        elif path == "/api/local-user-mp":
            body = self._read_body() or {}
            r = set_local_user_mp(body.get("megapixels"), body.get("ignore_resolution"))
            if r.get("ok"):
                log_info("[Task] 手动 megapixels（本地+云端共用）已设为 %sMP | 忽略 updream 分辨率: %s"
                         % (r.get("megapixels"), "开" if r.get("ignore_resolution") else "关"))
            self._send_json(200 if r.get("ok") else 400, r)
        elif path == "/api/local-image-mode":
            body = self._read_body() or {}
            mode = (body.get("mode") or "").strip().lower()
            if mode not in ("standard", "fast", "qwen"):
                self._send_json(400, {"ok": False, "error": "mode 只能是 standard / fast / qwen"})
                return
            r = set_local_image_mode(mode)
            if r.get("ok"):
                log_info("[Task] 本地图片模式已切换为 %s"
                         % {"fast": "快速 6 步", "qwen": "Qwen Image 2.1 Turbo 8 步",
                            }.get(mode, "标准 8 步"))
            self._send_json(200, r)
        elif path == "/api/long-video":
            body = self._read_body() or {}
            r = set_long_video_config(body.get("enabled"), body.get("force_all"))
            if r.get("ok"):
                log_info("[LongVideo] 长视频已%s | 所有任务强制: %s"
                         % ("开启" if r.get("enabled") else "关闭",
                            "开" if r.get("force_all") else "关"))
            self._send_json(200 if r.get("ok") else 400, r)
        elif path == "/api/updream-wan3":
            body = self._read_body() or {}
            r = set_updream_wan3_config(body.get("ignore_resolution"))
            if r.get("ok"):
                log_info("[Wan3] 忽略 UPdream 分辨率: %s"
                         % ("开" if r.get("ignore_resolution") else "关"))
            self._send_json(200 if r.get("ok") else 400, r)
        elif path == "/api/long-video/rules":
            body = self._read_body() or {}
            if not isinstance(body.get("content"), str):
                self._send_json(400, {"ok": False, "error": "缺少 content"})
                return
            if len(body["content"]) > 100000:
                self._send_json(400, {"ok": False, "error": "规则过长（上限 100000 字）"})
                return
            cfg = long_video.long_video_config(get_settings())
            werr = long_video.write_rules(body["content"], cfg)
            if werr:
                self._send_json(500, {"ok": False, "error": werr})
                return
            log_info("[LongVideo] 拆段规则已更新 (%d 字)" % len(body["content"]))
            self._send_json(200, {"ok": True, "length": len(body["content"])})
        else:
            self._send_json(404, {"error": "Not Found", "path": self.path})

    def _body_scope(self, body):
        """从请求体取作用域，缺省按当前端口的工作流派生"""
        scope = (body or {}).get("scope") or _scope_for_workflow(get_active_workflow())
        if scope not in ENHANCER_SCOPES:
            self._send_json(400, {"ok": False, "error": "未知作用域: %s" % scope})
            return None
        return scope

    def _handle_webui(self):
        wf = get_active_workflow() or {}
        port = self.server.server_address[1]
        self._send_html(200, render_webui(wf, port))

    def _handle_comfyui_get(self):
        cfg = get_comfyui_config()
        ok, _url, err = comfy_check_available(timeout=3)
        cfg["available"] = ok
        cfg["error"] = err
        cfg["dir_exists"] = bool(cfg["dir"]) and os.path.isdir(resolve_comfyui_dir(cfg["dir"]))
        self._send_json(200, cfg)

    def _handle_comfyui_save(self):
        body = self._read_body()
        if not body or not isinstance(body, dict):
            self._send_json(400, {"ok": False, "error": "请求体不是合法 JSON"})
            return
        ok, err, cfg = save_comfyui_config(body.get("host"), body.get("port"), body.get("dir"))
        if not ok:
            self._send_json(400, {"ok": False, "error": err})
            return
        log_info("[ComfyUI] 配置已保存: %s | 路径 %s" % (cfg["url"], cfg["dir"] or "(未设置)"))
        cfg["ok"] = True
        cfg["warn"] = ("安装路径不存在，一键启动时不会自动拉起 ComfyUI"
                       if cfg["dir"] and not os.path.isdir(resolve_comfyui_dir(cfg["dir"])) else None)
        self._send_json(200, cfg)

    def _handle_comfyui_test(self):
        body = self._read_body() or {}
        ok, url, err = probe_comfyui(body.get("host"), body.get("port"))
        self._send_json(200, {"ok": ok, "url": url, "error": err})

    def _handle_status(self, lite=False):
        wf = get_active_workflow() or {}
        settings = get_settings()
        policy = get_output_policy()
        scope = _scope_for_workflow(wf)
        wf_type = _wf_type(wf)
        enh_cfg = _port_enhancer_cfg(scope)
        enh_engine = _enhancer_engine(settings)
        data = {
            "active_workflow": wf.get("name"),
            "backend": wf.get("backend", "runninghub"),
            "type": wf_type,
            "scope": scope,
            "enhancer_enabled": bool(enh_cfg.get("enabled")),
            "enhancer_llm": enh_engine,
            "runninghub_url": settings.get("runninghub_url", "https://www.runninghub.cn"),
            "comfyui_url": settings.get("comfyui_url", "http://127.0.0.1:8188"),
            # 两端共用输出策略（旧键名保留，前端脚本无需改）
            "video_mode": policy["video_mode"],
            "local_upscale": policy["upscale"],
            "local_upscale_params": policy["upscale_params"],
            "local_user_megapixels": policy["user_megapixels"],
            "local_ignore_resolution": policy["ignore_resolution"],
            "default_duration": policy["default_duration"],
            "default_ratio": policy["default_ratio"],
            "updream_wan3": get_updream_wan3_config(),
            "cloud_deploy": cloud_deploy_status(),
        }
        try:
            policy_port = runtime_plan.port_policy(ACTIVE_PORT)
        except Exception:
            policy_port = None
        if policy_port:
            data["port"] = {
                "id": policy_port.get("id"),
                "label": policy_port.get("label"),
                "type": policy_port.get("type"),
                "backends": policy_port.get("backends"),
                "long_video": policy_port.get("long_video"),
            }
        if wf.get("backend") == "comfyui":
            # lite 模式供控制台健康检查使用，跳过 ComfyUI 探测，避免每端口都等 3 秒
            if lite:
                data["comfyui_available"] = None
                data["comfyui_error"] = ""
            else:
                ok, _url, err = comfy_check_available(timeout=3)
                data["comfyui_available"] = ok
                data["comfyui_error"] = err
        self._send_json(200, data)

    def _resolve_runtime_workflow(self, media_type):
        """按 8010 端口配置解析本次提交的工作流；失败时已写回响应并返回 None。"""
        header_key = self._extract_api_key()
        try:
            decision = runtime_plan.resolve(ACTIVE_PORT, media_type, header_key=header_key)
        except Exception as exc:
            log_error("[Runtime] 端口 %s 决策异常，沿用旧逻辑: %s" % (ACTIVE_PORT, exc))
            return get_active_workflow()
        if decision.get("fallback"):
            wf = get_active_workflow()
            if not wf:
                self._send_json(500, {"error": "未配置任何工作流"})
                return None
            return wf
        if not decision.get("ok"):
            err = decision.get("error") or {}
            log_error("[Runtime] 端口 %s 拒绝%s请求 | %s | %s" % (
                ACTIVE_PORT, "视频" if media_type == "video" else "图片",
                err.get("code") or "", err.get("message") or ""))
            self._send_json(503, {
                "error": err.get("message") or "端口未就绪",
                "code": err.get("code") or "E_NO_BACKEND",
                "hint": err.get("hint") or "",
            })
            return None
        bound_id = ""
        with _config_lock:
            _reload_if_changed_locked()
            wf = _find_workflow(decision.get("workflow_id"))
            bound_id = (wf or {}).get("id") or ""
            if wf:
                wf = _refine_variant(wf)
        if not wf:
            self._send_json(503, {
                "error": "端口绑定的工作流不存在：%s" % (decision.get("workflow_id") or ""),
                "code": "E_PORT_WF_MISSING",
                "hint": "打开 http://127.0.0.1:8010/ 重新绑定默认工作流",
            })
            return None
        log_info("[Runtime] 端口 %s -> %s | %s | %s" % (
            ACTIVE_PORT, wf.get("name") or wf.get("id"),
            runtime_plan.BACKEND_LABELS.get(decision.get("backend"),
                                            decision.get("backend") or ""),
            decision.get("reason") or ""))
        if wf.get("id") != bound_id:
            log_debug("[Runtime] 端口 %s 变体切换 %s -> %s，使用变体自身映射"
                      % (ACTIVE_PORT, bound_id, wf.get("id")))
            return wf
        return _apply_port_mapping(wf)

    def _handle_submit(self):
        body = self._read_body()
        if body is None:
            self._send_json(400, {"error": "请求体不是合法 JSON"})
            return
        wf = self._resolve_runtime_workflow("video")
        if not wf:
            return
        _video_count = image_request_count(body)
        if _video_count > 1:
            log_info("[Task] 视频端口生成数量固定为 1，已忽略请求的 n=%d" % _video_count)
        if wf.get("backend") == "comfyui":
            self._handle_submit_comfyui(body, wf)
            return
        if wf.get("backend") == "runninghub" and _is_placeholder(wf.get("workflow_id")):
            self._send_json(400, {"error": "云端工作流 ID 未配置：请按 cloud_export/README.md 部署后，"
                                           "把「%s」的 workflow_id 填入 workflows.json"
                                           % (wf.get("name") or wf.get("id"))})
            return
        api_key = self._extract_api_key() or _default_runninghub_key()
        if not api_key and wf.get("backend") != "updream_cli":
            self._send_json(401, {"error": "需要 RunningHub API Key"})
            return

        # 调试: 落盘最近一次云端提交的请求体(超长 data URI 只保留头部), 便于核对多图顺序
        try:
            import json as _dump_json
            _dbg_body = _dump_json.loads(_dump_json.dumps(body))
            _dbg_content = _dbg_body.get("content")
            if isinstance(_dbg_content, list):
                for _it in _dbg_content:
                    if not isinstance(_it, dict):
                        continue
                    for _k in ("image_url", "video_url", "audio_url"):
                        _v = _it.get(_k)
                        if isinstance(_v, dict) and isinstance(_v.get("url"), str):
                            _u = _v["url"]
                            if len(_u) > 200:
                                _v["url"] = _u[:160] + "...(len=%d)" % len(_u)
                        elif isinstance(_v, str) and len(_v) > 200:
                            _it[_k] = _v[:160] + "...(len=%d)" % len(_v)
            os.makedirs(_CACHE_DIR, exist_ok=True)
            with open(CLOUD_SUBMIT_DEBUG_PATH, "w", encoding="utf-8") as _df:
                _dump_json.dump(_dbg_body, _df, ensure_ascii=False, indent=1)
        except Exception:
            pass

        policy = get_output_policy()
        content = body.get("content") or []
        ratio = body.get("ratio") or body.get("aspect_ratio") or policy["default_ratio"]
        duration = body.get("duration", policy["default_duration"])
        prompt, images, videos, audios = parse_seedance_content(content)

        # 参数处理：按端口绑定流水线的规则改标准层取值（提示词 / 画幅 / 时长 / 画质 / 参考素材）
        _proc = pipeline_process_request(
            str(ACTIVE_PORT), wf,
            {"prompt": prompt, "ratio": ratio, "duration": duration,
             "resolution": body.get("resolution") or body.get("quality") or "",
             "megapixels": body.get("megapixels"),
             "images": images, "videos": videos, "audios": audios},
            label="%s|%s" % (ACTIVE_PORT, wf.get("id")))
        if _proc:
            prompt = _proc["prompt"]
            ratio = _proc["ratio"] or ratio
            duration = _proc["duration"]
            images, videos, audios = _proc["images"], _proc["videos"], _proc["audios"]
            body = dict(body)
            body["resolution"] = _proc["resolution"]
            body["megapixels"] = _proc["megapixels"]
            wf = pipeline_merge_transforms(wf, _proc["transforms"])

        wf_type = wf.get("type", "video")
        if (not images and wf_type == "video"
                and wf.get("backend") != "updream_cli"
                and wf.get("endpoint_type") != "magi2"):
            self._send_json(400, {"error": "该工作流为参考生视频，必须至少提供 1 张参考图。"})
            return
        if wf.get("endpoint_type") == "magi2" and not (images or videos or audios):
            self._send_json(400, {"error": "Magi-2 至少需要 1 张参考图 / 1 段参考视频 / 1 段参考音频"})
            return

        # 长视频模式：端口配置优先（关键词前缀 / 强制所有任务）；Tela 单段直出不走拆段
        if wf_type == "video" and not wf.get("tela"):
            lv_cfg = _port_long_video_cfg()
            if long_video.is_long_video_prompt(prompt, lv_cfg):
                self._handle_submit_long_video(body, wf, policy, ratio, duration, prompt,
                                               images, videos, audios, api_key)
                return

        # Updream CLI wan-3.0：单段任务走同一套后台任务，前端轮询方式不变
        if wf.get("backend") == "updream_cli":
            if wf.get("tela"):
                self._handle_submit_tela(body, wf, policy, ratio, duration, prompt,
                                         images, videos, audios, api_key)
            else:
                self._handle_submit_wan3(body, wf, policy, ratio, duration, prompt,
                                         images, videos, audios, api_key)
            return

        log_info("[Task] 收到云端视频请求 | %s | %ss | %s | 参考图 %d | 提示词 %d 字"
                 % (wf.get("name") or wf.get("id") or "云端视频",
                    duration, ratio, len(images), len(prompt)))
        log_debug("[Task] 收到云端视频请求 | %s | %ss | %s | 参考图 %d | 提示词 %d 字 | content 项 %d"
                  % (wf.get("name") or wf.get("id") or "云端视频",
                     duration, ratio, len(images), len(prompt),
                     len(content) if isinstance(content, list) else -1))
        if images:
            import hashlib as _hashlib
            _fps = ", ".join(_hashlib.sha1(u.encode("utf-8")).hexdigest()[:8] for u in images)
            log_debug("[Task] 参考图 URL 指纹(%d): %s" % (len(images), _fps))
            log_debug("[Task] 参考图来源(%d): %s" % (len(images), " | ".join(
                u.split("?")[0][-56:] for u in images)))
        try:
            _kinds = []
            for _it in (content if isinstance(content, list) else []):
                if not isinstance(_it, dict):
                    _kinds.append(type(_it).__name__)
                    continue
                _t = _it.get("type")
                if _t == "text":
                    _kinds.append("text(%d字)" % len(_it.get("text") or ""))
                elif _it.get("role"):
                    _kinds.append("%s/role=%s" % (_t, _it.get("role")))
                else:
                    _kinds.append(str(_t))
            log_debug("[Task] content 结构: %s" % " | ".join(_kinds))
        except Exception:
            pass

        settings = get_settings()
        mapping = wf.get("mapping", {})
        direct = mapping.get("direct_api", False)
        rh_base = settings.get("runninghub_url", "https://www.runninghub.cn")
        workflow_id = wf.get("workflow_id", "")
        raw_prompt = prompt
        prompt_enhanced = False
        cache_hit = False
        cache_key = None
        seed_override = None

        # 提示词优化: 云端那套（RunningHub LLM），仅视频链路
        media_cache = {}
        enh_cfg = _port_enhancer_cfg("cloud")
        if enh_cfg.get("enabled") and wf_type == "video":
            cache_key = _prompt_cache_key("cloud", prompt, duration, ratio, enh_cfg,
                                          len(images), len(videos), len(audios))
            cached = prompt_cache_lookup(cache_key)
            if cached and cached.get("prompt"):
                prompt = _clean_video_prompt(cached["prompt"])
                prompt_enhanced = True
                cache_hit = True
                seed_override = cached.get("seed")
                if not seed_override:
                    seed_override = random.randint(1, 2 ** 50)
                    prompt_cache_store(cache_key, cached.get("raw") or raw_prompt,
                                       prompt, seed_override)
                log_info("[Cache] 提示词缓存命中 | 跳过优化 | 原文 %d 字 | seed=%d"
                         % (len(raw_prompt), seed_override))
        if enh_cfg.get("enabled") and wf_type == "video" and not cache_hit:
            if images:
                log_debug("[Enhancer] 收到参考图 %d 张，顺位: %s"
                          % (len(images), " | ".join(
                              "%d:%s" % (i + 1, (u or "").split("?")[0][-32:])
                              for i, u in enumerate(images[:9]))))
            new_prompt, media_cache, enh_err = _enhance_prompt_guarded(
                prompt, images, videos, audios, enh_cfg, api_key, _download_media_bytes,
                logger=log_info, duration=duration, ratio=ratio, logger_detail=log_debug)
            if enh_err:
                log_error("[Enhancer] %s" % enh_err)
                self._send_json(500, {"error": enh_err})
                return
            if new_prompt:
                new_prompt = _clean_video_prompt(new_prompt)
            if new_prompt and new_prompt != prompt:
                log_debug("[Enhancer] 原文(%d字): %s" % (len(prompt), prompt[:400]))
                log_debug("[Enhancer] 优化(%d字): %s" % (len(new_prompt), new_prompt[:800]))
                prompt = new_prompt
                prompt_enhanced = True
                seed_override = random.randint(1, 2 ** 50)
                prompt_cache_store(cache_key, raw_prompt, new_prompt, seed_override)
                log_info("[Cache] 已记录云端优化结果 | seed=%d" % seed_override)
        if seed_override is None:
            seed_override = random.randint(1, 2 ** 50)

        # Magi-2 标准模型 API：扁平 JSON，固定 1080p，原生音效，不需要超分
        if wf.get("endpoint_type") == "magi2":
            if not str(prompt or "").strip():
                self._send_json(400, {"error": "Magi-2 需要提示词（prompt）"})
                return
            task_id, err = rh_submit_magi2(
                rh_base, api_key, prompt, images, videos, audios,
                duration, ratio, seed_override)
            if err:
                self._send_json(500, {"error": err})
                return
            self._send_task_json(200, {"id": task_id, "status": "running"}, "video")
            _task_backend[task_id] = "cloud"
            log_info("[Task] %s | Magi-2 | 1080p | %s | %ds | 参考图 %d 视频 %d 音频 %d"
                     % (task_id, magi2_ratio(ratio), magi2_duration(duration),
                        len(images), len(videos), len(audios)))
            return

        # 提取画质参数: 优先 resolution (480p/720p), 其次 megapixels (0.5/1.0)
        resolution = body.get("resolution") or body.get("quality") or ""
        megapixels = body.get("megapixels")
        # 云端工作流里 149/150 等图槽的默认值可能还是本地文件名，空着的槽会被跳过，
        # 但有默认值的槽必须覆盖，否则 LoadImage 找不到文件。用最后一张图补齐到 min_image_slots。
        min_imgs = int(wf.get("min_image_slots") or 0)
        if images and len(images) < min_imgs:
            images = list(images) + [images[-1]] * (min_imgs - len(images))
            log_debug("补齐图片槽到 %d 张" % min_imgs)
        node_info_list = rh_build_node_info_list(mapping, prompt, images, videos, audios,
                                                 ratio, duration, megapixels, resolution,
                                                 wf=wf, seed=seed_override, policy=policy)
        node_info_list = pipeline_apply_cloud_nodes(
            str(ACTIVE_PORT), wf, mapping, prompt, images, videos, audios,
            ratio, duration, megapixels, resolution, seed_override, policy,
            node_info_list, label="%s|%s" % (ACTIVE_PORT, wf.get("id")))
        if wf.get("endpoint_type") == "ai-app":
            node_info_list = rh_filter_node_info_for_app(rh_base, api_key, workflow_id,
                                                         node_info_list)

        # 自动选择实例类型: instance_map (手动映射) 优先, 其次 auto_instance (智能切换)
        instance_type = wf.get("instance_type", "default")
        auto_instance = wf.get("auto_instance", False)
        instance_map = wf.get("instance_map", {})
        res_lower = str(resolution).lower().strip()
        is_720p = res_lower in ("720p", "720", "hd") or (megapixels is not None and float(megapixels) > 0.5)
        try:
            dur_int = int(duration) if duration is not None else 5
        except (TypeError, ValueError):
            dur_int = 5

        if instance_map and res_lower:
            # 手动映射: 480p->default, 1080p->ultra
            for key, inst in instance_map.items():
                if res_lower == key.lower() or res_lower == key.lower().replace("p", ""):
                    instance_type = inst
                    log_debug("instance_map: %s -> %s" % (res_lower, inst))
                    break
            else:
                # instance_map 没匹配到, 走 auto_instance
                if auto_instance and is_720p and dur_int > 13:
                    instance_type = "plus"
                    log_debug("auto instance: plus (720P + %ds > 13s)" % dur_int)
                else:
                    log_debug("instance: default (%s + %ds)" % ("720P" if is_720p else res_lower, dur_int))
        elif auto_instance:
            # 智能切换: 720P + >13s -> plus
            if is_720p and dur_int > 13:
                instance_type = "plus"
                log_debug("auto instance: plus (720P + %ds > 13s)" % dur_int)
            else:
                log_debug("instance: default (%s + %ds)" % ("720P" if is_720p else "480P", dur_int))

        # 调试日志: 打印非媒体节点的提交参数
        import json as _dbg_json
        media_prefixes = ("refImage", "refVideo", "refAudio", "driveAudio", "refVideoAudio")
        def _is_media_node(n):
            if direct:
                return any(str(n["nodeId"]).startswith(p) for p in media_prefixes)
            return n["fieldName"] in {"image", "video", "audio"}
        dbg_nodes = [{"nodeId": n["nodeId"], "fieldName": n["fieldName"], "fieldValue": n["fieldValue"]}
                     for n in node_info_list if not _is_media_node(n)]
        log_debug("node_info (non-media): %s" % _dbg_json.dumps(dbg_nodes, ensure_ascii=False))
        dbg_media = [{"nodeId": n["nodeId"], "fieldName": n["fieldName"]}
                     for n in node_info_list if _is_media_node(n)]
        log_debug("node_info (media): %s" % _dbg_json.dumps(dbg_media, ensure_ascii=False))

        # 上传/转换媒体 (标准API用base64, 工作流API用RH fileName)
        use_standard = wf.get("endpoint_type") == "standard"
        for node in node_info_list:
            if not _is_media_node(node):
                continue
            url = node["fieldValue"]
            if not url or url == "None":
                continue
            if use_standard:
                cached = media_cache.get(url)
                if cached:
                    # 提示词优化阶段的本地媒体，直接转 data URI
                    import base64 as _b64
                    raw, mime = cached
                    node["fieldValue"] = "data:%s;base64,%s" % (
                        mime or "application/octet-stream", _b64.b64encode(raw).decode("ascii"))
                    continue
                data_uri, err = url_to_base64_data_uri(url)
                if err:
                    self._send_json(500, {"error": err})
                    return
                node["fieldValue"] = data_uri
            else:
                cached = media_cache.get(url)
                if cached:
                    # 优化阶段已下载过, 直接用原始字节上传, 避免二次下载
                    raw, mime = cached
                    ext = MIME_EXT.get((mime or "").split(";")[0].strip().lower())
                    if not ext:
                        ext = (mime or "").split("/")[-1].split(";")[0].strip() or "png"
                    if len(ext) > 10:
                        ext = "png"
                    file_name, err = rh_upload_bytes(rh_base, api_key, raw,
                                                     filename="ref_%s.%s" % (uuid.uuid4().hex[:8], ext),
                                                     mime=mime or "image/png")
                else:
                    file_name, err = rh_upload_media(rh_base, api_key, url)
                if err:
                    self._send_json(500, {"error": err})
                    return
                import hashlib as _hashlib2
                _src_fp = _hashlib2.sha1(url.encode("utf-8")).hexdigest()[:8] if url else "-"
                _file_fp = (file_name or "").rsplit("/", 1)[-1].split(".")[0][:8]
                log_debug("[RH] 媒体节点 %s 上传完成: %s | 源URL=%s | 内容=%s"
                          % (node["nodeId"], file_name, _src_fp, _file_fp))
                node["fieldValue"] = file_name

        endpoint_type = wf.get("endpoint_type", "workflow")
        if endpoint_type == "standard":
            submit_path = wf.get("submit_path", "")
            task_id, err = rh_submit_standard_api(rh_base, api_key, submit_path, node_info_list)
        else:
            task_id, err = rh_submit_workflow(rh_base, api_key, workflow_id, node_info_list, instance_type, endpoint_type)
        if err:
            self._send_json(500, {"error": err})
            return

        self._send_task_json(200, {"id": task_id, "status": "running"}, wf_type)
        _task_backend[task_id] = "cloud"
        res_display = str(resolution).upper() or str(megapixels or "")
        log_info("[Task] %s | %s | %s | %ds | instance=%s" % (task_id, res_display, ratio, dur_int, instance_type))

        # 云端两阶段超分：生成成功后自动提交超分工作流（或按端口选择转本地超分）
        if wf_type == "video":
            plan = cloud_upscale_plan(wf, resolution, duration)
            if plan:
                key = cloud_upscale_variant_key(plan)
                configured = bool(key) and bool(
                    cloud_upscale_config()["workflow_ids"].get(key))
                post_backend = _port_post_backend("upscale")
                if configured or post_backend == "local":
                    now = time.time()
                    for _k, _v in list(_cloud_jobs.items()):
                        if now - (_v.get("started") or now) > 6 * 3600:
                            _cloud_jobs.pop(_k, None)
                    _cloud_jobs[task_id] = {"stage": "gen", "plan": plan,
                                            "post": post_backend,
                                            "started": now,
                                            "workflow": wf.get("id")}
                    log_info("[Upscale] %s | 生成后自动超分（%s）| %s %s (%s)"
                             % (task_id, "本地" if post_backend == "local" else "云端",
                                _upscale_ui_label(plan.get("mode")),
                                comfy_upscale_label(plan), plan.get("tier")))
                else:
                    log_info("[Upscale] 云端超分工作流未配置（%s），本任务只返回原片"
                             % (key or plan.get("mode")))

    def _handle_submit_long_video(self, body, wf, policy, ratio, duration, prompt,
                                  images, videos, audios, api_key):
        """长视频：立即返回本地 taskId，后台线程拆段 -> 并发生成 -> 拼接"""
        settings = get_settings()
        lv_cfg = _port_long_video_cfg(settings)
        prompt = long_video.strip_trigger(prompt, lv_cfg)
        if not prompt:
            self._send_json(400, {"error": "长视频提示词为空：请在「长视频：」后写完整剧本"})
            return
        resolution = body.get("resolution") or body.get("quality") or ""
        megapixels = body.get("megapixels")
        if wf.get("endpoint_type") == "magi2":
            resolution, megapixels = "1080p", None
            log_info("[LongVideo] Magi-2 固定 1080p 生成（原生 1080p，无需超分）")
        wan3_cfg = get_updream_wan3_config() if wf.get("backend") == "updream_cli" else {}
        if wan3_cfg:
            if wan3_cfg["ignore_resolution"]:
                resolution, megapixels = "480P", None
                log_info("[LongVideo] 已勾选忽略 UPdream 分辨率 -> 固定 480P 生成 + RunningHub 超分")
            else:
                resolution, megapixels = _wan3_resolution(resolution, megapixels), None
                log_info("[LongVideo] 按 UPdream 传参生成 -> wan-3.0 %s" % resolution)
        enh_cfg = _port_enhancer_cfg("cloud")
        llm_cfg = _port_long_video_llm_cfg(settings)
        task_id = "lv" + uuid.uuid4().hex
        root = LONGVIDEO_ROOT
        os.makedirs(root, exist_ok=True)
        work_dir = os.path.join(root, task_id)
        result_path = os.path.join(root, "results", task_id + ".mp4")
        try:
            long_video.cleanup_old(root, lv_cfg["keep_hours"], keep_task_id=task_id)
        except Exception:
            pass
        job = {
            "status": "running", "stage": "splitting", "done": 0, "total": 0,
            "started": time.time(), "workflow": wf.get("id") or wf.get("name"),
            "segments": [], "work_dir": work_dir, "result_path": result_path,
            "media_files": {}, "downloads": {}, "error": "", "result_url": "",
            "wan3_project": "", "wan3_media": {}, "wan3_media_lock": threading.Lock(),
            "wan3_force_upscale": bool(wan3_cfg and wan3_cfg.get("ignore_resolution")),
        }
        with _long_lock:
            _long_jobs[task_id] = job
            now = time.time()
            for _k, _v in list(_long_jobs.items()):
                if _v.get("status") != "running" and now - (_v.get("started") or now) > 6 * 3600:
                    _long_jobs.pop(_k, None)

        def _worker():
            _run_long_video_job(task_id, job, wf, api_key, policy, ratio, resolution,
                                megapixels, images, videos, audios, prompt,
                                lv_cfg, llm_cfg, enh_cfg)

        threading.Thread(target=_worker, name="longvideo-" + task_id, daemon=True).start()
        self._send_task_json(200, {"id": task_id, "status": "running"}, "video")
        log_info("[LongVideo] %s | 已受理 | 忽略 UPdream 时长 %ss | %s | 参考图 %d | 提示词 %d 字"
                 % (task_id, duration, ratio, len(images), len(prompt)))

    def _handle_submit_wan3(self, body, wf, policy, ratio, duration, prompt,
                            images, videos, audios, api_key):
        """wan-3.0 单段：复用长视频后台任务与轮询，1 段不拆"""
        settings = get_settings()
        wan3_cfg = get_updream_wan3_config()
        cli = updream_wan3.resolve_cli(wan3_cfg["cli"])
        ok, aerr = updream_wan3.check_auth(cli)
        if not ok:
            self._send_json(400, {"error": "updream CLI 未登录或不可用：%s" % aerr})
            return
        profile = _cli_profile()
        draft = bool(profile.get("draft"))
        defaults = profile.get("defaults") or {}
        if draft:
            resolution = str(defaults.get("resolution") or "480p")
            log_info("[Draft] %s | 草稿档固定 %s / %ss"
                     % (profile.get("label") or profile.get("key"), resolution,
                        defaults.get("duration") or 4))
        elif wan3_cfg["ignore_resolution"]:
            resolution = "480P"
            log_info("[Wan3] 已勾选忽略 UPdream 分辨率 -> 固定 480P 生成 + RunningHub 超分")
        else:
            resolution = _wan3_resolution(body.get("resolution") or body.get("quality"),
                                          body.get("megapixels"))
            log_info("[CLI] %s | 按 UPdream 传参生成 -> %s"
                     % (profile.get("label") or profile.get("key"), resolution))
        try:
            dur = int(duration)
        except (TypeError, ValueError):
            dur = 5
        dur = max(2, min(30, dur))
        if draft:
            try:
                dur = max(2, min(30, int(defaults.get("duration") or 4)))
            except (TypeError, ValueError):
                dur = 4

        seed = body.get("seed")
        if seed not in (None, ""):
            try:
                seed = int(seed)
            except (TypeError, ValueError):
                seed = None
        else:
            seed = None

        task_id = "w3" + uuid.uuid4().hex
        root = LONGVIDEO_ROOT
        os.makedirs(root, exist_ok=True)
        work_dir = os.path.join(root, task_id)
        result_path = os.path.join(root, "results", task_id + ".mp4")
        lv_cfg = _port_long_video_cfg(settings)
        lv_cfg["concurrency"] = 1
        lv_cfg["upscale_timing"] = "per_segment"
        enh_cfg = _port_enhancer_cfg("cloud")
        llm_cfg = _port_long_video_llm_cfg(settings)
        job = {
            "status": "running", "stage": "enhancing", "done": 0, "total": 1,
            "started": time.time(), "workflow": wf.get("id") or wf.get("name"),
            "segments": [], "work_dir": work_dir, "result_path": result_path,
            "media_files": {}, "downloads": {}, "error": "", "result_url": "",
            "wan3_project": "", "wan3_media": {}, "wan3_media_lock": threading.Lock(),
            "wan3_force_upscale": bool(wan3_cfg["ignore_resolution"]) and not draft,
            "cli_profile": profile, "cli_model": profile.get("key") or "",
            "draft": draft, "seed": seed,
        }
        with _long_lock:
            _long_jobs[task_id] = job
        pre = [{"index": 1, "duration": dur, "prompt": prompt}]

        def _worker():
            _run_long_video_job(task_id, job, wf, api_key, policy, ratio, resolution,
                                None, images, videos, audios, prompt,
                                lv_cfg, llm_cfg, enh_cfg, pre_segments=pre)

        threading.Thread(target=_worker, name="wan3-" + task_id, daemon=True).start()
        self._send_task_json(200, {"id": task_id, "status": "running"}, "video")
        log_info("[CLI] %s | 已受理 | %s | %ss | %s | %s | 参考图 %d | 提示词 %d 字"
                 % (task_id, profile.get("label") or profile.get("key") or "wan-3.0",
                    dur, resolution, ratio, len(images), len(prompt)))

    def _handle_submit_tela(self, body, wf, policy, ratio, duration, prompt,
                            images, videos, audios, api_key):
        """Tela 本机 H3：立即返回本地 taskId，后台跑 tela render。"""
        cfg = wf.get("tela") or {}
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        exe = _tela_abs(cfg.get("exe"), base_dir)
        if not exe or not os.path.isfile(exe):
            self._send_json(400, {"error": "Tela 未安装或 exe 路径无效：%s"
                                           % (exe or "(未配置)")})
            return
        if videos or audios:
            log_info("[Tela] 参考视频/音频暂未接入，已忽略 %d 段视频 / %d 段音频"
                     % (len(videos or []), len(audios or [])))
        try:
            max_refs = int(cfg.get("max_refs") or 0)
        except (TypeError, ValueError):
            max_refs = 0
        try:
            min_refs = max(0, int(cfg.get("min_refs") or 0))
        except (TypeError, ValueError):
            min_refs = 0
        images = list(images or [])
        if max_refs > 0 and len(images) > max_refs:
            log_info("[Tela] 参考图 %d 张超过上限 %d，已截断" % (len(images), max_refs))
            images = images[:max_refs]
        if len(images) < min_refs:
            self._send_json(400, {"error": "Tela 至少需要 %d 张参考图，当前 %d 张"
                                           % (min_refs, len(images))})
            return
        resolution = body.get("resolution") or body.get("quality") or ""
        megapixels = body.get("megapixels")
        seed = body.get("seed")
        if seed not in (None, ""):
            try:
                seed = int(seed)
            except (TypeError, ValueError):
                seed = None
        else:
            seed = None
        if seed is None and cfg.get("seed") not in (None, "", 0, "0"):
            try:
                seed = int(cfg.get("seed"))
            except (TypeError, ValueError):
                seed = None
        task_id = "tela" + uuid.uuid4().hex
        root = LONGVIDEO_ROOT
        os.makedirs(root, exist_ok=True)
        work_dir = os.path.join(root, task_id)
        result_path = os.path.join(root, "results", task_id + ".mp4")
        job = {
            "status": "running", "stage": "preparing", "done": 0,
            "total": _tela_frames(cfg, duration),
            "started": time.time(), "workflow": wf.get("id") or wf.get("name"),
            "segments": [], "work_dir": work_dir, "result_path": result_path,
            "media_files": {}, "downloads": {}, "error": "", "result_url": "",
            "seed": seed,
            "params": {"ratio": ratio, "duration": duration,
                       "resolution": resolution, "megapixels": megapixels,
                       "refs": len(images)},
        }
        with _long_lock:
            _long_jobs[task_id] = job
            now = time.time()
            for key, value in list(_long_jobs.items()):
                if (value.get("status") != "running"
                        and now - (value.get("started") or now) > 6 * 3600):
                    _long_jobs.pop(key, None)

        def _worker():
            _run_tela_job(task_id, job, wf, ratio, duration, prompt, images,
                          resolution=resolution, megapixels=megapixels)

        threading.Thread(target=_worker, name="tela-" + task_id, daemon=True).start()
        self._send_task_json(200, {"id": task_id, "status": "running"}, "video")
        log_info("[Tela] %s | 已受理 | %ss | %s | 分辨率 %s | 参考图 %d | 提示词 %d 字"
                 % (task_id, duration, ratio, resolution or "默认",
                    len(images), len(prompt or "")))

    def _handle_long_video_query(self, task_id):
        """长视频任务状态：UPdream 沿用原有 GET 轮询"""
        with _long_lock:
            job = _long_jobs.get(task_id)
            if not job:
                # 代理重启后内存任务丢失：回读 state.json，已完成的仍可回传结果
                disk = _read_long_job_state(task_id)
                if disk:
                    result = disk.get("result_url") or ""
                    if (disk.get("status") == "succeeded" and result
                            and os.path.isfile(os.path.join(
                                LONGVIDEO_ROOT, "results", task_id + ".mp4"))):
                        self._send_task_json(
                            200, {"id": task_id, "status": "succeeded",
                                  "content": {"video_url": result}},
                            "video", envelope_status="succeeded")
                        return
                    msg = disk.get("error") or ""
                    if not msg:
                        msg = ("代理已重启，长视频任务中断，请重新提交"
                               if disk.get("status") == "running"
                               else "长视频生成失败")
                    self._send_task_json(
                        200, {"id": task_id, "status": "failed",
                              "error": {"message": msg}},
                        "video", envelope_status="failed")
                    return
                self._send_task_json(
                    200, {"id": task_id, "status": "failed",
                          "error": {"message": "长视频任务不存在或已过期"}},
                    "video", envelope_status="failed")
                return
            snap = {k: job.get(k) for k in ("status", "stage", "done", "total",
                                            "error", "result_url")}
        if snap["status"] == "succeeded":
            self._send_task_json(
                200, {"id": task_id, "status": "succeeded",
                      "content": {"video_url": snap["result_url"]}},
                "video", envelope_status="succeeded")
        elif snap["status"] == "failed":
            self._send_task_json(
                200, {"id": task_id, "status": "failed",
                      "error": {"message": snap["error"] or "长视频生成失败"}},
                "video", envelope_status="failed")
        else:
            self._send_task_json(
                200, {"id": task_id, "status": "running",
                      "progress": {"stage": snap["stage"],
                                   "done": snap["done"],
                                   "total": snap["total"]}},
                "video")

    def _serve_long_video_file(self, name):
        """本地成片回传：/files/longvideo/<taskid>.mp4，支持 Range"""
        name = os.path.basename(name or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]+\.mp4", name):
            self._send_json(404, {"error": "文件不存在"})
            return
        path = os.path.join(LONGVIDEO_ROOT, "results", name)
        if not os.path.isfile(path):
            self._send_json(404, {"error": "文件不存在或已过期"})
            return
        size = os.path.getsize(path)
        start, end, status = 0, max(0, size - 1), 200
        rng = self.headers.get("Range") or ""
        m = re.match(r"bytes=(\d*)-(\d*)", rng.strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
            if m.group(2):
                end = min(int(m.group(2)), size - 1)
            if 0 <= start <= end:
                status = 206
            else:
                start, end = 0, max(0, size - 1)
        length = end - start + 1 if size else 0
        try:
            self.send_response(status)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status == 206:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except OSError:
            pass

    def _handle_submit_comfyui(self, body, wf):
        """本地 ComfyUI 分支: 上传参考媒体 -> 套用同款工作流 -> 提交 /prompt"""
        _prompt0, _images0, _videos0, _audios0 = parse_seedance_content(body.get("content") or [])
        _mode = wf.get("name") or "本地视频"
        log_info("[Task] 收到本地视频请求 | %s | %ss | %s | 参考图 %d | 提示词 %d 字 | 正在检查 ComfyUI..."
                 % (_mode, body.get("duration", 5),
                    body.get("ratio") or body.get("aspect_ratio") or "16:9",
                    len(_images0), len(_prompt0)))
        wait_sec = int(get_settings().get("comfyui_wait", 60) or 60)
        ok, _url, err = comfy_wait_available(max_wait=wait_sec)
        if not ok:
            self._send_json(503, {"error": "本地 ComfyUI 不可用: %s" % err})
            return

        content = body.get("content") or []
        policy = get_output_policy()
        ratio = body.get("ratio") or body.get("aspect_ratio") or policy["default_ratio"]
        duration = body.get("duration", policy["default_duration"])
        resolution = body.get("resolution") or body.get("quality") or ""
        megapixels = body.get("megapixels")
        prompt, images, videos, audios = parse_seedance_content(content)
        if not images:
            self._send_json(400, {"error": "该工作流为参考生视频，必须至少提供 1 张参考图。"})
            return

        # 参数处理：本地视频同样在建工作流前按绑定流水线改标准层取值
        _proc = pipeline_process_request(
            str(ACTIVE_PORT), wf,
            {"prompt": prompt, "ratio": ratio, "duration": duration,
             "resolution": resolution, "megapixels": megapixels,
             "images": images, "videos": videos, "audios": audios},
            label="%s|%s" % (ACTIVE_PORT, wf.get("id")))
        if _proc:
            prompt = _proc["prompt"]
            ratio = _proc["ratio"] or ratio
            duration = _proc["duration"]
            resolution = _proc["resolution"]
            megapixels = _proc["megapixels"]
            images, videos, audios = _proc["images"], _proc["videos"], _proc["audios"]
            wf = pipeline_merge_transforms(wf, _proc["transforms"])

        mapping = wf.get("mapping", {})
        max_images = len(mapping.get("ref_image_nodes") or [])
        max_audios = len(mapping.get("ref_audio_nodes") or [])
        images = images[:max_images]

        audios = audios[:max_audios]

        # 提示词优化：本地独立开关与引擎，规则内容与 8000 云端共用
        raw_prompt = prompt
        media_cache = {}
        enhanced = False
        cache_hit = False
        cache_key = None
        seed_override = None
        enh_cfg = _port_enhancer_cfg("local")
        engine = (enh_cfg.get("llm") or "comfyui").strip().lower()
        if engine == "runninghub":
            merged = dict(_enhancer_cfg("cloud"))
            merged["rules_file"] = (enh_cfg.get("rules_file")
                                    or ENHANCER_DEFAULT_RULES["local"])
            merged["enabled"] = enh_cfg.get("enabled")
            merged.pop("backend", None)
            enh_cfg = merged
        elif not enh_cfg.get("comfyui_url") and get_settings().get("comfyui_url"):
            enh_cfg["comfyui_url"] = get_settings()["comfyui_url"]
        if enh_cfg.get("enabled"):
            cache_key = _prompt_cache_key("local", prompt, duration, ratio, enh_cfg,
                                          len(images), len(videos), len(audios))
            cached = prompt_cache_lookup(cache_key)
            if cached and cached.get("prompt"):
                prompt = _clean_video_prompt(cached["prompt"])
                seed_override = cached.get("seed")
                if not seed_override:
                    # 云端写入的条目没有 seed，本地首次命中时补一个并回写
                    seed_override = random.randint(1, 2 ** 50)
                    prompt_cache_store(cache_key, cached.get("raw") or raw_prompt,
                                       prompt, seed_override)
                enhanced = True
                cache_hit = True
                log_info("[Cache] 提示词缓存命中 | 跳过优化 | 原文 %d 字 | seed=%d"
                         % (len(raw_prompt), seed_override))
            else:
                log_debug("[Cache] 未命中，重新优化")
        if enh_cfg.get("enabled") and not cache_hit:
            try:
                new_prompt, enh_cache, enh_err = _enhance_prompt_guarded(
                    prompt, images, videos, audios, enh_cfg, "",
                    _download_media_bytes, logger=log_info,
                    duration=duration, ratio=ratio, logger_detail=log_debug)
                if enh_err:
                    log_error("[Enhancer] 提示词优化不可用，改用原文: %s" % enh_err)
                else:
                    if new_prompt:
                        new_prompt = _clean_video_prompt(new_prompt)
                    if new_prompt and new_prompt != prompt:
                        media_cache = enh_cache or {}
                        prompt = new_prompt
                        enhanced = True
                        seed_override = random.randint(1, 2 ** 50)
                        prompt_cache_store(cache_key, raw_prompt, new_prompt, seed_override)
                        log_info("[Cache] 已记录优化结果 | seed=%d" % seed_override)
            except Exception as e:
                log_info("[Enhancer] 优化异常，改用原文: %s" % e)
        elif not enh_cfg.get("enabled"):
            log_debug("[Enhancer] 未启用提示词优化，使用原文")

        # 未启用优化时没有缓存 seed；显式生成一次，保证真实构建与影子对照使用同一个种子
        if seed_override is None:
            seed_override = random.randint(1, 2 ** 50)

        def upload_media(media_url, prefix, default_ext):
            cached = media_cache.get(media_url)
            if cached:
                raw, mime = cached
            else:
                raw, mime, dl_err = _download_media_bytes(media_url)
                if dl_err:
                    return None, dl_err
            fname = "%s_%s.%s" % (prefix, uuid.uuid4().hex[:8], _guess_ext(mime, default_ext))
            return comfy_upload_bytes(raw, fname)

        image_names, audio_names = [], []
        for i, media_url in enumerate(images):
            name, up_err = upload_media(media_url, "updream_img_%d" % i, "png")
            if up_err:
                self._send_json(500, {"error": "参考图上传失败: %s" % up_err})
                return
            image_names.append(name)
        for i, media_url in enumerate(audios):
            name, up_err = upload_media(media_url, "updream_aud_%d" % i, "wav")
            if up_err:
                self._send_json(500, {"error": "参考音频上传失败: %s" % up_err})
                return
            audio_names.append(name)

        wf_file = wf.get("workflow_file", "")
        if not os.path.isabs(wf_file):
            wf_file = os.path.join(BASE_DIR, wf_file)
        try:
            with open(wf_file, "r", encoding="utf-8") as f:
                template = json.load(f)
        except Exception as e:
            self._send_json(500, {"error": "本地工作流模板读取失败: %s" % e})
            return

        final_wf = comfy_build_workflow(template, wf, prompt, image_names, audio_names,
                                        ratio, duration, megapixels, resolution,
                                        seed=seed_override)
        final_wf = pipeline_apply_comfy_workflow(
            str(ACTIVE_PORT), wf, template, prompt, image_names, audio_names,
            ratio, duration, megapixels, resolution, seed_override, final_wf,
            label="%s|%s" % (ACTIVE_PORT, wf.get("id")))
        _port_settings = _active_workflow_settings()
        final_wf = workflow_tuning.apply_tuning(
            final_wf, wf.get("id"), _workflow_tuning_settings(wf.get("id")))
        final_wf = comfy_apply_workflow_settings(final_wf, wf, _port_settings)
        if str(wf.get("id") or "") == "comfyui_local_h3_longforge":
            final_wf = comfy_apply_longforge_scene(
                final_wf, prompt, image_names, audio_names, _port_settings)
        ui_wf = comfy_load_ui_workflow(wf)
        if ui_wf:
            comfy_patch_ui_workflow(ui_wf, final_wf)
        task_id, err = comfy_submit_workflow(final_wf, extra_workflow=ui_wf)
        if err:
            self._send_json(500, {"error": err})
            return
        if ui_wf:
            saved = comfy_save_ui_workflow(task_id, ui_wf)
            if saved:
                log_info("[ComfyUI] UI 版工作流已保存: %s" % saved)

        plan = comfy_upscale_plan(resolution, wf) if _wf_type(wf) != "image" else None
        if plan:
            plan["frames"] = comfy_frames(duration)
            plan["fps"] = comfy_create_video_fps(final_wf)
            post_backend = _port_post_backend("upscale") or "local"
            _comfy_jobs[task_id] = {"stage": "gen", "prompt_id": task_id,
                                    "plan": plan, "post": post_backend,
                                    "started": time.time()}

        _comfy_task_ids.add(task_id)
        _task_backend[task_id] = "local"
        self._send_task_json(200, {"id": task_id, "status": "running"}, _wf_type(wf))
        ar, mp = comfy_resolution(ratio, megapixels, resolution)
        manual_mp = comfy_manual_megapixels(wf)
        if manual_mp is not None:
            mp = manual_mp
        log_info("[Task] %s | ComfyUI | %s | %.2fMP | %s | %.1fs | 图%d 音%d"
                 % (task_id,
                    "缓存命中" if cache_hit else ("分镜优化" if enhanced else "原文直出"),
                    mp, ar, comfy_frames(duration) / 24.0,
                    len(image_names), len(audio_names)))
        if plan:
            log_info("[Upscale] %s | 生成后自动超分 | %s %s (%s)"
                     % (task_id, _upscale_ui_label(plan["mode"]),
                        comfy_upscale_label(plan), plan["tier"]))

    @staticmethod
    def _comfy_view_url(host, item):
        q = {"filename": (item or {}).get("filename", ""), "type": (item or {}).get("type", "output")}
        if (item or {}).get("subfolder"):
            q["subfolder"] = item["subfolder"]
        return "http://%s/comfy/view?%s" % (host, urlencode(q))

    def _submit_cloud_upscale_of_local(self, item, job):
        """本地成片 -> 上传 RunningHub 提交超分；返回 (RH taskId, 错误)"""
        rh_key = self._extract_api_key() or _default_runninghub_key()
        if not rh_key:
            return None, "缺少 RunningHub Key"
        raw, rerr = comfy_output_bytes(item)
        if rerr:
            return None, rerr
        rh_base = get_settings().get("runninghub_url", "https://www.runninghub.cn")
        return rh_submit_upscale_bytes(raw, job.get("plan") or {}, rh_base, rh_key)

    def _poll_cloud_upscale_of_local(self, task_id, job):
        """轮询 RunningHub 超分结果；失败时退回阶段1成片"""
        rh_key = self._extract_api_key() or _default_runninghub_key()
        rh_base = get_settings().get("runninghub_url", "https://www.runninghub.cn")
        host = self.headers.get("Host") or ("127.0.0.1:%d" % self.server.server_address[1])
        gen_item = job.get("gen_item") or {}
        orig_url = self._comfy_view_url(host, gen_item) if gen_item.get("filename") else ""
        status, results, err = rh_query_task(rh_base, rh_key, job.get("rh_task") or "")
        if status in ("SUCCESS", "FAILED"):
            _comfy_jobs.pop(task_id, None)
            _comfy_task_ids.discard(task_id)
            url = self._extract_video_url(results) if status == "SUCCESS" else ""
            if url:
                self._send_task_json(200, {"id": task_id, "status": "succeeded",
                                           "content": {"video_url": url}}, "video")
                log_info("[Done]  %s | video ready (云端超分)" % task_id)
            elif orig_url:
                self._send_task_json(200, {"id": task_id, "status": "succeeded",
                                           "content": {"video_url": orig_url}}, "video")
                log_error("[Warn]  %s | 云端超分未产出视频，返回原片: %s"
                          % (task_id, err or "unknown"))
            else:
                self._send_task_json(200, {"id": task_id, "status": "failed",
                                           "error": {"message": err or "超分失败"}}, "video")
            return
        self._send_task_json(200, {"id": task_id, "status": "running"}, "video")

    def _handle_comfy_upscale_job(self, task_id, job):
        """两阶段任务：阶段1生成完成 -> 独立超分 -> 返回最终成片"""
        stage = job.get("stage") or "gen"
        if stage == "upscale_cloud":
            self._poll_cloud_upscale_of_local(task_id, job)
            return
        prompt_id = job.get("prompt_id") or task_id
        status, item, err = comfy_query_task(prompt_id)
        if stage == "gen":
            if status == "failed":
                _comfy_jobs.pop(task_id, None)
                _comfy_task_ids.discard(task_id)
                self._send_task_json(200, {"id": task_id, "status": "failed",
                                           "error": {"message": err or "生成失败"}}, "video")
                log_error("[Fail]  %s | %s" % (task_id, err or "unknown"))
                return
            if status != "success":
                self._send_task_json(200, {"id": task_id, "status": "running"}, "video")
                return
            if (job.get("post") or "") == "cloud":
                rh_task, rerr = self._submit_cloud_upscale_of_local(item, job)
                if rh_task:
                    job.update({"stage": "upscale_cloud", "rh_task": rh_task, "gen_item": item})
                    log_info("[Upscale] %s -> %s | 端口选择云端超分，已提交 RunningHub"
                             % (task_id, rh_task))
                    self._send_task_json(200, {"id": task_id, "status": "running"}, "video")
                    return
                log_error("[Warn]  %s | 云端超分不可用，回退本地超分: %s"
                          % (task_id, rerr or "unknown"))
            name, up_err = comfy_upscale_stage_video(item)
            if not up_err:
                up_wf, up_err = comfy_build_upscale_workflow(name, job.get("plan") or {})
            if not up_err:
                up_id, up_err = comfy_submit_workflow(up_wf)
            if up_err:
                # 超分不可用时退回阶段1成片，避免白跑生成
                host = self.headers.get("Host") or ("127.0.0.1:%d" % self.server.server_address[1])
                _comfy_jobs.pop(task_id, None)
                _comfy_task_ids.discard(task_id)
                self._send_task_json(
                    200, {"id": task_id, "status": "succeeded",
                          "content": {"video_url": self._comfy_view_url(host, item)}},
                    "video")
                log_error("[Warn]  %s | 超分失败，返回原片: %s" % (task_id, up_err))
                return
            _comfy_task_ids.add(up_id)
            job.update({"stage": "upscale", "prompt_id": up_id, "gen_item": item})
            plan = job.get("plan") or {}
            log_info("[Upscale] %s -> %s | %s %s (%s) 已提交"
                     % (task_id, up_id, _upscale_ui_label(plan.get("mode")),
                        comfy_upscale_label(plan), plan.get("tier")))
            self._send_task_json(200, {"id": task_id, "status": "running"}, "video")
            return

        # stage == upscale
        if status == "success":
            host = self.headers.get("Host") or ("127.0.0.1:%d" % self.server.server_address[1])
            media_url = self._comfy_view_url(host, item)
            _comfy_jobs.pop(task_id, None)
            _comfy_task_ids.discard(task_id)
            _comfy_task_ids.discard(prompt_id)
            self._send_task_json(
                200, {"id": task_id, "status": "succeeded",
                      "content": {"video_url": media_url}}, "video")
            log_info("[Done]  %s | video ready (超分)" % task_id)
        elif status == "failed":
            gen_item = job.get("gen_item") or {}
            host = self.headers.get("Host") or ("127.0.0.1:%d" % self.server.server_address[1])
            _comfy_jobs.pop(task_id, None)
            _comfy_task_ids.discard(task_id)
            _comfy_task_ids.discard(prompt_id)
            if gen_item.get("filename"):
                self._send_task_json(
                    200, {"id": task_id, "status": "succeeded",
                          "content": {"video_url": self._comfy_view_url(host, gen_item)}},
                    "video")
                log_error("[Warn]  %s | 超分失败，返回原片: %s" % (task_id, err or "unknown"))
            else:
                self._send_task_json(
                    200, {"id": task_id, "status": "failed",
                          "error": {"message": err or "超分失败"}}, "video")
                log_error("[Fail]  %s | %s" % (task_id, err or "unknown"))
        else:
            self._send_task_json(200, {"id": task_id, "status": "running"}, "video")

    def _handle_comfy_query(self, task_id):
        job = _comfy_jobs.get(task_id)
        if job:
            self._handle_comfy_upscale_job(task_id, job)
            return
        wf = get_active_workflow() or {}
        is_image = _wf_type(wf) == "image"
        if is_image:
            status, item, err = comfy_query_image(task_id)
        else:
            status, item, err = comfy_query_task(task_id)
        if status == "success":
            host = self.headers.get("Host") or ("127.0.0.1:%d" % self.server.server_address[1])
            q = {"filename": item.get("filename", ""), "type": item.get("type", "output")}
            if item.get("subfolder"):
                q["subfolder"] = item["subfolder"]
            media_url = "http://%s/comfy/view?%s" % (host, urlencode(q))
            _comfy_task_ids.discard(task_id)
            _task_backend.pop(task_id, None)
            if is_image:
                self._send_task_json(
                    200, {"id": task_id, "status": "succeeded",
                          "content": {"image_url": media_url}}, "image")
                log_info("[Done]  %s | image ready (ComfyUI)" % task_id)
            else:
                self._send_task_json(
                    200, {"id": task_id, "status": "succeeded",
                          "content": {"video_url": media_url}}, "video")
                log_info("[Done]  %s | video ready (ComfyUI)" % task_id)
        elif status == "failed":
            _comfy_task_ids.discard(task_id)
            _task_backend.pop(task_id, None)
            self._send_task_json(
                200, {"id": task_id, "status": "failed",
                      "error": {"message": err or "生成失败"}},
                "image" if is_image else "video")
            log_error("[Fail]  %s | %s" % (task_id, err or "unknown"))
        else:
            self._send_task_json(200, {"id": task_id, "status": "running"},
                                 "image" if is_image else "video")

    def _handle_comfy_view(self):
        """把 ComfyUI 的 /view 结果经本代理转发，UPdream 只看到一个同源地址"""
        qs = parse_qs(urlparse(self.path).query)
        filename = (qs.get("filename") or [""])[0]
        if not filename:
            self._send_json(400, {"error": "缺少 filename"})
            return
        params = {"filename": filename, "type": (qs.get("type") or ["output"])[0]}
        if qs.get("subfolder"):
            params["subfolder"] = qs["subfolder"][0]
        try:
            r = httpx.get(comfy_base_url() + "/view?" + urlencode(params), timeout=300)
        except Exception as e:
            self._send_json(502, {"error": "从 ComfyUI 取视频失败: %s" % e})
            return
        if r.status_code >= 400:
            self._send_json(r.status_code, {"error": "ComfyUI 返回 HTTP %s" % r.status_code})
            return
        body = r.content
        self.send_response(200)
        self.send_header("Content-Type", r.headers.get("content-type", "video/mp4"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_openai_images_comfyui(self, body, wf):
        """本地图片：p-h3-image / Qwen 2.1；有参考图走图片编辑，只有提示词走文生图"""
        wait_sec = int(get_settings().get("comfyui_wait", 60) or 60)
        ok, _url, err = comfy_wait_available(max_wait=wait_sec)
        if not ok:
            self._send_json(503, {"error": "本地 ComfyUI 不可用: %s" % err})
            return

        def _str(val, default=""):
            return val if isinstance(val, str) else default

        prompt = _str(body.get("prompt", "")).strip()
        size = _str(body.get("size", "1024x1024"))
        quality = _str(body.get("quality", ""))
        resolution = _str(body.get("resolution", ""))

        # 参数处理：本地图片只改提示词与分辨率，转换方式稍后并入变体映射
        _proc = pipeline_process_request(
            str(ACTIVE_PORT), wf,
            {"prompt": prompt, "ratio": "", "resolution": resolution,
             "images": [], "videos": [], "audios": []},
            label="%s|%s" % (ACTIVE_PORT, wf.get("id")))
        if _proc:
            prompt = _proc["prompt"]
            resolution = _proc["resolution"] or resolution
        if not prompt:
            self._send_json(400, {"error": "缺少 prompt"})
            return

        # 参考图：JSON URL / multipart 二进制
        items = []
        img_field = body.get("image") or body.get("images") or body.get("input_image")
        if isinstance(img_field, str):
            img_field = [img_field]
        if isinstance(img_field, list):
            for it in img_field:
                if isinstance(it, str) and it:
                    items.append((it, None, None))
                elif isinstance(it, dict):
                    iu = it.get("image_url")
                    url = iu.get("url") if isinstance(iu, dict) else (iu if isinstance(iu, str) else it.get("url"))
                    if url:
                        items.append((url, None, None))
        for (fname, raw, mime) in (body.get("__images__") or []):
            items.append((None, raw, mime))
        items = items[:9]

        image_mode = (_global_config["settings"].get("local_image_mode") or "standard").strip().lower()
        # 端口已绑定本地工作流时以端口绑定为准，避免全局图片模式把工作流换掉
        port_bound_local = False
        for _p in (_global_config.get("ports") or []):
            if str(_p.get("id")) == str(ACTIVE_PORT):
                port_bound_local = bool(((_p.get("default_workflow") or {}).get("local") or "").strip())
                break
        mode_wf_id = None if port_bound_local else {
            "qwen": "comfyui_local_qwen_image21",
        }.get(image_mode)
        if mode_wf_id:
            mwf = next((w for w in _global_config["workflows"]
                        if w.get("id") == mode_wf_id), None)
            if mwf:
                wf = mwf
        mode = "edit" if items else "t2i"
        # 变体合并 + 端口中间层映射覆盖（优先于工作流变体自带的默认映射）
        variant = adapters.local_image_variant(wf, mode, _port_mapping_override())
        # 单变体端口的能力限制：编辑端口必须带图，文生图端口拒绝参考图
        if wf.get("require_images") and not items:
            self._send_json(400, {"error": "该端口只支持图片编辑，请携带参考图"})
            return
        if wf.get("allow_images") is False and items:
            self._send_json(400, {"error": "该端口只支持文生图，请移除参考图"})
            return
        if image_mode == "fast" and variant.get("workflow_file_fast"):
            variant = dict(variant)
            variant["workflow_file"] = variant["workflow_file_fast"]
        mapping = variant.get("mapping") or {}
        if _proc and _proc.get("transforms"):
            mapping = dict(mapping)
            mapping["transforms"] = {**(mapping.get("transforms") or {}),
                                     **_proc["transforms"]}
            variant = dict(variant)
            variant["mapping"] = mapping
        max_images = int(variant.get("max_images") or len(mapping.get("ref_image_nodes") or []) or 9)
        items = items[:max_images]

        mode_label = (wf.get("name") or wf.get("id") or "本地工作流") if port_bound_local else {
            "qwen": "Qwen Image 2.1 Turbo 8 步",
            "fast": "快速 6 步",
        }.get(image_mode, "标准 8 步")
        log_info("[Task] 收到本地图片请求 | %s | %s | %d 张参考图 | 提示词 %d 字"
                 % ("图片编辑" if items else "文生图", mode_label,
                    len(items), len(prompt)))

        # 上传参考图；编辑模式用第一张图的真实比例（输出尺寸跟随源图）
        ratio = image_ratio_from_size(size)
        image_names = []
        enh_images = []
        inline_media = {}
        image_digests = []
        for i, (url, raw, mime) in enumerate(items):
            if url:
                raw, mime, dl_err = _download_media_bytes(url)
                if dl_err:
                    self._send_json(500, {"error": "参考图下载失败: %s" % dl_err})
                    return
            if i == 0:
                auto_ratio = image_ratio_from_bytes(raw)
                if auto_ratio:
                    ratio = auto_ratio
            # 优化模型与出图共用参考图：URL 直接给，multipart 用 inline:// 交给下载器
            if url:
                enh_images.append(url)
            else:
                inline_key = "inline://%d" % i
                inline_media[inline_key] = (raw, mime or "image/png")
                enh_images.append(inline_key)
            image_digests.append(hashlib.sha256(raw).hexdigest()[:16])
            fname = "updream_img_%d_%s.%s" % (i, uuid.uuid4().hex[:8], _guess_ext(mime, "png"))
            name, up_err = comfy_upload_bytes(raw, fname)
            if up_err:
                self._send_json(500, {"error": "参考图上传失败: %s" % up_err})
                return
            image_names.append(name)

        # 图片提示词优化：与 8002 共用 settings.prompt_enhancer_image 与所选模板。
        # 参考图无论 URL 还是 multipart 都作为多模态输入送进优化模型。
        enh_cfg = _port_enhancer_cfg("image")
        if enh_cfg.get("enabled") and prompt.strip():
            cache_key = _prompt_cache_key("image", prompt, None, ratio, enh_cfg,
                                          len(enh_images), 0, 0,
                                          ",".join(image_digests))

            def _enh_download(u, _inline=inline_media):
                if u in _inline:
                    raw, mime = _inline[u]
                    return raw, mime, None
                return _download_media_bytes(u)

            cached = prompt_cache_lookup(cache_key)
            if cached and cached.get("prompt"):
                prompt = _clean_image_prompt(cached["prompt"])
                log_info("[Cache] 图片提示词缓存命中 | 跳过优化 | 原文 %d 字"
                         % len(cached.get("raw") or ""))
            else:
                try:
                    raw_prompt = prompt
                    new_prompt, _enh_media, enh_err = _enhance_prompt_guarded(
                        prompt, enh_images, [], [], enh_cfg, "",
                        _enh_download, logger=log_info,
                        duration=None, ratio=ratio, logger_detail=log_debug)
                    if new_prompt:
                        new_prompt = _clean_image_prompt(new_prompt)
                    if enh_err:
                        log_error("[Enhancer] 图片提示词优化不可用，改用原文: %s" % enh_err)
                    elif new_prompt and new_prompt.strip() and new_prompt.strip() != raw_prompt:
                        prompt = new_prompt.strip()
                        prompt_cache_store(cache_key, raw_prompt, prompt)
                        log_info("[Enhancer] 图片提示词优化完成 | %d 字 -> %d 字"
                                 % (len(raw_prompt), len(prompt)))
                except Exception as e:
                    log_error("[Enhancer] 图片提示词优化异常，改用原文: %s" % e)

        mp_max = float(variant.get("max_megapixels", 8.0) or 8.0)
        default_mp = float(variant.get("default_megapixels", 4.0) or 4.0)
        mp_transform = _mapping_transform(mapping, "megapixels")
        if mp_transform == "size_mp":
            # 转换插件：尺寸 -> 像素（优先使用请求里的 size）
            by_size = size_to_megapixels(size)
            megapixels = min(by_size if by_size is not None else default_mp, mp_max)
        elif mp_transform == "res_mp":
            # 转换插件：分辨率/质量档位 -> 像素（忽略 size）
            megapixels = min(image_megapixels(quality, resolution, "", default_mp), mp_max)
        else:
            megapixels = min(image_megapixels(quality, resolution, size, default_mp), mp_max)

        # 官方提示词格式：仅 p-h3-image 编辑用多模态 upsampler 模板，文生图用 Aspect ratio + Request。
        # Qwen 2.1 / Qwen 2511 / FLUX.3 的文本编码节点直接吃自然语言 + 参考图槽位，不能套 <|im_start|> 模板。
        text = prompt
        if mode == "edit" and image_mode in ("standard", "fast"):
            if not re.match(r"\s*(<\|im_start\|>|Edit <Picture)", text):
                blocks = "".join(
                    "<Picture %d>: <|vision_start|><|image_pad|><|vision_end|>" % i
                    for i in range(1, len(image_names) + 1)
                )
                text = ("<|im_start|>user\n%sEdit <Picture 1>. %s<|im_end|>\n"
                        "<|im_start|>assistant\n<think>\n" % (blocks, prompt))
        elif mode == "t2i" and variant.get("prompt_wrap", True) and not re.match(r"\s*(Aspect ratio:|Request:)", text):
            text = "Aspect ratio: %s\nRequest: %s" % (ratio, prompt)

        wf_file = variant.get("workflow_file", "")
        if not os.path.isabs(wf_file):
            wf_file = os.path.join(BASE_DIR, wf_file)
        try:
            with open(wf_file, "r", encoding="utf-8") as f:
                template = json.load(f)
        except Exception as e:
            self._send_json(500, {"error": "本地图片工作流模板读取失败: %s" % e})
            return

        final_wf = comfy_build_workflow(template, variant, text, image_names, [],
                                        ratio, None, megapixels, "")
        final_wf = workflow_tuning.apply_tuning(
            final_wf, variant.get("id"), _workflow_tuning_settings(variant.get("id")))
        count = image_request_count(body)
        if count > 1:
            log_info("[Task] 生成数量 %d：本地 ComfyUI 串行执行 %d 次" % (count, count))

        def _generate_one(index):
            wf_one = final_wf
            if count > 1:
                wf_one = json.loads(json.dumps(final_wf))
                seed_val = image_seed_for(body, index, mapping)
                seed_node = str(mapping.get("seed_node") or "")
                if seed_val is not None and seed_node and seed_node in wf_one:
                    wf_one[seed_node].setdefault("inputs", {})[
                        mapping.get("seed_field", "noise_seed")] = seed_val
            # 代理已改写提示词时关掉工作流内置扩写，避免二次扩写（省一次 9B 模型调用）
            task_id, err = comfy_submit_workflow(wf_one)
            if err:
                return None, err
            _comfy_task_ids.add(task_id)
            log_info("[Task] %s | ComfyUI 图片 | %s | %s | %.1fMP | 图%d"
                     % (task_id, "图片编辑" if image_names else "文生图",
                        ratio, megapixels, len(image_names)))
            start = time.time()
            while time.time() - start < IMAGE_SYNC_TIMEOUT:
                elapsed = time.time() - start
                status, image, err_msg = comfy_query_image(task_id)
                if status == "success":
                    host = self.headers.get("Host") or (
                        "127.0.0.1:%d" % self.server.server_address[1])
                    q = {"filename": image.get("filename", ""),
                         "type": image.get("type", "output")}
                    if image.get("subfolder"):
                        q["subfolder"] = image["subfolder"]
                    _comfy_task_ids.discard(task_id)
                    log_info("[Done]  %s | image ready (%.0fs)" % (task_id, elapsed))
                    return "http://%s/comfy/view?%s" % (host, urlencode(q)), None
                if status == "failed":
                    _comfy_task_ids.discard(task_id)
                    log_error("[Fail]  %s | %s" % (task_id, err_msg or "unknown"))
                    return None, err_msg or "生成失败"
                time.sleep(2 if elapsed < 60 else 5)
            log_error("[Timeout] %s | 等待 %ds 仍未完成；ComfyUI 侧任务可能仍在跑"
                      % (task_id, IMAGE_SYNC_TIMEOUT))
            return None, "任务超时 (%ds)" % IMAGE_SYNC_TIMEOUT

        urls, batch_err = run_image_batch(count, _generate_one)
        if batch_err:
            self._send_task_json(500, {"error": batch_err}, "image",
                                 envelope_status="failed")
            return
        self._send_task_json(
            200, {"created": int(time.time()),
                  "data": [{"url": url} for url in urls]},
            "image", envelope_status="succeeded")
        log_info("[Done]  本地图片 %d/%d 张已返回" % (len(urls), count))

    def _handle_openai_images(self):
        """OpenAI Images API 协议: POST /images/generations 或 /images/edits (同步)"""
        ctype = self.headers.get("Content-Type", "")
        body = self._read_body()
        log_debug("openai_images content-type=%s, body_type=%s" % (ctype, type(body).__name__))
        if not isinstance(body, dict):
            self._send_json(400, {"error": "请求体格式错误 (需要 JSON 或 multipart)"})
            return
        wf = self._resolve_runtime_workflow("image")
        if not wf:
            return
        if wf.get("backend") == "comfyui":
            self._handle_openai_images_comfyui(body, wf)
            return
        api_key = self._extract_api_key() or _default_runninghub_key()
        if not api_key:
            self._send_json(401, {"error": "需要 RunningHub API Key"})
            return

        # 提取文本参数
        def _str(val, default=""):
            return val if isinstance(val, str) else default

        prompt = _str(body.get("prompt", ""))
        size = _str(body.get("size", "1024x1024"))
        quality = _str(body.get("quality", ""))
        log_debug("openai_images prompt=%r size=%r quality=%r resolution=%r"
                  % (prompt[:50], size, quality, _str(body.get("resolution", ""))))

        # 提取参考图: multipart 二进制 + JSON URL
        binary_images = list(body.get("__images__", []) or [])
        images = []
        img_field = body.get("image") or body.get("images") or body.get("input_image")
        if img_field:
            if isinstance(img_field, str):
                images = [img_field]
            elif isinstance(img_field, list):
                for it in img_field:
                    if isinstance(it, str):
                        images.append(it)
                    elif isinstance(it, dict):
                        iu = it.get("image_url")
                        url = iu.get("url") if isinstance(iu, dict) else (iu if isinstance(iu, str) else it.get("url"))
                        if url:
                            images.append(url)
        log_debug("openai_images url_images=%d binary_images=%d" % (len(images), len(binary_images)))

        # size -> aspectRatio (吸附到 GPT-Image-2 允许的标准比例)
        ALLOWED_RATIOS = ["3:2", "1:1", "2:3", "5:4", "4:5", "16:9", "9:16",
                          "21:9", "3:4", "4:3", "9:21", "1:2", "2:1", "1:3", "3:1"]
        ratio = "1:1"
        if ":" in size and size.split(":")[0].isdigit():
            # 已经是 "W:H" 格式, 检查是否在允许列表
            r = size.strip()
            if r in ALLOWED_RATIOS:
                ratio = r
            else:
                try:
                    rw, rh = r.split(":")
                    target = int(rw) / int(rh)
                    ratio = min(ALLOWED_RATIOS, key=lambda x: abs(int(x.split(":")[0]) / int(x.split(":")[1]) - target))
                except Exception:
                    ratio = "1:1"
        elif "x" in size.lower():
            try:
                w, h = size.lower().split("x")
                target = int(w) / int(h)
                ratio = min(ALLOWED_RATIOS, key=lambda x: abs(int(x.split(":")[0]) / int(x.split(":")[1]) - target))
            except Exception:
                ratio = "1:1"

        # resolution / size / quality -> 1k/2k/4k（UPdream 的 4K 只体现在 size 上）
        resolution = image_resolution_from_request(
            _str(body.get("resolution", "")), quality, size)

        # 参数处理：图片端口按绑定流水线处理提示词 / 参考图 / 转换方式
        _proc = pipeline_process_request(
            str(ACTIVE_PORT), wf,
            {"prompt": prompt, "ratio": ratio, "resolution": resolution,
             "images": images, "videos": [], "audios": []},
            label="%s|%s" % (ACTIVE_PORT, wf.get("id")))
        if _proc:
            prompt = _proc["prompt"]
            resolution = _proc["resolution"] or resolution
            images = _proc["images"]
            wf = pipeline_merge_transforms(wf, _proc["transforms"])

        # 图片提示词优化：与 8004 共用 settings.prompt_enhancer_image 与 prompt_rules_image.md。
        # 仅 URL 参考图可作多模态输入；失败不阻断出图，回退原文。
        enh_cfg = _port_enhancer_cfg("image")
        if enh_cfg.get("enabled") and prompt.strip():
            ref_urls = [u for u in images if isinstance(u, str)
                        and u.startswith(("http://", "https://"))]
            cache_key = _prompt_cache_key("image", prompt, None, ratio, enh_cfg,
                                          len(ref_urls), 0, 0,
                                          ",".join(hashlib.sha256(u.encode("utf-8")).hexdigest()[:16]
                                                   for u in ref_urls))
            cached = prompt_cache_lookup(cache_key)
            if cached and cached.get("prompt"):
                prompt = _clean_image_prompt(cached["prompt"])
                log_info("[Cache] 图片提示词缓存命中 | 跳过优化 | 原文 %d 字"
                         % len(cached.get("raw") or ""))
            else:
                try:
                    raw_prompt = prompt
                    new_prompt, _enh_media, enh_err = _enhance_prompt_guarded(
                        prompt, ref_urls, [], [], enh_cfg, api_key,
                        _download_media_bytes, logger=log_info,
                        duration=None, ratio=ratio, logger_detail=log_debug)
                    if new_prompt:
                        new_prompt = _clean_image_prompt(new_prompt)
                    if enh_err:
                        log_error("[Enhancer] 图片提示词优化不可用，改用原文: %s" % enh_err)
                    elif new_prompt and new_prompt.strip() and new_prompt.strip() != raw_prompt:
                        prompt = new_prompt.strip()
                        prompt_cache_store(cache_key, raw_prompt, prompt)
                        log_info("[Enhancer] 图片提示词优化完成 | %d 字 -> %d 字"
                                 % (len(raw_prompt), len(prompt)))
                except Exception as e:
                    log_error("[Enhancer] 图片提示词优化异常，改用原文: %s" % e)

        settings = get_settings()
        mapping = wf.get("mapping", {})
        rh_base = settings.get("runninghub_url", "https://www.runninghub.cn")
        workflow_id = wf.get("workflow_id", "")
        instance_type = wf.get("instance_type", "default")

        node_info_list = rh_build_node_info_list(
            mapping, prompt, images, [], [], ratio, None, None, resolution)

        # 上传媒体 (URL 图片 -> RunningHub 存储)
        for node in node_info_list:
            if node["fieldName"] in ("image", "video", "audio"):
                url = node["fieldValue"]
                if not url or url == "None":
                    continue
                file_name, err = rh_upload_media(rh_base, api_key, url)
                if err:
                    self._send_json(500, {"error": err})
                    return
                node["fieldValue"] = file_name

        # 上传二进制图片 (multipart) -> RunningHub 存储
        ref_nodes = mapping.get("ref_image_nodes", [])
        used_count = len(images)
        for i, (fname, img_bytes, img_mime) in enumerate(binary_images):
            if used_count + i >= len(ref_nodes):
                break
            file_name, err = rh_upload_bytes(rh_base, api_key, img_bytes, fname, img_mime)
            if err:
                self._send_json(500, {"error": "上传参考图失败: %s" % err})
                return
            node_info_list.append({"nodeId": ref_nodes[used_count + i], "fieldName": "image", "fieldValue": file_name})

        count = image_request_count(body)
        if count > 1:
            log_info("[Task] 生成数量 %d：RunningHub 串行执行 %d 次" % (count, count))

        def _generate_one(index):
            nodes = json.loads(json.dumps(node_info_list))
            seed_val = image_seed_for(body, index, mapping)
            seed_node = str(mapping.get("seed_node") or "")
            if seed_val is not None and seed_node:
                field = mapping.get("seed_field") or "noise_seed"
                found = False
                for node in nodes:
                    if str(node.get("nodeId")) == seed_node:
                        node["fieldName"] = field
                        node["fieldValue"] = seed_val
                        found = True
                        break
                if not found:
                    nodes.append({"nodeId": seed_node, "fieldName": field,
                                  "fieldValue": seed_val})
            task_id, err = rh_submit_workflow(rh_base, api_key, workflow_id, nodes,
                                              instance_type,
                                              wf.get("endpoint_type", "workflow"))
            if err:
                return None, err
            log_info("[Task] %s | image | %s | %s | instance=%s"
                     % (task_id, resolution, ratio, instance_type))
            # 同步轮询 (最多 300 秒, GPT-Image-2 图生图较慢)
            start = time.time()
            while time.time() - start < IMAGE_SYNC_TIMEOUT:
                elapsed = time.time() - start
                status, results, err_msg = rh_query_task(rh_base, api_key, task_id)
                if status == "SUCCESS":
                    image_url = self._extract_image_url(results)
                    if image_url:
                        log_info("[Done]  %s | image ready (%.0fs)" % (task_id, elapsed))
                        return image_url, None
                    log_error("[Warn] %s | 任务成功但未解析出图片 URL: %s"
                              % (task_id, str(results)[:200]))
                    return None, "任务成功但未返回图片结果"
                if status == "FAILED":
                    log_error("[Fail]  %s | %s" % (task_id, err_msg or "unknown"))
                    return None, err_msg or "生成失败"
                # 前 60 秒每 2 秒查一次, 之后每 5 秒查一次
                time.sleep(2 if elapsed < 60 else 5)
            log_error("[Timeout] %s | 等待 %ds 仍未完成；RunningHub 侧任务可能仍在跑"
                      % (task_id, IMAGE_SYNC_TIMEOUT))
            return None, "任务超时 (%ds)" % IMAGE_SYNC_TIMEOUT

        urls, batch_err = run_image_batch(count, _generate_one)
        if batch_err:
            self._send_task_json(500, {"error": batch_err}, "image",
                                 envelope_status="failed")
            return
        self._send_task_json(
            200, {"created": int(time.time()),
                  "data": [{"url": url} for url in urls]},
            "image", envelope_status="succeeded")
        log_info("[Done]  RunningHub 图片 %d/%d 张已返回" % (len(urls), count))

    def _handle_query(self, task_id):
        if task_id in _long_jobs or task_id.startswith(("lv", "w3", "tela")):
            self._handle_long_video_query(task_id)
            return
        wf = get_active_workflow()
        hinted = _task_backend.get(task_id)
        if hinted == "local" or (hinted is None and (
                task_id in _comfy_task_ids or (
                    not task_id.isdigit() and (wf or {}).get("backend") == "comfyui"))):
            self._handle_comfy_query(task_id)
            return
        if not wf:
            self._send_json(500, {"error": "未配置任何工作流"})
            return
        api_key = self._extract_api_key() or _default_runninghub_key()
        if not api_key:
            self._send_json(401, {"error": "需要 RunningHub API Key"})
            return
        settings = get_settings()
        rh_base = settings.get("runninghub_url", "https://www.runninghub.cn")
        job = _cloud_jobs.get(task_id)
        if job and job.get("stage") == "upscale_local":
            self._poll_local_upscale_of_cloud(task_id, job)
            return
        poll_id = task_id
        if job and job.get("stage") == "upscale" and job.get("upscale_task"):
            poll_id = job["upscale_task"]
        status, results, err_msg = rh_query_task(rh_base, api_key, poll_id)
        wf_type = wf.get("type", "video")
        if status == "SUCCESS":
            if wf_type == "image":
                image_url = self._extract_image_url(results)
                if not image_url:
                    self._send_task_json(
                        500, {"error": "任务成功但未返回图片结果", "raw_results": results},
                        "image", raw=results, envelope_status="failed")
                    return
                self._send_task_json(
                    200, {"id": task_id, "status": "succeeded",
                          "content": {"image_url": image_url}},
                    "image", envelope_status="succeeded")
                _task_backend.pop(task_id, None)
                log_info("[Done]  %s | image ready" % task_id)
            else:
                video_url = self._extract_video_url(results)
                if not video_url:
                    if job and job.get("stage") == "upscale" and job.get("gen_url"):
                        _cloud_jobs.pop(task_id, None)
                        _task_backend.pop(task_id, None)
                        self._send_task_json(
                            200, {"id": task_id, "status": "succeeded",
                                  "content": {"video_url": job["gen_url"]}},
                            "video", envelope_status="succeeded")
                        log_error("[Warn]  %s | 超分结果无视频，返回原片" % task_id)
                        return
                    self._send_task_json(
                        500, {"error": "任务成功但未返回视频结果", "raw_results": results},
                        "video", raw=results, envelope_status="failed")
                    return
                if job and job.get("stage") == "gen" and (job.get("post") or "") == "local":
                    # 端口选择本地超分：下载云端成片 -> 交给本地 ComfyUI 超分/插帧
                    job["gen_url"] = video_url
                    up_id, up_err = self._submit_local_upscale_of_cloud(job)
                    if up_err:
                        _cloud_jobs.pop(task_id, None)
                        _task_backend.pop(task_id, None)
                        self._send_task_json(
                            200, {"id": task_id, "status": "succeeded",
                                  "content": {"video_url": video_url}},
                            "video", envelope_status="succeeded")
                        log_error("[Warn]  %s | 本地超分不可用，返回原片: %s" % (task_id, up_err))
                        return
                    job.update({"stage": "upscale_local", "comfy_id": up_id})
                    log_info("[Upscale] %s -> %s | 云端成片转本地超分，已提交 ComfyUI"
                             % (task_id, up_id))
                    self._send_task_json(200, {"id": task_id, "status": "running"}, "video")
                    return
                if job and job.get("stage") == "gen":
                    up_id, up_err = self._cloud_submit_upscale(job, video_url, rh_base, api_key)
                    if up_err:
                        _cloud_jobs.pop(task_id, None)
                        _task_backend.pop(task_id, None)
                        self._send_task_json(
                            200, {"id": task_id, "status": "succeeded",
                                  "content": {"video_url": video_url}},
                            "video", envelope_status="succeeded")
                        log_error("[Warn]  %s | 云端超分失败，返回原片: %s" % (task_id, up_err))
                        return
                    job.update({"stage": "upscale", "upscale_task": up_id,
                                "gen_url": video_url})
                    plan = job.get("plan") or {}
                    log_info("[Upscale] %s -> %s | %s %s (%s) 已提交"
                             % (task_id, up_id, _upscale_ui_label(plan.get("mode")),
                                comfy_upscale_label(plan), plan.get("tier")))
                    self._send_task_json(200, {"id": task_id, "status": "running"}, "video")
                    return
                if job and job.get("stage") == "upscale":
                    _cloud_jobs.pop(task_id, None)
                    log_info("[Done]  %s | video ready (云端超分)" % task_id)
                else:
                    log_info("[Done]  %s | video ready" % task_id)
                self._send_task_json(
                    200, {"id": task_id, "status": "succeeded",
                          "content": {"video_url": video_url}},
                    "video", envelope_status="succeeded")
                _task_backend.pop(task_id, None)
        elif status == "FAILED":
            gen_url = (job or {}).get("gen_url")
            if job and job.get("stage") == "upscale" and gen_url:
                _cloud_jobs.pop(task_id, None)
                _task_backend.pop(task_id, None)
                self._send_task_json(
                    200, {"id": task_id, "status": "succeeded",
                          "content": {"video_url": gen_url}},
                    "video", envelope_status="succeeded")
                log_error("[Warn]  %s | 云端超分失败，返回原片: %s" % (task_id, err_msg or "unknown"))
                return
            _cloud_jobs.pop(task_id, None)
            _task_backend.pop(task_id, None)
            self._send_task_json(
                200, {"id": task_id, "status": "failed",
                      "error": {"message": err_msg or "生成失败"}},
                "video", envelope_status="failed")
            log_error("[Fail]  %s | %s" % (task_id, err_msg or "unknown"))
        else:
            self._send_task_json(200, {"id": task_id, "status": "running"}, wf_type)

    def _cloud_submit_upscale(self, job, video_url, rh_base, api_key):
        """阶段1成片 -> 上传 RunningHub -> 提交对应超分工作流；返回 (新 taskId, 错误)"""
        cfg = cloud_upscale_config()
        plan = job.get("plan") or {}
        key = cloud_upscale_variant_key(plan)
        if not key:
            return None, "未识别超分方案"
        workflow_id = cfg["workflow_ids"].get(key)
        if _is_placeholder(workflow_id):
            return None, "云端超分工作流未配置（%s）" % CLOUD_UPSCALE_VARIANT_LABELS.get(key, key)
        file_name, err = rh_upload_media(rh_base, api_key, video_url)
        if err:
            return None, "阶段1成片上传失败: %s" % err
        node_info = cloud_upscale_node_info(key, plan, file_name)
        if cfg["endpoint_type"] == "ai-app":
            node_info = rh_filter_node_info_for_app(rh_base, api_key, workflow_id, node_info)
        task_id, err = rh_submit_workflow(rh_base, api_key, workflow_id, node_info,
                                          cfg["instance_type"], cfg["endpoint_type"])
        if err:
            return None, "超分工作流提交失败: %s" % err
        return task_id, None

    def _submit_local_upscale_of_cloud(self, job):
        """云端成片 -> 本地 ComfyUI 超分/插帧；返回 (ComfyUI promptId, 错误)"""
        url = job.get("gen_url") or ""
        if not url:
            return None, "缺少云端成片地址"
        raw, _ctype, derr = _download_media_bytes(url)
        if derr:
            return None, "下载云端成片失败: %s" % derr
        staged, err = comfy_upload_bytes(raw, "updream_up_%s.mp4" % uuid.uuid4().hex[:10])
        if err:
            return None, err
        up_wf, err = comfy_build_upscale_workflow(staged, job.get("plan") or {})
        if err:
            return None, err
        job["upscale_started"] = time.time()
        return comfy_submit_workflow(up_wf)

    def _poll_local_upscale_of_cloud(self, task_id, job):
        """轮询本地 ComfyUI 超分；失败/超时退回云端原片"""
        host = self.headers.get("Host") or ("127.0.0.1:%d" % self.server.server_address[1])
        gen_url = job.get("gen_url") or ""
        started = job.get("upscale_started") or time.time()
        expired = time.time() - started > 7200
        status, item, err = comfy_query_task(job.get("comfy_id") or "")
        if status == "success":
            _cloud_jobs.pop(task_id, None)
            _task_backend.pop(task_id, None)
            self._send_task_json(
                200, {"id": task_id, "status": "succeeded",
                      "content": {"video_url": self._comfy_view_url(host, item)}},
                "video", envelope_status="succeeded")
            log_info("[Done]  %s | video ready (本地超分)" % task_id)
            return
        if status == "failed" or expired:
            _cloud_jobs.pop(task_id, None)
            _task_backend.pop(task_id, None)
            if gen_url:
                self._send_task_json(
                    200, {"id": task_id, "status": "succeeded",
                          "content": {"video_url": gen_url}},
                    "video", envelope_status="succeeded")
                log_error("[Warn]  %s | 本地超分%s，返回原片: %s"
                          % (task_id, "超时" if expired else "失败", err or "unknown"))
            else:
                self._send_task_json(
                    200, {"id": task_id, "status": "failed",
                          "error": {"message": err or "超分失败"}}, "video")
            return
        self._send_task_json(200, {"id": task_id, "status": "running"}, "video")

    @staticmethod
    def _extract_video_url(results):
        """从 RunningHub results 中提取视频 URL, 兼容多种结构"""
        if not results:
            return None
        # 兼容 results 是 dict 的情况: {"videos": [...], "images": [...]}
        if isinstance(results, dict):
            for key in ("videos", "video", "outputs", "files"):
                if key in results:
                    return ProxyHandler._extract_video_url(results[key])
            return None
        # 兼容 results 是字符串列表的情况
        if isinstance(results, list):
            # 先找字典类型的条目
            for item in results:
                if isinstance(item, dict):
                    itype = str(item.get("type", "")).lower()
                    url = item.get("url") or item.get("videoUrl") or item.get("video_url") or item.get("source")
                    if url and (itype in ("", "video", "mp4") or str(url).lower().endswith((".mp4", ".mov", ".avi", ".webm"))):
                        return url
            # 再找字符串类型的条目
            for item in results:
                if isinstance(item, str) and item.lower().endswith((".mp4", ".mov", ".avi", ".webm")):
                    return item
            # 兜底: 取第一个有 url 字段的
            for item in results:
                if isinstance(item, dict):
                    url = item.get("url") or item.get("videoUrl") or item.get("video_url")
                    if url:
                        return url
        return None

    @staticmethod
    def _extract_image_url(results):
        """从 RunningHub results 中提取图片 URL, 兼容多种结构"""
        if not results:
            return None
        # dict 结构: {"images": [...], "outputs": {...}}
        if isinstance(results, dict):
            for key in ("images", "image", "outputs", "files"):
                if key in results:
                    url = ProxyHandler._extract_image_url(results[key])
                    if url:
                        return url
            return None
        # list 结构
        if isinstance(results, list):
            # 先找 type=image 的字典
            for item in results:
                if isinstance(item, dict):
                    itype = str(item.get("type", "")).lower()
                    url = item.get("url") or item.get("imageUrl") or item.get("image_url") or item.get("source")
                    if url and (itype in ("", "image", "png", "jpg", "jpeg", "webp") or
                                str(url).lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"))):
                        return url
            # 再找字符串 URL
            for item in results:
                if isinstance(item, str) and item.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")):
                    return item
            # 兜底: 第一个有 url 的
            for item in results:
                if isinstance(item, dict):
                    url = item.get("url") or item.get("imageUrl") or item.get("image_url")
                    if url:
                        return url
        return None


# ============================ 长视频（拆段/并发生成/拼接） ============================

_LONG_MEDIA_PREFIXES = ("refImage", "refVideo", "refAudio", "driveAudio", "refVideoAudio")


def _lv_is_media_node(node, direct):
    if direct:
        return any(str(node.get("nodeId", "")).startswith(p) for p in _LONG_MEDIA_PREFIXES)
    return node.get("fieldName") in {"image", "video", "audio"}


def _long_video_download_cached(job, url):
    """同一参考媒体只下载一次（各分段复用），返回 (bytes, mime, err)"""
    with _long_lock:
        hit = job["downloads"].get(url)
    if hit:
        return hit[0], hit[1], None
    raw, ctype, err = _download_media_bytes(url)
    if err:
        return None, None, err
    mime = (ctype or "application/octet-stream").split(";")[0].strip()
    with _long_lock:
        job["downloads"][url] = (raw, mime or "application/octet-stream")
    return raw, mime or "application/octet-stream", None


def _long_video_upload_cached(job, url, rh_base, api_key):
    """同一参考媒体只上传 RunningHub 一次，返回 (fileName, err)"""
    with _long_lock:
        hit = job["media_files"].get(url)
    if hit:
        return hit, None
    raw, mime, derr = _long_video_download_cached(job, url)
    if derr:
        return None, derr
    ext = MIME_EXT.get(mime) or (mime.split("/")[-1] if "/" in mime else "bin")
    if not ext or len(ext) > 10:
        ext = "bin"
    fname, err = rh_upload_bytes(rh_base, api_key, raw,
                                 filename="lv_%s.%s" % (uuid.uuid4().hex[:8], ext),
                                 mime=mime)
    if err:
        return None, err
    with _long_lock:
        job["media_files"][url] = fname
    return fname, None


def _long_video_poll(rh_base, api_key, rh_task_id, timeout, label):
    """轮询 RunningHub 任务，返回 (视频 URL, 错误)"""
    deadline = time.time() + float(timeout or 7200)
    last_err = ""
    while time.time() < deadline:
        status, results, err = rh_query_task(rh_base, api_key, rh_task_id)
        if status == "SUCCESS":
            url = ProxyHandler._extract_video_url(results)
            if not url:
                return None, "%s 成功但没有返回视频结果" % label
            return url, None
        if status == "FAILED":
            return None, "%s 失败: %s" % (label, err or "unknown")
        if err:
            last_err = err
        time.sleep(5)
    return None, "%s 超时（%ds）%s" % (label, int(timeout or 7200),
                                       (" | " + last_err) if last_err else "")


def _long_video_upscale_segment(rh_base, api_key, key, plan, video_url):
    """单段成片 -> 云端超分 -> 最终 URL"""
    cfg = cloud_upscale_config()
    fname, err = rh_upload_media(rh_base, api_key, video_url)
    if err:
        return None, "超分前上传失败: %s" % err
    node_info = cloud_upscale_node_info(key, plan, fname)
    if cfg["endpoint_type"] == "ai-app":
        node_info = rh_filter_node_info_for_app(
            rh_base, api_key, cfg["workflow_ids"].get(key), node_info)
    rh_task, err = _long_video_submit_rh(
        rh_base, api_key, cfg["workflow_ids"].get(key), node_info,
        cfg["instance_type"], cfg["endpoint_type"], "", "段超分")
    if err:
        return None, "超分提交失败: %s" % err
    return _long_video_poll(rh_base, api_key, rh_task, 7200, "超分")


def _long_video_upscale_file(rh_base, api_key, key, plan, local_path):
    """拼接后的整片超分（兼容 upscale_timing=after_concat）"""
    cfg = cloud_upscale_config()
    try:
        with open(local_path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return "读取拼接成片失败: %s" % e
    fname, err = rh_upload_bytes(rh_base, api_key, raw,
                                 filename="lv_final_%s.mp4" % uuid.uuid4().hex[:8],
                                 mime="video/mp4")
    if err:
        return "上传拼接成片失败: %s" % err
    node_info = cloud_upscale_node_info(key, plan, fname)
    if cfg["endpoint_type"] == "ai-app":
        node_info = rh_filter_node_info_for_app(
            rh_base, api_key, cfg["workflow_ids"].get(key), node_info)
    rh_task, err = _long_video_submit_rh(
        rh_base, api_key, cfg["workflow_ids"].get(key), node_info,
        cfg["instance_type"], cfg["endpoint_type"], "", "整片超分")
    if err:
        return "整片超分提交失败: %s" % err
    url, perr = _long_video_poll(rh_base, api_key, rh_task, 7200, "整片超分")
    if perr:
        return perr
    raw2, _ctype, derr = _download_media_bytes(url)
    if derr:
        return "下载超分成片失败: %s" % derr
    tmp = local_path + ".up.mp4"
    try:
        with open(tmp, "wb") as f:
            f.write(raw2)
        os.replace(tmp, local_path)
    except OSError as e:
        return "写入超分成片失败: %s" % e
    return None


def _is_runninghub_queue_error(err):
    """RunningHub 并发/队列已满（421 api queue limit reached）"""
    text = str(err or "").lower()
    return ("421" in text or "queue limit" in text
            or "并发数已达" in text or ("并发" in text and "上限" in text))


_lv_submit_lock = threading.Lock()
_wan3_project_lock = threading.Lock()


def _long_video_submit_rh(rh_base, api_key, workflow_id, node_info_list,
                          instance_type, endpoint_type, submit_path,
                          label, timeout=7200):
    """提交 RunningHub；遇到账号并发已满时排队等待重试，而不是把分段判失败"""
    deadline = time.time() + float(timeout or 7200)
    attempt = 0
    while True:
        attempt += 1
        with _lv_submit_lock:  # 同一时刻只发一个提交，降低限流概率
            if endpoint_type == "standard":
                task_id, err = rh_submit_standard_api(rh_base, api_key,
                                                      submit_path, node_info_list)
            else:
                task_id, err = rh_submit_workflow(rh_base, api_key, workflow_id,
                                                  node_info_list, instance_type,
                                                  endpoint_type)
        if not err:
            return task_id, None
        if _is_runninghub_queue_error(err) and time.time() < deadline:
            wait = 15 + min(30, attempt * 2) + random.uniform(0, 6)
            log_info("[LongVideo] %s | RunningHub 并发已满，%.0fs 后重试（第 %d 次）"
                     % (label, wait, attempt))
            time.sleep(wait)
            continue
        return None, err


def _probe_video_fps(path):
    """读取本地视频真实帧率（wan-3.0 源片为 30fps，超分补帧要按真实帧率算输出 fps）"""
    try:
        import av
        with av.open(path) as c:
            for s in c.streams:
                if s.type == "video":
                    rate = s.average_rate or s.guessed_rate
                    if rate:
                        val = float(rate)
                        return val if val > 1 else None
    except Exception:
        return None
    return None


def _is_wan3_queue_error(err):
    """Updream CLI 排队/队列已满：可以等待后重试"""
    text = str(err or "").lower()
    return ("排队" in text or "队列" in text
            or "queue" in text or "too many" in text)


def _magi2_produce_segment(task_id, job, api_key, ratio, images, videos,
                           audios, prompt, duration, settings):
    """Magi-2 生成一段：提交标准模型 API -> 轮询 -> 返回视频 URL（无需超分）"""
    rh_base = settings.get("runninghub_url", "https://www.runninghub.cn")
    deadline = time.time() + 7200
    attempt = 0
    while True:
        attempt += 1
        with _lv_submit_lock:
            rh_task, err = rh_submit_magi2(rh_base, api_key, prompt, images,
                                           videos, audios, duration, ratio)
        if not err:
            break
        if _is_runninghub_queue_error(err) and time.time() < deadline:
            wait = 15 + min(30, attempt * 2) + random.uniform(0, 6)
            log_info("[LongVideo] %s | Magi-2 并发已满，%.0fs 后重试（第 %d 次）"
                     % (task_id, wait, attempt))
            time.sleep(wait)
            continue
        return None, "Magi-2 提交失败: %s" % err
    log_info("[LongVideo] %s | Magi-2 任务 %s | 1080p | %ds"
             % (task_id, rh_task, magi2_duration(duration)))
    return _long_video_poll(rh_base, api_key, rh_task, 7200, "Magi-2 生成")


# ============================ Tela 本机引擎（MiniMax H3 INT4） ============================

_TELA_LOCK = threading.Lock()
_TELA_PERCENT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")


def _tela_abs(value, default_dir=""):
    text = str(value or "").strip()
    if not text:
        return ""
    if os.path.isabs(text):
        return text
    return os.path.join(default_dir, text) if default_dir else os.path.abspath(text)


# 分辨率档位 -> 目标百万像素；可在 workflows.json 的 tela.resolution_megapixels 覆盖
_TELA_RESOLUTION_MP = {
    "480p": 0.4, "480": 0.4, "sd": 0.4,
    "720p": 0.92, "720": 0.92, "hd": 0.92,
    "1080p": 2.07, "1080": 2.07, "fhd": 2.07, "fullhd": 2.07,
    "1k": 0.92, "2k": 2.07,
}


def _tela_parse_mp(value):
    """'0.92mp' / '0.92' / 0.92 -> float；无法解析返回 None。"""
    if isinstance(value, (int, float)):
        return float(value) if float(value) > 0 else None
    match = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(?:mp)?\s*$", str(value or ""), re.I)
    if not match:
        return None
    number = float(match.group(1))
    return number if number > 0 else None


def _tela_megapixels(cfg, resolution="", megapixels=None):
    """把请求的 resolution / megapixels 归一成目标百万像素。"""
    table = dict(_TELA_RESOLUTION_MP)
    custom = cfg.get("resolution_megapixels")
    if isinstance(custom, dict):
        for key, value in custom.items():
            mp = _tela_parse_mp(value)
            if mp:
                table[str(key or "").strip().lower()] = mp
    key = str(resolution or "").strip().lower()
    mp = table.get(key) or _tela_parse_mp(key)
    if mp is None and megapixels not in (None, ""):
        mp = _tela_parse_mp(megapixels)
    if mp is None:
        mp = _tela_parse_mp(cfg.get("megapixels"))
    if mp is None:
        size_text = str(cfg.get("size") or "").strip().lower()
        hit = re.match(r"^(\d+)\s*[x×]\s*(\d+)$", size_text)
        if hit:
            mp = (int(hit.group(1)) * int(hit.group(2))) / (1024.0 * 1024.0)
    if mp is None:
        mp = 0.92
    try:
        cap = float(cfg.get("max_megapixels") or 2.2)
    except (TypeError, ValueError):
        cap = 2.2
    return max(0.1, min(float(mp), max(0.1, cap)))


def _tela_size(cfg, ratio, resolution="", megapixels=None):
    """输出尺寸：auto 按画幅 + 分辨率像素数换算，fixed 用固定尺寸表。"""
    size_text = str(cfg.get("size") or "736x1024").strip().lower()
    hit = re.match(r"^(\d+)\s*[x×]\s*(\d+)$", size_text)
    base_w, base_h = ((int(hit.group(1)), int(hit.group(2)))
                      if hit else (736, 1024))
    ratio_text = str(ratio or "").strip()
    aspect = comfy_aspect(ratio_text)
    mode = str(cfg.get("size_mode") or "auto").strip().lower()
    if mode == "fixed":
        width, height = base_w, base_h
        if (aspect < 1.0) != (width < height):
            width, height = height, width
    else:
        mp = _tela_megapixels(cfg, resolution, megapixels)
        total = mp * 1024.0 * 1024.0
        width = int(round(math.sqrt(total * aspect) / 32.0)) * 32
        height = int(round(math.sqrt(total / aspect) / 32.0)) * 32
    width = max(32, int(round(width / 32.0)) * 32)
    height = max(32, int(round(height / 32.0)) * 32)
    return width, height


def _tela_frames(cfg, duration):
    fps = float(cfg.get("fps") or 24.0)
    try:
        seconds = float(duration)
    except (TypeError, ValueError):
        seconds = 5.0
    frames = int(round(max(1.0, seconds) * fps)) + 1
    # H3 时间轴按 17n+5 对齐（Tela 内部也会补帧，这里提前对齐保证命令与成片一致）
    if cfg.get("align_frames", True) is not False:
        frames += (5 - frames % 17) % 17
    low = int(cfg.get("min_frames") or 39)
    high = int(cfg.get("max_frames") or 361)
    if frames > high:
        if cfg.get("align_frames", True) is not False:
            frames = high - ((high - 5) % 17)
        else:
            frames = high
    return max(low, min(high, frames))


def _tela_prepare_refs(job, images, work_dir):
    ref_dir = os.path.join(work_dir, "refs")
    os.makedirs(ref_dir, exist_ok=True)
    paths = []
    for index, url in enumerate(images or [], 1):
        raw, mime, err = _long_video_download_cached(job, url)
        if err:
            return [], "参考图 %d 下载失败: %s" % (index, err)
        ext = MIME_EXT.get(mime) or (mime.split("/")[-1] if "/" in mime else "png")
        if not ext or len(ext) > 10:
            ext = "png"
        path = os.path.join(ref_dir, "ref_%02d.%s" % (index, ext))
        try:
            with open(path, "wb") as fh:
                fh.write(raw)
        except OSError as exc:
            return [], "参考图 %d 写入失败: %s" % (index, exc)
        paths.append(path)
    return paths, None


def _tela_build_command(wf, job, ratio, duration, prompt, ref_paths, work_dir,
                        resolution="", megapixels=None):
    """拼 tela render 命令；返回 (cmd, env, frames, size, err)。"""
    cfg = wf.get("tela") or {}
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    exe = _tela_abs(cfg.get("exe"), base_dir)
    if not exe or not os.path.isfile(exe):
        return None, None, 0, (0, 0), "Tela 可执行文件不存在: %s" % (exe or "(未配置 exe)")
    models = _tela_abs(cfg.get("models"), base_dir)
    if not models or not os.path.isdir(models):
        return None, None, 0, (0, 0), "Tela 模型目录不存在: %s" % (models or "(未配置 models)")
    checkpoint = str(cfg.get("checkpoint") or "minimax-h3-ref2va-int4.safetensors")
    if not os.path.isabs(checkpoint):
        checkpoint = os.path.join(models, "diffusion_models", checkpoint)
    checkpoint = _tela_abs(checkpoint)
    if not os.path.isfile(checkpoint):
        return None, None, 0, (0, 0), "Tela 主模型不存在: %s" % checkpoint

    width, height = _tela_size(cfg, ratio, resolution, megapixels)
    frames = _tela_frames(cfg, duration)
    prompt_path = os.path.join(work_dir, "prompt.txt")
    try:
        with open(prompt_path, "w", encoding="utf-8") as fh:
            fh.write(prompt or "")
    except OSError as exc:
        return None, None, 0, (0, 0), "提示词写入失败: %s" % exc

    cmd = [exe, "render", "--checkpoint", checkpoint]
    quant = cfg.get("quant") or {"dit": "w4a8", "vae-video-dec": "int8", "text": "w4a8"}
    if isinstance(quant, dict):
        for part, kind in quant.items():
            if part and kind:
                cmd += ["--quant", "%s=%s" % (part, kind)]
    elif isinstance(quant, str):
        for item in quant.split(","):
            if item.strip():
                cmd += ["--quant", item.strip()]
    lora = str(cfg.get("lora") or "").strip()
    cmd += ["--lora", "none"]
    if lora and lora.lower() != "none":
        cmd += ["--lora", lora]
    cmd += ["--size", "%dx%d" % (width, height), "--frames", str(frames)]
    cmd += ["--steps", str(int(cfg.get("steps") or 6))]
    cmd += ["--audio", str(cfg.get("audio") or "generate")]
    cmd += ["--vram-budget", str(cfg.get("vram_budget") or "auto")]
    try:
        window_frames = int(cfg.get("window_frames", 49) or 0)
    except (TypeError, ValueError):
        window_frames = 49
    if window_frames > 0:
        try:
            window_overlap = int(cfg.get("window_overlap", 8) or 0)
        except (TypeError, ValueError):
            window_overlap = 8
        window_overlap = max(0, min(window_overlap, max(0, window_frames - 1)))
        cmd += ["--window-frames", str(window_frames)]
        if window_overlap:
            cmd += ["--window-overlap", str(window_overlap)]
        rope = str(cfg.get("window_rope") or "global").strip().lower()
        cmd += ["--window-rope", rope if rope in ("local", "global") else "global"]
        blend = str(cfg.get("window_blend") or "auto").strip().lower()
        cmd += ["--window-blend", blend if blend in ("auto", "average", "pin", "warmup")
                else "auto"]
    pix_fmt = str(cfg.get("pix_fmt") or "").strip().lower()
    if pix_fmt in ("yuv420p", "yuv444p"):
        cmd += ["--pix-fmt", pix_fmt]
    cmd += ["--preview", "off"]
    if job.get("seed") not in (None, ""):
        cmd += ["--seed", str(int(job["seed"]))]
    ref_size = str(cfg.get("ref_size") or "0.92mp").strip()
    for path in ref_paths:
        ref_arg = os.path.relpath(path, work_dir).replace("\\", "/")
        if ref_size:
            ref_arg += ":" + ref_size
        cmd += ["--ref", ref_arg]
    cmd += ["--prompt", "@prompt.txt", "-o", job["result_path"]]
    return cmd, _tela_subprocess_env(exe, models), frames, (width, height), None


def _tela_subprocess_env(exe, models):
    env = dict(os.environ)
    env["TELA_MODELS"] = models
    env["TELA_PREVIEW"] = "off"
    env["TELA_OVERWRITE"] = "1"
    bin_dir = os.path.dirname(exe)
    if bin_dir:
        env["PATH"] = bin_dir + os.pathsep + (env.get("PATH") or "")
    return env


def _run_tela_job(task_id, job, wf, ratio, duration, prompt, images,
                  resolution="", megapixels=None):
    """后台线程：下载参考图 -> tela render -> 登记本地成片 URL。"""
    try:
        cfg = wf.get("tela") or {}
        work_dir = job.get("work_dir") or LONGVIDEO_ROOT
        os.makedirs(work_dir, exist_ok=True)
        os.makedirs(os.path.dirname(job["result_path"]), exist_ok=True)

        with _long_lock:
            job["stage"] = "preparing"
        ref_paths, ref_err = _tela_prepare_refs(job, images, work_dir)
        if ref_err:
            raise RuntimeError(ref_err)
        cmd, env, frames, size, build_err = _tela_build_command(
            wf, job, ratio, duration, prompt, ref_paths, work_dir,
            resolution, megapixels)
        if build_err:
            raise RuntimeError(build_err)
        with _long_lock:
            job["stage"] = "queued"
            job["total"] = frames
            job["done"] = 0
            job["size"] = "%dx%d" % size
        timeout = int(cfg.get("timeout") or 3600)
        log_info("[Tela] %s | 启动渲染 | %dx%d | %d 帧 | %s | 参考图 %d | 超时 %ss"
                 % (task_id, size[0], size[1], frames, ratio or "16:9",
                    len(ref_paths), timeout))
        log_debug("[Tela] %s | 命令: %s" % (task_id, subprocess.list2cmdline(cmd)))

        with _TELA_LOCK:
            with _long_lock:
                job["stage"] = "loading"
            proc = subprocess.Popen(
                cmd, cwd=work_dir, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

            def _pump():
                try:
                    for line in proc.stdout:
                        line = (line or "").rstrip()
                        if not line:
                            continue
                        log_debug("[Tela] %s | %s" % (task_id, line))
                        hit = _TELA_PERCENT_RE.search(line)
                        if hit:
                            try:
                                pct = max(0.0, min(100.0, float(hit.group(1))))
                            except ValueError:
                                continue
                            done = int(round(frames * pct / 100.0))
                            with _long_lock:
                                job["done"] = max(job.get("done") or 0, done)
                        low = line.lower()
                        win = re.search(r"window=(\d+)/(\d+) step=(\d+)/(\d+)", low)
                        if win:
                            win_index, win_count, step_index, step_count = (
                                int(win.group(1)), int(win.group(2)),
                                int(win.group(3)), int(win.group(4)))
                            total_steps = max(1, win_count * step_count)
                            done_steps = max(0, (win_index - 1) * step_count + step_index)
                            with _long_lock:
                                job["done"] = int(round(
                                    frames * done_steps / float(total_steps)))
                        stage = ""
                        if "ready in" in low:
                            stage = "encoding"
                        elif "cache prompt=" in low:
                            stage = "sampling"
                        elif ("video_vae loaded" in low
                              or "decode video_vae" in low):
                            stage = "decoding"
                        if stage:
                            with _long_lock:
                                job["stage"] = stage
                except Exception:
                    pass

            reader = threading.Thread(target=_pump, name="tela-log-" + task_id, daemon=True)
            reader.start()
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise RuntimeError("Tela 渲染超时（%ss）" % timeout)
            reader.join(timeout=5)

        if code != 0:
            raise RuntimeError("Tela 渲染失败，退出码 %d" % code)
        result_path = job["result_path"]
        if not os.path.isfile(result_path) or os.path.getsize(result_path) < 1024:
            raise RuntimeError("Tela 未产出有效视频: %s" % result_path)
        url = _long_video_result_url(task_id)
        with _long_lock:
            job.update({"status": "succeeded", "stage": "done",
                        "result_url": url, "done": job.get("total") or frames})
        log_info("[Tela] %s | 完成 -> %s | %.1f MB"
                 % (task_id, url, os.path.getsize(result_path) / 1048576.0))
    except Exception as exc:
        with _long_lock:
            job.update({"status": "failed", "stage": "failed",
                        "error": "%s: %s" % (type(exc).__name__, str(exc)[:300])})
        log_error("[Tela] %s | 异常: %s" % (task_id, job.get("error")))
    finally:
        _write_long_job_state(task_id, job)


def _wan3_produce_segment(task_id, job, wf, api_key, ratio, resolution,
                          megapixels, images, videos, audios, seg, prompt,
                          settings):
    """单段 wan-3.0：CLI 生成 -> 下载 -> RunningHub 超分（可选强制）"""
    idx = seg["index"]
    duration = seg["duration"]
    wan3_cfg = get_updream_wan3_config()
    profile = job.get("cli_profile") or _cli_profile()
    cli = updream_wan3.resolve_cli(wan3_cfg["cli"] or profile.get("cli") or "")
    if not cli:
        return None, "段 %d %s 失败: 找不到 updream CLI" % (idx, profile.get("label") or "CLI")
    defaults = profile.get("defaults") or {}
    if profile.get("draft"):
        res = str(defaults.get("resolution") or "480p")
    elif wan3_cfg["ignore_resolution"]:
        res = "480P"
    else:
        res = _wan3_resolution(resolution, megapixels)
    model = profile.get("cli_model") or wan3_cfg["model"]
    extra_params = dict(profile.get("params") or {})
    allowed_resolutions = profile.get("resolutions") or None
    resolution_format = profile.get("resolution_format") or "upper"
    project_id = job.get("wan3_project") or wan3_cfg.get("project") or ""
    if not project_id:
        return None, "段 %d %s 失败: 项目未创建" % (idx, profile.get("label") or "CLI")
    raw_max_videos = profile.get("max_reference_videos")
    raw_max_audios = profile.get("max_reference_audios")
    max_videos = int(raw_max_videos) if raw_max_videos is not None else None
    max_audios = int(raw_max_audios) if raw_max_audios is not None else None
    videos = list(videos or [])[:max_videos] if max_videos is not None else list(videos or [])
    audios = list(audios or [])[:max_audios] if max_audios is not None else list(audios or [])
    if videos or audios:
        log_info("[Wan3] %s | 段 %d | 参考视频 %d / 参考音频 %d"
                 % (task_id, idx, len(videos), len(audios)))
    lock = job.get("wan3_media_lock") or threading.Lock()
    with lock:
        attempts = job.setdefault("wan3_attempts", {})
        attempts[idx] = int(attempts.get(idx) or 0) + 1
        attempt = attempts[idx]
        image_urls, ierr = updream_wan3.prepare_images(
            cli, project_id, images, job.setdefault("wan3_media", {}), logger=log_info)
        video_urls, verr = (updream_wan3.prepare_media(
            cli, project_id, videos, "video",
            job.setdefault("wan3_media_video", {}), logger=log_info)
            if not ierr else ([], None))
        audio_urls, aerr = (updream_wan3.prepare_media(
            cli, project_id, audios, "audio",
            job.setdefault("wan3_media_audio", {}), logger=log_info)
            if not (ierr or verr) else ([], None))
    if ierr:
        return None, "段 %d 参考图准备失败: %s" % (idx, ierr)
    if verr:
        return None, "段 %d 参考视频准备失败: %s" % (idx, verr)
    if aerr:
        return None, "段 %d 参考音频准备失败: %s" % (idx, aerr)

    # wan-3.0 云端队列满时最多等 120 分钟；每次重试换幂等键，避免 CONFLICT
    deadline = time.time() + 7200
    queue_round = 0
    while True:
        queue_round += 1
        idem = hashlib.sha1(("%s:%d:%d:%d" % (task_id, idx, attempt, queue_round))
                            .encode("utf-8")).hexdigest()
        url, cli_task, gerr = updream_wan3.generate_video(
            cli, project_id, model, prompt, image_urls,
            duration, res, _wan3_ratio(ratio), idem,
            videos=video_urls, audios=audio_urls, seed=job.get("seed"),
            logger=log_info,
            extra_params=extra_params, allowed_resolutions=allowed_resolutions,
            resolution_format=resolution_format,
            slot_map=profile.get("slot_map") or {})
        if not gerr:
            break
        if _is_wan3_queue_error(gerr) and time.time() < deadline:
            wait = min(120, 30 + 15 * queue_round)
            log_info("[Wan3] %s | 段 %d 云端队列已满，%ds 后重试（第 %d 次）"
                     % (task_id, idx, wait, queue_round))
            time.sleep(wait)
            continue
        return None, "段 %d wan-3.0 生成失败: %s" % (idx, gerr)
    raw_path = os.path.join(job.get("work_dir") or LONGVIDEO_ROOT,
                            "raw", "seg_%02d.mp4" % idx)
    derr = updream_wan3.download_url(url, raw_path, timeout=600)
    if derr:
        return None, "段 %d wan-3.0 下载失败: %s" % (idx, derr)
    log_info("[CLI] %s | 段 %d 已下载 | %s | %s | %ss | task=%s"
             % (task_id, idx, os.path.basename(raw_path), res, duration, cli_task or "-"))

    force = bool(job.get("wan3_force_upscale") or wan3_cfg["ignore_resolution"])
    plan = _wan3_upscale_plan(wf, res, duration, force)
    if plan:
        # 关键：补帧输出 fps 必须用源片真实帧率；按默认 24fps 会把 30fps 源片拉慢 25% 导致音画不同步
        src_fps = _probe_video_fps(raw_path)
        if src_fps:
            plan["fps"] = src_fps
    post_backend = _port_post_backend("upscale") or "cloud"
    if plan and post_backend == "local":
        # 端口选择本地超分：直接用本地 ComfyUI 处理下载好的段
        try:
            plan["frames"] = max(1, int(round(float(duration) * float(plan.get("fps") or 24.0))))
        except (TypeError, ValueError):
            plan["frames"] = max(1, int(round(float(duration) * 24.0)))
        up_path, uerr = comfy_upscale_local_file(raw_path, plan,
                                                 label="%s 段 %d" % (task_id, idx))
        if uerr:
            log_error("[Wan3] %s | 段 %d 本地超分失败，保留原片: %s"
                      % (task_id, idx, uerr))
        else:
            log_info("[Wan3] %s | 段 %d 本地超分完成" % (task_id, idx))
            return Path(up_path).as_uri(), None
        return Path(raw_path).as_uri(), None
    key = cloud_upscale_variant_key(plan) if plan else None
    up_id = (cloud_upscale_config().get("workflow_ids") or {}).get(key) if key else ""
    if plan and key and up_id and not _is_placeholder(up_id):
        rh_key = (api_key or "").strip()
        if not rh_key:
            rh_key, _src = updream_wan3.resolve_rh_key()
        if not rh_key:
            log_error("[Wan3] %s | 段 %d 跳过超分：缺少 RunningHub Key" % (task_id, idx))
        else:
            rh_base = settings.get("runninghub_url", "https://www.runninghub.cn")
            uerr = _long_video_upscale_file(rh_base, rh_key, key, plan, raw_path)
            if uerr:
                log_error("[Wan3] %s | 段 %d 超分失败，保留原片: %s"
                          % (task_id, idx, uerr))
            else:
                log_info("[Wan3] %s | 段 %d 超分完成: %s" % (task_id, idx, key))
    else:
        log_info("[Wan3] %s | 段 %d 跳过超分：方案未启用/未配置" % (task_id, idx))
    return Path(raw_path).as_uri(), None


def _long_video_produce_segment(task_id, job, wf, api_key, policy, ratio,
                                resolution, megapixels, images, videos, audios,
                                seg, cfg, enh_cfg, asset_map=None):
    """生成单个分段：提示词优化 -> 资产绑定 -> 提交 RunningHub -> 轮询 -> 超分"""
    settings = get_settings()
    rh_base = settings.get("runninghub_url", "https://www.runninghub.cn")
    workflow_id = wf.get("workflow_id", "")
    mapping = wf.get("mapping", {})
    duration = seg["duration"]
    prompt = seg["prompt"]
    idx = seg["index"]

    seed = None
    cache_key = None
    if enh_cfg.get("enabled"):
        # 加长视频标记，避免与单段视频的缓存串用（资产约束不同）
        cache_key = _prompt_cache_key("cloud", "[LV-ASSET-V1]" + prompt,
                                      duration, ratio, enh_cfg,
                                      len(images), len(videos), len(audios))
        cached = prompt_cache_lookup(cache_key)
        if cached and cached.get("prompt"):
            prompt = _clean_video_prompt(cached["prompt"])
            seed = cached.get("seed")
            if not seed:
                seed = random.randint(1, 2 ** 50)
                prompt_cache_store(cache_key, seg["prompt"], prompt, seed)
            log_debug("[LongVideo] %s | 段 %d 提示词缓存命中 | seed=%d"
                      % (task_id, idx, seed))
    if enh_cfg.get("enabled") and seed is None:
        def _dl(url):
            raw, mime, derr = _long_video_download_cached(job, url)
            return raw, mime, derr

        new_prompt, _media_cache, enh_err = _enhance_prompt_guarded(
            prompt, images, videos, audios, enh_cfg, api_key, _dl,
            logger=log_info, duration=duration, ratio=ratio, logger_detail=log_debug,
            extra_instruction=long_video.LONG_VIDEO_ASSET_INSTRUCTION)
        if enh_err:
            return None, "段 %d 提示词优化失败: %s" % (idx, enh_err)
        if new_prompt:
            new_prompt = _clean_video_prompt(new_prompt)
        if new_prompt and new_prompt != prompt:
            prompt = new_prompt
            seed = random.randint(1, 2 ** 50)
            prompt_cache_store(cache_key, seg["prompt"], prompt, seed)
            log_info("[LongVideo] %s | 段 %d 提示词优化完成 | %d 字 | seed=%d"
                     % (task_id, idx, len(prompt), seed))
    if seed is None:
        seed = random.randint(1, 2 ** 50)

    # 确定性资产绑定：即使优化模型漏掉 [参考图N]，提交前也会补齐
    if asset_map:
        prompt = long_video.apply_asset_binding(prompt, asset_map)

    # 落盘最终提交文案，便于核对资产引用
    try:
        pdir = os.path.join(job.get("work_dir") or "", "prompts")
        os.makedirs(pdir, exist_ok=True)
        with open(os.path.join(pdir, "seg_%02d.txt" % idx), "w", encoding="utf-8") as f:
            f.write("=== RAW ===\n%s\n\n=== FINAL ===\n%s\n" % (seg["prompt"], prompt))
    except OSError:
        pass

    # Magi-2 标准模型 API：1080p 原生音效，不需要超分
    if wf.get("endpoint_type") == "magi2":
        return _magi2_produce_segment(task_id, job, api_key, ratio,
                                      images, videos, audios, prompt,
                                      duration, settings)

    # Updream CLI wan-3.0：不提交 RunningHub 工作流，直接走本机 CLI
    if wf.get("backend") == "updream_cli":
        return _wan3_produce_segment(task_id, job, wf, api_key, ratio,
                                     resolution, megapixels, images, videos,
                                     audios, seg, prompt, settings)

    min_imgs = int(wf.get("min_image_slots") or 0)
    seg_images = list(images)
    if seg_images and len(seg_images) < min_imgs:
        seg_images = seg_images + [seg_images[-1]] * (min_imgs - len(seg_images))
    node_info_list = rh_build_node_info_list(mapping, prompt, seg_images, videos, audios,
                                             ratio, duration, megapixels, resolution,
                                             wf=wf, seed=seed, policy=policy)
    if wf.get("endpoint_type") == "ai-app":
        node_info_list = rh_filter_node_info_for_app(rh_base, api_key, workflow_id,
                                                     node_info_list)

    # 上传参考媒体：各分段复用同一份 RH 文件名 / data URI
    direct = mapping.get("direct_api", False)
    use_standard = wf.get("endpoint_type") == "standard"
    for node in node_info_list:
        if not _lv_is_media_node(node, direct):
            continue
        url = node.get("fieldValue")
        if not url or url == "None":
            continue
        if use_standard:
            raw, mime, derr = _long_video_download_cached(job, url)
            if derr:
                return None, "段 %d 参考媒体准备失败: %s" % (idx, derr)
            import base64 as _b64
            node["fieldValue"] = "data:%s;base64,%s" % (
                mime or "application/octet-stream", _b64.b64encode(raw).decode("ascii"))
        else:
            fname, uerr = _long_video_upload_cached(job, url, rh_base, api_key)
            if uerr:
                return None, "段 %d 参考媒体上传失败: %s" % (idx, uerr)
            node["fieldValue"] = fname

    # 实例类型：与单段一致（手动映射 > 720P+长时长自动 plus）
    instance_type = wf.get("instance_type", "default")
    auto_instance = wf.get("auto_instance", False)
    instance_map = wf.get("instance_map", {})
    res_lower = str(resolution).lower().strip()
    try:
        mp_val = float(megapixels) if megapixels is not None else None
    except (TypeError, ValueError):
        mp_val = None
    is_720p = res_lower in ("720p", "720", "hd") or (mp_val is not None and mp_val > 0.5)
    if instance_map and res_lower:
        for key, inst in instance_map.items():
            if res_lower == key.lower() or res_lower == key.lower().replace("p", ""):
                instance_type = inst
                break
        else:
            if auto_instance and is_720p and duration > 13:
                instance_type = "plus"
    elif auto_instance and is_720p and duration > 13:
        instance_type = "plus"

    endpoint_type = wf.get("endpoint_type", "workflow")
    rh_task, err = _long_video_submit_rh(
        rh_base, api_key, workflow_id, node_info_list, instance_type,
        endpoint_type, wf.get("submit_path", ""), "段 %d" % idx)
    if err:
        return None, "段 %d 提交失败: %s" % (idx, err)
    log_info("[LongVideo] %s | 段 %d/%s | RH 任务 %s | %ds | %s"
             % (task_id, idx, job.get("total") or "?", rh_task, duration,
                str(resolution).upper() or (str(megapixels or "") + "MP")))

    video_url, perr = _long_video_poll(rh_base, api_key, rh_task, 7200,
                                       "段 %d 生成" % idx)
    if perr:
        return None, perr

    if cfg.get("upscale_timing") == "per_segment":
        plan = cloud_upscale_plan(wf, resolution, duration)
        if plan and (_port_post_backend("upscale") or "cloud") == "local":
            # 端口选择本地超分：下载段 -> 本地 ComfyUI 超分 -> 返回本地文件
            raw, _ctype, derr = _download_media_bytes(video_url)
            if derr:
                log_error("[LongVideo] %s | 段 %d 本地超分前下载失败，使用原片: %s"
                          % (task_id, idx, derr))
            else:
                seg_path = os.path.join(job.get("work_dir") or ".",
                                        "raw_seg_%02d.mp4" % idx)
                try:
                    with open(seg_path, "wb") as fh:
                        fh.write(raw)
                    up_path, uerr = comfy_upscale_local_file(
                        seg_path, plan, label="%s 段 %d" % (task_id, idx))
                except OSError as e:
                    up_path, uerr = None, "写入分段失败: %s" % e
                if uerr:
                    log_error("[LongVideo] %s | 段 %d 本地超分失败，使用原片: %s"
                              % (task_id, idx, uerr))
                else:
                    log_info("[LongVideo] %s | 段 %d 本地超分完成" % (task_id, idx))
                    video_url = Path(up_path).as_uri()
            return video_url, None
        key = cloud_upscale_variant_key(plan) if plan else None
        up_id = cloud_upscale_config()["workflow_ids"].get(key) if key else ""
        if plan and key and not _is_placeholder(up_id):
            up_url, uerr = _long_video_upscale_segment(rh_base, api_key, key, plan,
                                                       video_url)
            if uerr:
                log_error("[LongVideo] %s | 段 %d 超分失败，使用原片: %s"
                          % (task_id, idx, uerr))
            else:
                log_info("[LongVideo] %s | 段 %d 超分完成" % (task_id, idx))
                video_url = up_url
    return video_url, None


def _long_video_result_url(task_id):
    port = ACTIVE_PORT or 8000
    return "http://127.0.0.1:%d/files/longvideo/%s.mp4" % (port, task_id)


def _read_long_job_state(task_id):
    """重启后回读磁盘任务状态；task_id 只允许安全字符"""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", task_id or ""):
        return None
    try:
        path = os.path.join(LONGVIDEO_ROOT, task_id, "state.json")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_long_job_state(task_id, job):
    try:
        work_dir = job.get("work_dir") or ""
        if not work_dir:
            return
        os.makedirs(work_dir, exist_ok=True)
        with _long_lock:
            data = {k: job.get(k) for k in ("status", "stage", "done", "total",
                                            "segments", "asset_map", "error",
                                            "result_url", "workflow")}
        data["task_id"] = task_id
        data["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(os.path.join(work_dir, "state.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def _run_long_video_job(task_id, job, wf, api_key, policy, ratio, resolution,
                        megapixels, images, videos, audios, prompt,
                        cfg, llm_cfg, enh_cfg, pre_segments=None):
    """后台线程：LLM 拆段 -> 并发生成 -> ffmpeg 拼接 -> 登记结果 URL"""
    # 本地端口 + 本地 LM Studio：优化与 ComfyUI 串行，避免同时占显存
    enh_url = str((enh_cfg or {}).get("base_url") or "")
    enh_is_local_lms = any(host in enh_url for host in ("127.0.0.1:1234", "localhost:1234"))
    if (enh_cfg or {}).get("llm") == "lmstudio" and enh_is_local_lms and (ACTIVE_PORT or 0) not in (0, 8000, 8002):
        cfg = dict(cfg or {})
        cfg["concurrency"] = 1
        log_info("[LongVideo] 本地 LM Studio 引擎：并发降为 1，避免与 ComfyUI 抢显存")

    def _progress(done, total, stage=None):
        with _long_lock:
            job["done"] = done
            job["total"] = total
            if stage:
                job["stage"] = stage

    try:
        if pre_segments:
            segments = pre_segments
            assets = {}
            warnings = []
            total_sec = sum(s["duration"] for s in segments)
            log_info("[LongVideo] %s | 单段模式（wan-3.0），跳过拆段" % task_id)
        else:
            log_info("[LongVideo] %s | 开始拆段（LLM: %s）| 上限 %ds / %d 段"
                     % (task_id, llm_cfg.get("model") or "default",
                        cfg["max_total_seconds"], cfg["max_segments"]))
            segments, assets, warnings, err = long_video.split_prompt(
                prompt, cfg, llm_cfg, api_key,
                logger=log_info, logger_detail=log_debug)
            if err:
                raise RuntimeError(err)
            total_sec = sum(s["duration"] for s in segments)
        for w in warnings or []:
            log_error("[LongVideo] %s | 警告: %s" % (task_id, w))
        with _long_lock:
            job["segments"] = [{"index": s["index"], "duration": s["duration"]}
                               for s in segments]
            job["asset_map"] = dict(assets or {})
            job["total"] = len(segments)
            job["stage"] = "generating"
        if assets:
            log_info("[LongVideo] %s | 资产对照: %s"
                     % (task_id, long_video.build_asset_legend(assets)))
        log_info("[LongVideo] %s | 分段就绪: %d 段 / 合计 %ds | %s"
                 % (task_id, len(segments), total_sec,
                    " / ".join("%ds" % s["duration"] for s in segments)))

        # wan-3.0：所有任务共用一个固定画布，首次自动创建并写回 settings
        if wf.get("backend") == "updream_cli":
            cli = updream_wan3.resolve_cli(get_updream_wan3_config()["cli"])
            with _wan3_project_lock:
                project_id = get_updream_wan3_config()["project"]
                if not project_id:
                    project_id, perr = updream_wan3.ensure_project(
                        cli, updream_wan3.SHARED_PROJECT_NAME, "", logger=log_info)
                    if perr:
                        raise RuntimeError(perr)
                    set_updream_wan3_config(project=project_id)
                    log_info("[LongVideo] 已绑定共享画布: %s (%s)"
                             % (updream_wan3.SHARED_PROJECT_NAME, project_id))
            with _long_lock:
                job["wan3_project"] = project_id
            log_info("[LongVideo] %s | wan-3.0 项目: %s" % (task_id, project_id))

        def _produce(seg):
            return _long_video_produce_segment(task_id, job, wf, api_key, policy,
                                               ratio, resolution, megapixels,
                                               images, videos, audios, seg,
                                               cfg, enh_cfg, assets)

        def _download(url, dest):
            if url.startswith("file://"):
                try:
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copyfile(url2pathname(urlparse(url).path), dest)
                    return None
                except OSError as e:
                    return "复制本地分段失败: %s" % e
            raw, _ctype, derr = _download_media_bytes(url)
            if derr:
                return derr
            try:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(raw)
            except OSError as e:
                return "写入分段文件失败: %s" % e
            return None

        result = long_video.run_job(
            task_id, segments, cfg, job["work_dir"], job["result_path"],
            produce_segment=_produce, download_segment=_download,
            log_info=log_info, log_debug=log_debug, log_error=log_error,
            on_progress=_progress,
            ffmpeg_path=get_settings().get("ffmpeg_path"))

        if not result.get("ok"):
            with _long_lock:
                job.update({"status": "failed", "stage": "failed",
                            "error": result.get("error") or "长视频生成失败"})
            log_error("[LongVideo] %s | 失败: %s" % (task_id, job["error"]))
            return

        # 默认每段已超分；after_concat 仅在手动配置时走整片超分（Magi-2 原生 1080p，跳过）
        if cfg.get("upscale_timing") == "after_concat" and wf.get("endpoint_type") != "magi2":
            settings = get_settings()
            rh_base = settings.get("runninghub_url", "https://www.runninghub.cn")
            plan = cloud_upscale_plan(wf, resolution, total_sec)
            if plan and (_port_post_backend("upscale") or "cloud") == "local":
                _progress(job["total"], job["total"], "upscale")
                up_path, uerr = comfy_upscale_local_file(
                    job["result_path"], plan, label="%s 整片" % task_id)
                if uerr:
                    log_error("[LongVideo] %s | 整片本地超分失败，保留原片: %s"
                              % (task_id, uerr))
                elif up_path and os.path.isfile(up_path):
                    try:
                        os.replace(up_path, job["result_path"])
                    except OSError as e:
                        log_error("[LongVideo] %s | 整片超分回写失败: %s" % (task_id, e))
                plan = None
            key = cloud_upscale_variant_key(plan) if plan else None
            up_id = cloud_upscale_config()["workflow_ids"].get(key) if key else ""
            if plan and key and not _is_placeholder(up_id):
                _progress(job["total"], job["total"], "upscale")
                log_info("[LongVideo] %s | 拼接后超分: %s" % (task_id, key))
                uerr = _long_video_upscale_file(rh_base, api_key, key, plan,
                                                job["result_path"])
                if uerr:
                    log_error("[LongVideo] %s | 拼接后超分失败，保留原片: %s"
                              % (task_id, uerr))

        url = _long_video_result_url(task_id)
        with _long_lock:
            job.update({"status": "succeeded", "stage": "done",
                        "result_url": url, "done": job["total"]})
        log_info("[LongVideo] %s | 完成 -> %s" % (task_id, url))
    except Exception as e:
        with _long_lock:
            job.update({"status": "failed", "stage": "failed",
                        "error": "%s: %s" % (type(e).__name__, str(e)[:300])})
        log_error("[LongVideo] %s | 异常: %s" % (task_id, job["error"]))
    finally:
        _write_long_job_state(task_id, job)


# ============================ Web UI ============================

WEBUI_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>__TITLE__</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; background: #f0f2f5; color: #1f2937; padding: 24px; }
  .container { max-width: 840px; margin: 0 auto; }
  h1 { font-size: 22px; margin-bottom: 6px; }
  .subtitle { color: #6b7280; font-size: 14px; margin-bottom: 24px; }
  .card { background: #fff; border-radius: 12px; padding: 20px; margin-bottom: 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); }
  .badge { padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; }
  .badge-runninghub { background: #fef3c7; color: #92400e; }
  .badge-comfyui { background: #dbeafe; color: #1e40af; }
  .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
  .dot-green { background: #22c55e; }
  .dot-red { background: #ef4444; }
  .dot-grey { background: #cbd5e1; }
  .badge-active { background: #d1fae5; color: #065f46; }
  .badge-inactive { background: #f3f4f6; color: #6b7280; }
  .workflow-item { border: 2px solid #e5e7eb; border-radius: 10px; padding: 16px; margin-bottom: 12px; cursor: pointer; transition: all 0.15s; }
  .workflow-item:hover { border-color: #93c5fd; }
  .workflow-item.active { border-color: #3b82f6; background: #eff6ff; }
  .workflow-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
  .workflow-name { font-weight: 600; font-size: 16px; }
  .workflow-desc { color: #6b7280; font-size: 13px; margin-bottom: 10px; }
  .workflow-meta { display: flex; gap: 8px; font-size: 12px; color: #6b7280; }
  .meta-item { background: #f9fafb; padding: 2px 8px; border-radius: 4px; }
  .footer { text-align: center; color: #9ca3af; font-size: 12px; margin-top: 24px; }
  .toast { position: fixed; top: 20px; right: 20px; padding: 12px 20px; border-radius: 8px; color: #fff; font-size: 14px; opacity: 0; transition: opacity 0.3s; z-index: 1000; }
  .toast.show { opacity: 1; }
  .toast.success { background: #22c55e; }
  .toast.error { background: #ef4444; }
  .rules-hint { color: #6b7280; font-size: 13px; margin-bottom: 12px; line-height: 1.6; }
  #rules-text, #ar-text { width: 100%; height: clamp(420px, 62vh, 780px); padding: 14px; border: 1px solid #d1d5db; border-radius: 8px;
                font-family: "Cascadia Mono", Consolas, "Courier New", monospace; font-size: 13px;
                line-height: 1.65; resize: vertical; outline: none; background: #fbfbfd; }
  #rules-text:focus, #ar-text:focus { border-color: #3b82f6; background: #fff; }
  .rules-version-bar { display: flex; align-items: center; gap: 8px; margin: 0 0 10px; flex-wrap: wrap; }
  .rules-version-bar select, .rules-version-bar input { padding: 6px 10px; border: 1px solid #d1d5db;
                border-radius: 6px; font-size: 13px; background: #fff; outline: none; }
  .rules-version-bar select { min-width: 220px; max-width: 360px; }
  .rules-version-bar input { width: 220px; }
  .rules-version-bar select:focus, .rules-version-bar input:focus { border-color: #3b82f6; }
  .rules-vlabel { font-size: 13px; color: #374151; }
  .rules-actions { display: flex; align-items: center; gap: 10px; margin-top: 12px; flex-wrap: wrap; }
  .btn { padding: 8px 18px; border-radius: 8px; border: 1px solid #d1d5db; background: #fff;
         font-size: 14px; cursor: pointer; transition: all .15s; }
  .btn:hover { border-color: #9ca3af; background: #f9fafb; }
  .btn-primary { background: #3b82f6; border-color: #3b82f6; color: #fff; font-weight: 600; }
  .btn-primary:hover { background: #2563eb; border-color: #2563eb; }
  .rules-meta { font-size: 12px; color: #6b7280; margin-left: auto; }
  .switch { position: relative; display: inline-block; width: 44px; height: 24px; flex: none; }
  .switch input { opacity: 0; width: 0; height: 0; }
  .switch .slider { position: absolute; cursor: pointer; inset: 0; background: #cbd5e1;
                    border-radius: 999px; transition: .2s; }
  .switch .slider::before { content: ""; position: absolute; width: 18px; height: 18px; left: 3px;
                            top: 3px; background: #fff; border-radius: 50%; transition: .2s; }
  .switch input:checked + .slider { background: #22c55e; }
  .switch input:checked + .slider::before { transform: translateX(20px); }
  .enh-state { font-size: 12px; color: #6b7280; }
  .comfy-form { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; font-size: 14px; }
  .comfy-form label { min-width: 64px; color: #6b7280; }
  .comfy-form input { flex: 1; padding: 8px 12px; border: 1px solid #d1d5db; border-radius: 8px;
                      font-size: 14px; outline: none; }
  .comfy-form input:focus { border-color: #3b82f6; }
</style>
</head>
<body>
<div class="container">
  <h1>__ICON__ __TITLE__</h1>
  <p class="subtitle">__SUBTITLE__</p>
  <div class="card">
    <div style="display:flex;align-items:center;gap:10px;font-size:14px;flex-wrap:wrap;">
      <span>__TXT_current_pipeline__</span>
      <span id="current-name" class="badge badge-active">加载中...</span>
      <span id="backend-badge" class="badge badge-runninghub">检测中...</span>
      <span style="margin-left:auto;display:inline-flex;align-items:center;gap:6px;font-size:12px;color:#6b7280;">
        <span class="dot dot-grey" id="comfy-dot"></span>
        <span id="comfy-text">连接检测中...</span>
      </span>
    </div>
  </div>
  __COMFY_CARD__
  __RULES_CARD__
  __LONG_VIDEO_CARD__
  <p class="footer">__FOOTER__</p>
  <p class="footer"><a href="http://127.0.0.1:8010/" target="_blank" rel="noreferrer" style="color:#3b82f6;text-decoration:none">打开统一控制台（8010）· 端口 / 工作流 / 模板 / 诊断</a></p>
</div>
<div class="toast" id="toast"></div>
<script>
async function api(path, opts={}) {
  const r = await fetch(path, { headers: {'Content-Type':'application/json'}, ...opts });
  return r.json();
}
function showToast(msg, type='success') {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.className = 'toast show ' + type;
  setTimeout(() => t.className = 'toast', 2000);
}
async function refresh() {
  const data = await api('/api/status');
  document.getElementById('current-name').textContent = data.active_workflow || '无';
  const isLocal = data.backend === 'comfyui';
  const badge = document.getElementById('backend-badge');
  badge.textContent = isLocal ? 'ComfyUI 本地' : 'RunningHub 云端';
  badge.className = 'badge ' + (isLocal ? 'badge-comfyui' : 'badge-runninghub');
  const dot = document.getElementById('comfy-dot');
  const ctext = document.getElementById('comfy-text');
  if (isLocal) {
    dot.className = 'dot ' + (data.comfyui_available ? 'dot-green' : 'dot-red');
    ctext.textContent = data.comfyui_available ? 'ComfyUI 在线' : ('离线: ' + (data.comfyui_error || ''));
  } else {
    dot.className = 'dot dot-grey';
    ctext.textContent = '云端链路（不经过 ComfyUI）';
  }
}
refresh();
setInterval(refresh, 5000);
__COMFY_JS__
__RULES_JS__
__LONG_VIDEO_JS__
</script>
</body>
</html>"""


COMFY_CARD_HTML = r"""
  <div class="card">
    <h2 style="font-size:16px; margin-bottom:10px;">__TXT_comfy_title__</h2>
    <p class="rules-hint">
      __TXT_comfy_hint__
    </p>
    <div class="comfy-form">
      <label>__TXT_comfy_addr__</label>
      <input id="comfy-host" placeholder="127.0.0.1" spellcheck="false">
      <label style="min-width:auto;">__TXT_comfy_port__</label>
      <input id="comfy-port" placeholder="8188" style="max-width:120px;" spellcheck="false">
    </div>
    <div class="comfy-form">
      <label>__TXT_comfy_dir__</label>
      <input id="comfy-dir" placeholder="F:\X\sd\ComfyUI_windows_portable" spellcheck="false">
    </div>
    <div class="rules-actions">
      <button class="btn btn-primary" onclick="saveComfy()">__TXT_comfy_save__</button>
      <button class="btn" onclick="testComfy()">__TXT_comfy_test__</button>
      <span class="rules-meta" id="comfy-meta"></span>
    </div>
  </div>
"""

COMFY_JS = """
function setComfyMeta(text, color) {
  const el = document.getElementById('comfy-meta');
  el.textContent = text;
  el.style.color = color || '#6b7280';
}
async function loadComfy() {
  const r = await api('/api/comfyui');
  document.getElementById('comfy-host').value = r.host || '';
  document.getElementById('comfy-port').value = r.port || '';
  document.getElementById('comfy-dir').value = r.dir || '';
  if (r.available) { setComfyMeta('在线 ' + r.url, '#16a34a'); }
  else { setComfyMeta('离线 ' + (r.error || ''), '#ef4444'); }
}
async function testComfy() {
  const host = document.getElementById('comfy-host').value.trim();
  const port = document.getElementById('comfy-port').value.trim();
  setComfyMeta('测试中...');
  const r = await api('/api/comfyui/test', { method:'POST', body: JSON.stringify({ host, port }) });
  if (r.ok) { setComfyMeta('连接成功 ' + r.url, '#16a34a'); showToast('ComfyUI 连接成功'); }
  else { setComfyMeta('连接失败', '#ef4444'); showToast(r.error || '连接失败', 'error'); }
}
async function saveComfy() {
  const host = document.getElementById('comfy-host').value.trim();
  const port = document.getElementById('comfy-port').value.trim();
  const dir = document.getElementById('comfy-dir').value.trim();
  const r = await api('/api/comfyui/save', { method:'POST', body: JSON.stringify({ host, port, dir }) });
  if (r.ok) { showToast(r.warn || ('已保存: ' + r.url)); await loadComfy(); refresh(); }
  else { showToast(r.error || '保存失败', 'error'); }
}
loadComfy();
"""


RULES_CARD_HTML = """
  <div class="card">
    <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;flex-wrap:wrap;">
      <h2 style="font-size:16px;">__TXT_rules_title__ · __SCOPE_LABEL__ (<span id="rules-file">__RULES_FILE__</span>)</h2>
      <label class="switch" title="提示词优化开关">
        <input type="checkbox" id="enh-toggle" onchange="toggleEnhancer(this.checked)">
        <span class="slider"></span>
      </label>
      <span class="enh-state" id="enh-state">读取中...</span>
    </div>
    <p class="rules-hint">
      __TXT_rules_hint__
    </p>
    __ENGINE_ROW__
    <div class="rules-version-bar">
      <span class="rules-vlabel">__TXT_rules_template__</span>
      <select id="rules-version-select" title="选择提示词模板" onchange="pickRulesVersion()">
      </select>
      <button class="btn" onclick="addRulesVersion()">__TXT_rules_add__</button>
      <button class="btn" onclick="deleteRulesVersion()">__TXT_rules_delete__</button>
      <button class="btn" onclick="renameRulesVersion()">__TXT_rules_rename__</button>
      <button class="btn" onclick="restoreDefault()">__TXT_rules_restore__</button>
    </div>
    <textarea id="rules-text" spellcheck="false" placeholder="加载中..."></textarea>
    <div class="rules-actions">
      <button class="btn btn-primary" onclick="saveRules()">__TXT_rules_save__</button>
      <button class="btn" onclick="clearPromptCache()" title="__TXT_cache_clear_hint__">__TXT_cache_clear__</button>
      <span class="rules-meta" id="cache-meta"></span>
      <span class="rules-meta" id="rules-meta"></span>
    </div>
  </div>
"""

RULES_ENGINE_ROW_HTML = """
    <div style="display:flex;align-items:center;gap:10px;margin:0 0 10px;flex-wrap:wrap;">
      <span style="font-size:13px;color:#374151;">__TXT_engine_label__</span>
      <select id="enh-engine" onchange="setEnhEngine(this.value)"
              style="padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;background:#fff;">
        <option value="runninghub">__TXT_engine_cloud__</option>
        <option value="comfyui">__TXT_engine_local__</option>
        <option value="lmstudio">__TXT_engine_lmstudio__</option>
      </select>
      <span class="rules-meta" id="engine-hint">__TXT_engine_hint__</span>
    </div>
    <div id="lmstudio-row" style="display:none;align-items:center;gap:10px;margin:0 0 10px;flex-wrap:wrap;">
      <span style="font-size:13px;color:#374151;">__TXT_lmstudio_url__</span>
      <input id="lmstudio-url" type="text" placeholder="http://127.0.0.1:1234/v1"
             style="padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;width:240px;">
      <span style="font-size:13px;color:#374151;">__TXT_lmstudio_model__</span>
      <input id="lmstudio-model" type="text" placeholder="__TXT_lmstudio_model_ph__"
             style="padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;width:200px;">
      <label style="display:flex;align-items:center;gap:6px;font-size:13px;color:#374151;">
        <input type="checkbox" id="lmstudio-unload" checked> __TXT_lmstudio_unload__
      </label>
      <button class="btn" onclick="saveLmStudio()">__TXT_lmstudio_save__</button>
      <span class="rules-meta">__TXT_lmstudio_hint__</span>
    </div>
    <div style="display:flex;align-items:center;gap:10px;margin:0 0 10px;flex-wrap:wrap;">
      <span style="font-size:13px;color:#374151;">__TXT_model_label__</span>
      <select id="enh-model" onchange="setEnhModel(this.value)"
              style="padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;background:#fff;">
        <option value="deepseek/deepseek-v4.1-flash">DeepSeek V4.1 Flash · 默认</option>
        <option value="bytedance/doubao-seed-2.1-pro">Doubao Seed 2.1 Pro</option>
        <option value="bytedance/doubao-seed-2.1-turbo">Doubao Seed 2.1 Turbo · 更快</option>
      </select>
      <span class="rules-meta" id="model-hint">__TXT_model_hint__</span>
    </div>
"""

LOCAL_MODE_CARD_HTML = """
  <div class="card">
    <h2>__MODE_CARD_TITLE__ <span class="badge">__MODE_CARD_BADGE__</span></h2>
    <p class="rules-hint">__MODE_CARD_HINT__</p>
    __MODE_CARD_DEPLOY__
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
      <span style="font-size:13px;color:#374151;">__TXT_video_mode_label__</span>
      <select id="local-mode" onchange="setLocalMode(this.value)"
              style="padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;background:#fff;">
__VIDEO_MODE_OPTIONS__
      </select>
    </div>
    <span class="rules-meta" id="local-mode-hint" style="display:block;margin-top:6px;"></span>
    __WAN3_CARD__

    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:12px;">
      <span style="font-size:13px;color:#374151;">__TXT_upscale_label__</span>
      <select id="local-upscale" onchange="setUpscale(this.value)"
              style="padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;background:#fff;">
__UPSCALE_OPTIONS__
      </select>
    </div>
    <span class="rules-meta" style="display:block;margin-top:6px;">__TXT_upscale_hint__</span>

    <div id="upscale-params" style="display:none;margin-top:10px;padding-top:10px;border-top:1px dashed #e5e7eb;">

      <div id="rtx-params" class="upscale-param-group" style="display:none;">
        <div class="rules-meta" style="display:block;margin-bottom:6px;">__TXT_up_rtx_hint__</div>
        <div style="display:flex;gap:18px;flex-wrap:wrap;margin-bottom:8px;">
          <label style="display:flex;align-items:center;gap:6px;font-size:13px;color:#374151;cursor:pointer;">
            <input id="rtx-interp" type="checkbox" data-up="interp" onchange="upscaleParamChanged()"> __TXT_up_rtx_interp__
          </label>
          <label style="display:flex;align-items:center;gap:6px;font-size:13px;color:#374151;cursor:pointer;">
            <input id="rtx-sr" type="checkbox" data-up="sr" onchange="upscaleParamChanged()"> __TXT_up_rtx_sr__
          </label>
        </div>

        <div id="rtx-interp-box" style="display:none;margin-bottom:10px;">
          <div class="rules-meta" style="display:block;margin-bottom:6px;">__TXT_up_rtx_interp_title__</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px 14px;">
            <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_generation_type__
              <select data-up="generation_type" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
                <option value="frame rate multiplier">frame rate multiplier（帧率倍数）</option>
                <option value="specific timestep">specific timestep（指定时间点）</option>
              </select>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_generation_type_hint__</span>
            </label>
            <label id="rtx-multiplier-wrap" style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_multiplier__
              <div style="display:flex;align-items:center;gap:8px;">
                <input data-up-range="multiplier" type="range" min="2" max="16" step="1" value="2" oninput="upRangeInput('multiplier',this.value)" onchange="upscaleParamChanged()" style="flex:1;min-width:90px;accent-color:#2563eb;">
                <input data-up="multiplier" type="number" min="2" max="16" step="1" onchange="upNumberInput('multiplier',this.value)" style="width:64px;padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
              </div>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_multiplier_hint__</span>
            </label>
            <label id="rtx-timestep-wrap" style="display:none;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_timestep__
              <div style="display:flex;align-items:center;gap:8px;">
                <input data-up-range="timestep" type="range" min="0.01" max="0.99" step="0.01" value="0.5" oninput="upRangeInput('timestep',this.value)" onchange="upscaleParamChanged()" style="flex:1;min-width:90px;accent-color:#2563eb;">
                <input data-up="timestep" type="number" min="0.01" max="0.99" step="0.01" onchange="upNumberInput('timestep',this.value)" style="width:64px;padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
              </div>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_timestep_hint__</span>
            </label>
            <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_interp_mode__
              <select data-up="interp_mode" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
                <option>LOW</option><option>MEDIUM</option><option>HIGH</option>
              </select>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_interp_mode_hint__</span>
            </label>
            <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_interp_encoding__
              <select data-up="interp_encoding" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
                <option>8-bit RGB</option><option>10-bit RGB (RGB10A2)</option>
              </select>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_encoding_hint__</span>
            </label>
          </div>
          <div style="display:flex;gap:18px;flex-wrap:wrap;margin-top:6px;">
            <label style="display:flex;flex-direction:column;gap:2px;font-size:12px;color:#4b5563;cursor:pointer;">
              <span style="display:flex;align-items:center;gap:6px;"><input type="checkbox" data-up="automatic_shot_change_detection" onchange="upscaleParamChanged()"> __TXT_up_auto_shot__</span>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_auto_shot_hint__</span>
            </label>
            <label style="display:flex;flex-direction:column;gap:2px;font-size:12px;color:#4b5563;cursor:pointer;">
              <span style="display:flex;align-items:center;gap:6px;"><input type="checkbox" data-up="shot_change" onchange="upscaleParamChanged()"> __TXT_up_shot_change__</span>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_shot_change_hint__</span>
            </label>
          </div>
        </div>

        <div id="rtx-sr-box" style="display:none;">
          <div class="rules-meta" style="display:block;margin-bottom:6px;">__TXT_up_rtx_sr_title__</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px 14px;">
            <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_resize_type__
              <select data-up="resize_type" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
                <option value="scale by multiplier">scale by multiplier（按倍数）</option>
                <option value="target dimensions">target dimensions（目标尺寸）</option>
              </select>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_resize_type_hint__</span>
            </label>
            <label id="rtx-scale-wrap" style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_rtx_scale__
              <div style="display:flex;align-items:center;gap:8px;">
                <input data-up-range="scale" type="range" min="1" max="4" step="0.01" value="2" oninput="upRangeInput('scale',this.value)" onchange="upscaleParamChanged()" style="flex:1;min-width:90px;accent-color:#2563eb;">
                <input data-up="scale" type="number" min="1" max="4" step="0.01" onchange="upNumberInput('scale',this.value)" style="width:64px;padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
              </div>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_rtx_scale_hint__</span>
            </label>
            <label id="rtx-width-wrap" style="display:none;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_width__
              <input data-up="width" type="number" min="64" max="8192" step="8" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_width_hint__</span>
            </label>
            <label id="rtx-height-wrap" style="display:none;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_height__
              <input data-up="height" type="number" min="64" max="8192" step="8" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_height_hint__</span>
            </label>
            <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_quality__
              <select data-up="quality" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
                <option>BICUBIC</option><option>LOW</option><option>MEDIUM</option><option>HIGH</option><option>ULTRA</option>
                <option>DENOISE_LOW</option><option>DENOISE_MEDIUM</option><option>DENOISE_HIGH</option><option>DENOISE_ULTRA</option>
                <option>DEBLUR_LOW</option><option>DEBLUR_MEDIUM</option><option>DEBLUR_HIGH</option><option>DEBLUR_ULTRA</option>
                <option>HIGHBITRATE_LOW</option><option>HIGHBITRATE_MEDIUM</option><option>HIGHBITRATE_HIGH</option><option>HIGHBITRATE_ULTRA</option>
                <option>STREAMING_MEDIUM</option><option>STREAMING_ULTRA</option>
              </select>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_quality_hint__</span>
            </label>
            <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_strength__
              <div style="display:flex;align-items:center;gap:8px;">
                <input data-up-range="strength" type="range" min="0" max="1" step="0.01" value="1" oninput="upRangeInput('strength',this.value)" onchange="upscaleParamChanged()" style="flex:1;min-width:90px;accent-color:#2563eb;">
                <input data-up="strength" type="number" min="0" max="1" step="0.01" onchange="upNumberInput('strength',this.value)" style="width:64px;padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
              </div>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_strength_hint__</span>
            </label>
            <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_sr_encoding__
              <select data-up="sr_encoding" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
                <option>8-bit RGB</option><option>10-bit RGB (RGB10A2)</option>
              </select>
              <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_encoding_hint__</span>
            </label>
          </div>
        </div>
      </div>

      <div id="seedvr2-params" class="upscale-param-group" style="display:none;">
        <div class="rules-meta" style="display:block;margin-bottom:6px;">__TXT_up_seedvr2_hint__</div>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px 14px;">
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_seedvr2_model__
            <select data-up="model" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
              <option value="3b">3B</option><option value="7b">7B</option>
            </select>
            <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_seedvr2_model_hint__</span>
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_seedvr2_scale__
            <div style="display:flex;align-items:center;gap:8px;">
              <input data-up-range="scale" type="range" min="1" max="4" step="0.01" value="2" oninput="upRangeInput('scale',this.value)" onchange="upscaleParamChanged()" style="flex:1;min-width:90px;accent-color:#2563eb;">
              <input data-up="scale" type="number" min="1" max="4" step="0.01" onchange="upNumberInput('scale',this.value)" style="width:64px;padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
            </div>
            <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_seedvr2_scale_hint__</span>
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_color_correction__
            <select data-up="color_correction" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
              <option value="lab">lab</option><option value="wavelet">wavelet</option>
              <option value="adain">adain</option><option value="none">none</option>
            </select>
            <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_color_correction_hint__</span>
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_temporal_overlap__
            <div style="display:flex;align-items:center;gap:8px;">
              <input data-up-range="temporal_overlap" type="range" min="0" max="32" step="1" value="5" oninput="upRangeInput('temporal_overlap',this.value)" onchange="upscaleParamChanged()" style="flex:1;min-width:90px;accent-color:#2563eb;">
              <input data-up="temporal_overlap" type="number" min="0" max="16384" step="1" onchange="upNumberInput('temporal_overlap',this.value)" style="width:72px;padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
            </div>
            <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_temporal_overlap_hint__</span>
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_chunking_mode__
            <select data-up="chunking_mode" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
              <option value="auto">auto</option><option value="manual">manual</option>
            </select>
            <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_chunking_mode_hint__</span>
          </label>
          <label id="seedvr2-frames-wrap" style="display:none;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_frames_per_chunk__
            <input data-up="frames_per_chunk" type="number" min="1" max="16384" step="4" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
            <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_frames_per_chunk_hint__</span>
          </label>
        </div>
      </div>

      <div id="relayvsr-params" class="upscale-param-group" style="display:none;">
        <div class="rules-meta" style="display:block;margin-bottom:6px;">__TXT_up_relayvsr_hint__</div>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px 14px;">
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_relay_variant__
            <select data-up="variant" onchange="upscaleParamChanged()" style="padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
              <option value="2x">2×</option><option value="4x">4×</option>
            </select>
            <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_relay_variant_hint__</span>
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:#4b5563;">__TXT_up_relay_detail__
            <div style="display:flex;align-items:center;gap:8px;">
              <input data-up-range="detail" type="range" min="0" max="1" step="0.01" value="1" oninput="upRangeInput('detail',this.value)" onchange="upscaleParamChanged()" style="flex:1;min-width:90px;accent-color:#2563eb;">
              <input data-up="detail" type="number" min="0" max="1" step="0.01" onchange="upNumberInput('detail',this.value)" style="width:64px;padding:5px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:12px;background:#fff;">
            </div>
            <span style="font-size:11px;color:#9ca3af;line-height:1.35;">__TXT_up_relay_detail_hint__</span>
          </label>
        </div>
      </div>
    </div>
  </div>
"""

WAN3_CARD_HTML = """
    <div id="wan3-card" style="display:none;margin-top:12px;padding-top:12px;border-top:1px dashed #e5e7eb;">
      <label style="display:flex;align-items:center;gap:6px;font-size:13px;color:#374151;cursor:pointer;">
        <input id="wan3-ignore" type="checkbox" onchange="setWan3Ignore(this.checked)">
        __TXT_wan3_ignore__
      </label>
      <span class="rules-meta" style="display:block;margin-top:6px;">__TXT_wan3_ignore_hint__</span>
    </div>
"""

LOCAL_MODE_JS = """
const LOCAL_MODE_LABELS = __MODE_LABELS__;
const LOCAL_UPSCALE_LABELS = __UPSCALE_LABELS__;
const MODE_HINTS = __MODE_HINTS__;
function setLocalModeHint(mode) {
  const el = document.getElementById('local-mode-hint');
  if (!el) return;
  el.textContent = MODE_HINTS[mode] || '';
}
function selectorDims(mp) {
  const aspect = 16 / 9, multiple = 32;
  const total = Math.max(0.000001, Number(mp)) * 1024 * 1024;
  return [
    Math.max(multiple, Math.round(Math.sqrt(total * aspect) / multiple) * multiple),
    Math.max(multiple, Math.round(Math.sqrt(total / aspect) / multiple) * multiple)
  ];
}
const WAN3_MODE = 'updream_wan3.0';
function toggleWan3Card(mode) {
  const el = document.getElementById('wan3-card');
  if (el) el.style.display = (mode === WAN3_MODE) ? 'block' : 'none';
}
async function setWan3Ignore(checked) {
  const r = await api('/api/updream-wan3', { method:'POST', body: JSON.stringify({ ignore_resolution: checked }) });
  if (r.ok) {
    showToast(checked ? '已忽略 UPdream 分辨率：固定 480P 生成，完成后强制 RunningHub 超分'
                      : '已按 UPdream 传入的分辨率生成，超分沿用全局设置');
  } else {
    const cb = document.getElementById('wan3-ignore');
    if (cb) cb.checked = !checked;
    showToast(r.error || '设置失败', 'error');
  }
}
async function initWan3() {
  const el = document.getElementById('wan3-card');
  if (!el) return;
  try {
    const s = await api('/api/status');
    const cfg = s.updream_wan3 || {};
    const cb = document.getElementById('wan3-ignore');
    if (cb) cb.checked = !!cfg.ignore_resolution;
    const sel = document.getElementById('local-mode');
    toggleWan3Card(sel ? sel.value : '');
  } catch (e) {}
}
document.addEventListener('DOMContentLoaded', initWan3);
function updateUserMpHint() {
  const el = document.getElementById('user-mp-hint');
  const input = document.getElementById('user-mp');
  if (!el || !input) return;
  const mp = parseFloat(input.value);
  if (!isFinite(mp) || mp < 0.1 || mp > 4) {
    el.textContent = '请输入 0.1–4.0 之间的 megapixels';
    return;
  }
  const d = selectorDims(mp);
  const ignore = document.getElementById('user-mp-ignore');
  el.textContent = mp + 'MP → ' + d[0] + '×' + d[1] + '（16:9，multiple=32）'
    + (ignore && ignore.checked ? ' · 已忽略 updream 分辨率' : ' · 未勾选忽略：按 updream 480P/720P/1080P 档位生效');
}
async function saveUserMp(showOk) {
  const input = document.getElementById('user-mp');
  const ignore = document.getElementById('user-mp-ignore');
  const mp = input ? parseFloat(input.value) : 0.98;
  const r = await api('/api/local-user-mp', { method:'POST', body: JSON.stringify({
    megapixels: mp, ignore_resolution: ignore ? !!ignore.checked : true }) });
  if (r.ok) {
    if (input) input.value = r.megapixels;
    updateUserMpHint();
    if (showOk) showToast('megapixels 已设为 ' + r.megapixels + 'MP，下一个任务生效');
  } else {
    showToast(r.error || '设置失败', 'error');
  }
}
function syncUserMpRange(v) {
  const input = document.getElementById('user-mp');
  if (input) input.value = v;
  updateUserMpHint();
}
function syncUserMpNumber(v) {
  const range = document.getElementById('user-mp-range');
  const mp = parseFloat(v);
  if (range && isFinite(mp)) range.value = Math.max(0.2, Math.min(0.98, mp));
}
function setUserMp(v) {
  syncUserMpNumber(v);
  saveUserMp(true);
}
function setUserMpIgnore(checked) {
  saveUserMp(false).then(function(){
    showToast(checked ? '已忽略 updream 分辨率，只用手动 megapixels'
                      : '已按 updream 分辨率档位（480P/720P/1080P）');
  });
}
async function initUserMp() {
  try {
    const s = await api('/api/status');
    const input = document.getElementById('user-mp');
    const range = document.getElementById('user-mp-range');
    const ignore = document.getElementById('user-mp-ignore');
    if (input && s.local_user_megapixels != null) input.value = s.local_user_megapixels;
    if (range && s.local_user_megapixels != null) {
      range.value = Math.max(0.2, Math.min(0.98, s.local_user_megapixels));
    }
    if (ignore) ignore.checked = !!s.local_ignore_resolution;
    updateUserMpHint();
  } catch (e) {}
}

let UPSCALE_PARAMS = {};
let UPSCALE_MODE = 'off';
function upGroup(mode) { return document.getElementById(mode + '-params'); }
function upEl(key, mode) {
  const g = upGroup(mode || UPSCALE_MODE);
  return g ? g.querySelector('[data-up="' + key + '"]') : null;
}
function renderUpscaleParams(mode) {
  UPSCALE_MODE = mode || 'off';
  const box = document.getElementById('upscale-params');
  if (box) box.style.display = (UPSCALE_MODE === 'off') ? 'none' : 'block';
  ['rtx', 'seedvr2', 'relayvsr'].forEach(function(m){
    const g = upGroup(m);
    if (g) g.style.display = (m === UPSCALE_MODE) ? 'block' : 'none';
  });
  const g = upGroup(UPSCALE_MODE);
  const p = UPSCALE_PARAMS[UPSCALE_MODE] || {};
  if (g) {
    Object.keys(p).forEach(function(k){
      const el = g.querySelector('[data-up="' + k + '"]');
      const range = g.querySelector('[data-up-range="' + k + '"]');
      if (el) {
        if (el.type === 'checkbox') el.checked = !!p[k];
        else el.value = p[k];
      }
      if (range) {
        const lo = parseFloat(range.min), hi = parseFloat(range.max);
        range.value = Math.max(lo, Math.min(hi, Number(p[k])));
      }
    });
  }
  updateUpscaleParamVisibility();
}
function upRangeInput(key, val) {
  const g = upGroup(UPSCALE_MODE);
  const num = g && g.querySelector('[data-up="' + key + '"]');
  if (num) num.value = val;
}
function upNumberInput(key, val) {
  const g = upGroup(UPSCALE_MODE);
  const range = g && g.querySelector('[data-up-range="' + key + '"]');
  const n = parseFloat(val);
  if (range && isFinite(n)) {
    range.value = Math.max(parseFloat(range.min), Math.min(parseFloat(range.max), n));
  }
  upscaleParamChanged();
}
function readUpscaleParams() {
  const out = {};
  const g = upGroup(UPSCALE_MODE);
  if (!g) return out;
  g.querySelectorAll('[data-up]').forEach(function(el){
    if (el.type === 'checkbox') out[el.dataset.up] = el.checked;
    else if (el.type === 'number') out[el.dataset.up] = parseFloat(el.value);
    else out[el.dataset.up] = el.value;
  });
  return out;
}
function updateUpscaleParamVisibility() {
  const rtx = upGroup('rtx');
  const gen = rtx && rtx.querySelector('[data-up="generation_type"]');
  const multWrap = document.getElementById('rtx-multiplier-wrap');
  const tsWrap = document.getElementById('rtx-timestep-wrap');
  const isTs = gen && gen.value === 'specific timestep';
  if (multWrap) multWrap.style.display = isTs ? 'none' : 'flex';
  if (tsWrap) tsWrap.style.display = isTs ? 'flex' : 'none';
  const rt = rtx && rtx.querySelector('[data-up="resize_type"]');
  const scaleWrap = document.getElementById('rtx-scale-wrap');
  const wWrap = document.getElementById('rtx-width-wrap');
  const hWrap = document.getElementById('rtx-height-wrap');
  const isTarget = rt && rt.value === 'target dimensions';
  if (scaleWrap) scaleWrap.style.display = isTarget ? 'none' : 'flex';
  if (wWrap) wWrap.style.display = isTarget ? 'flex' : 'none';
  if (hWrap) hWrap.style.display = isTarget ? 'flex' : 'none';
  const sd = upGroup('seedvr2');
  const chunk = sd && sd.querySelector('[data-up="chunking_mode"]');
  const fWrap = document.getElementById('seedvr2-frames-wrap');
  if (fWrap) fWrap.style.display = (chunk && chunk.value === 'manual') ? 'flex' : 'none';
  const interp = document.getElementById('rtx-interp');
  const sr = document.getElementById('rtx-sr');
  const iBox = document.getElementById('rtx-interp-box');
  const sBox = document.getElementById('rtx-sr-box');
  if (iBox) iBox.style.display = (interp && interp.checked) ? 'block' : 'none';
  if (sBox) sBox.style.display = (sr && sr.checked) ? 'block' : 'none';
}
async function saveUpscaleParams() {
  if (UPSCALE_MODE === 'off') return;
  const params = readUpscaleParams();
  const r = await api('/api/local-upscale', { method:'POST', body: JSON.stringify({ mode: UPSCALE_MODE, params }) });
  if (r.ok) {
    UPSCALE_PARAMS = r.all_params || UPSCALE_PARAMS;
  } else {
    showToast(r.error || '保存失败', 'error');
  }
}
function upscaleParamChanged() {
  updateUpscaleParamVisibility();
  saveUpscaleParams();
}
async function setUpscale(mode) {
  const r = await api('/api/local-upscale', { method:'POST', body: JSON.stringify({ mode }) });
  if (r.ok) {
    UPSCALE_PARAMS = r.all_params || UPSCALE_PARAMS;
    renderUpscaleParams(r.mode);
    showToast('超分已设为 ' + (LOCAL_UPSCALE_LABELS[r.mode] || r.mode));
  } else {
    showToast(r.error || '切换失败', 'error');
  }
}
async function initUpscale() {
  try {
    const s = await api('/api/status');
    const el = document.getElementById('local-upscale');
    if (el && s.local_upscale) el.value = s.local_upscale;
    UPSCALE_PARAMS = s.local_upscale_params || {};
    renderUpscaleParams(s.local_upscale || 'off');
  } catch (e) {}
}
document.addEventListener('DOMContentLoaded', initUpscale);
document.addEventListener('DOMContentLoaded', initUserMp);
async function setLocalMode(mode) {
  const r = await api('/api/local-mode', { method:'POST', body: JSON.stringify({ mode }) });
  if (r.ok) {
    const label = LOCAL_MODE_LABELS[mode] || mode;
    showToast('已切换：' + label + '，下一个任务生效');
    setLocalModeHint(mode);
    toggleWan3Card(mode);
  } else {
    showToast(r.error || '切换失败', 'error');
  }
}
(function(){
  const s = document.getElementById('local-mode');
  if (s) { s.value = '__MODE__'; setLocalModeHint(s.value); toggleWan3Card(s.value); }
})();
"""

CLOUD_IMAGE_CARD_HTML = """
  <div class="card">
    <h2>__TXT_cloud_image_title__ <span class="badge">8002</span></h2>
    <p class="rules-hint">
      __TXT_cloud_image_hint__
    </p>
  </div>
"""

IMAGE_MODE_CARD_HTML = """
  <div class="card">
    <h2>__TXT_image_mode_title__ <span class="badge">8004</span></h2>
    <p class="rules-hint">
      __TXT_image_mode_hint__
    </p>
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
      <span style="font-size:13px;color:#374151;">__TXT_image_mode_label__</span>
      <select id="image-mode" onchange="setImageMode(this.value)"
              style="padding:6px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;background:#fff;">
        <option value="standard">__TXT_image_mode_standard__</option>
        <option value="fast">__TXT_image_mode_fast__</option>
        <option value="qwen">__TXT_image_mode_qwen__</option>
      </select>
      <span class="rules-meta" id="image-mode-hint"></span>
    </div>
  </div>
"""

IMAGE_MODE_JS = """
function setImageModeHint(mode) {
  const el = document.getElementById('image-mode-hint');
  if (!el) return;
  el.textContent = {
    standard: 'p-h3-image 8 步，质量最稳',
    fast: 'p-h3-image 6 步蒸馏，约快 25%',
    qwen: 'Qwen 2.1 Turbo 无审查：8 步，文生图 / 图片编辑'
  }[mode] || '';
}
async function setImageMode(mode) {
  const r = await api('/api/local-image-mode', { method:'POST', body: JSON.stringify({ mode }) });
  if (r.ok) {
    const label = {
      standard: 'p-h3-image 标准 8 步', fast: 'p-h3-image 快速 6 步',
      qwen: 'Qwen 2.1 Turbo'
    }[mode] || mode;
    showToast('已切换：' + label + '，下一个任务生效');
    setImageModeHint(mode);
  } else {
    showToast(r.error || '切换失败', 'error');
  }
}
(function(){
  const s = document.getElementById('image-mode');
  if (s) { s.value = '__MODE__'; setImageModeHint(s.value); }
})();
"""

RULES_JS = """
const RULE_SCOPE = '__SCOPE__';
function setRulesMeta(text, isError) {
  const el = document.getElementById('rules-meta');
  el.textContent = text;
  el.style.color = isError ? '#ef4444' : '#6b7280';
}
function setEnhState(on) {
  const el = document.getElementById('enh-state');
  el.textContent = on ? '优化已开启' : '优化已关闭（原文直出）';
  el.style.color = on ? '#16a34a' : '#6b7280';
}
async function toggleEnhancer(on) {
  const r = await api('/api/enhancer/toggle', { method:'POST', body: JSON.stringify({ scope: RULE_SCOPE, enabled: on }) });
  if (r.ok) {
    setEnhState(!!r.enabled);
    showToast(r.enabled ? '已开启提示词优化' : '已关闭提示词优化');
  } else {
    document.getElementById('enh-toggle').checked = !on;
    showToast(r.error || '切换失败', 'error');
  }
}
async function clearPromptCache() {
  const r = await api('/api/prompt-cache/clear', { method:'POST', body: JSON.stringify({}) });
  const el = document.getElementById('cache-meta');
  if (r.ok) {
    if (el) el.textContent = `已清空 ${r.cleared || 0} 条`;
    showToast(`提示词缓存已清空（${r.cleared || 0} 条）`);
  } else {
    showToast(r.error || '清空失败', 'error');
  }
}
function setEnhEngineHint(engine) {
  const el = document.getElementById('engine-hint');
  const sel = document.getElementById('enh-model');
  const hint = document.getElementById('model-hint');
  const lmRow = document.getElementById('lmstudio-row');
  const isLocalEngine = engine === 'comfyui' || engine === 'lmstudio';
  if (el) el.textContent = engine === 'comfyui'
    ? '本地 Qwen3-VL，可读参考图；较慢但不联网'
    : (engine === 'lmstudio' ? '本地 LM Studio，直连你本机的 OpenAI 兼容服务' : '云端 RunningHub，质量更稳');
  if (lmRow) lmRow.style.display = engine === 'lmstudio' ? 'flex' : 'none';
  if (sel) { sel.disabled = isLocalEngine; sel.style.opacity = isLocalEngine ? '0.5' : '1'; }
  if (hint) hint.textContent = engine === 'comfyui'
    ? '当前为本地引擎，云端模型不生效'
    : (engine === 'lmstudio' ? '当前为 LM Studio，模型名留空会自动取第一个' : '仅云端引擎使用；本地引擎固定 Qwen3-VL-4B / LM Studio 模型');
}
async function setEnhModel(model) {
  const r = await api('/api/enhancer/model', { method:'POST', body: JSON.stringify({ model }) });
  if (r.ok) showToast('云端优化模型已切换：' + model);
  else { showToast(r.error || '切换失败', 'error'); await loadRules(); }
}
async function setEnhEngine(engine) {
  const r = await api('/api/enhancer/engine', { method:'POST', body: JSON.stringify({ engine }) });
  if (r.ok) {
    setEnhEngineHint(engine);
    const names = { comfyui: '本地 Qwen3-VL', lmstudio: '本地 LM Studio', runninghub: '云端 RunningHub LLM' };
    showToast('优化引擎已切换：' + (names[engine] || engine));
    await loadRules();
  } else {
    showToast(r.error || '切换失败', 'error');
    await loadRules();
  }
}
async function saveLmStudio() {
  const base_url = (document.getElementById('lmstudio-url') || {}).value || '';
  const model = (document.getElementById('lmstudio-model') || {}).value || '';
  const unloadEl = document.getElementById('lmstudio-unload');
  const unload_after = unloadEl ? !!unloadEl.checked : true;
  const r = await api('/api/enhancer/lmstudio', { method:'POST', body: JSON.stringify({ base_url, model, unload_after }) });
  if (r.ok) showToast('LM Studio 配置已保存：' + (r.model || '自动选择模型') + (unload_after ? ' · 用完卸载' : ' · 保持加载'));
  else showToast(r.error || '保存失败', 'error');
}
function fillRulesVersions(list, selected) {
  const sel = document.getElementById('rules-version-select');
  if (!sel) return;
  sel.innerHTML = '';
  (list || []).forEach(function(v) {
    const o = document.createElement('option');
    o.value = v.name;
    o.textContent = v.name + (v.builtin ? ' · 内置' : '') + ' · ' + (v.length || 0) + '字';
    sel.appendChild(o);
  });
  if (selected && Array.from(sel.options).some(function(o) { return o.value === selected; })) {
    sel.value = selected;
  } else if (sel.options.length) {
    sel.selectedIndex = 0;
  }
}
async function loadRulesVersions(selected) {
  const r = await api('/api/rules/versions?scope=' + RULE_SCOPE);
  if (r.ok) fillRulesVersions(r.versions, selected);
}
async function loadRules() {
  const r = await api('/api/rules?scope=' + RULE_SCOPE);
  const ta = document.getElementById('rules-text');
  if (!r.ok) { setRulesMeta(r.error || '读取失败', true); return; }
  ta.value = r.content;
  document.getElementById('enh-toggle').checked = !!r.enabled;
  if (r.file) document.getElementById('rules-file').textContent = r.file;
  setEnhState(!!r.enabled);
  const engSel = document.getElementById('enh-engine');
  if (engSel && r.engine) engSel.value = r.engine;
  const modelSel = document.getElementById('enh-model');
  if (modelSel && r.model) modelSel.value = r.model;
  const lm = r.lmstudio || {};
  const lmUrl = document.getElementById('lmstudio-url');
  const lmModel = document.getElementById('lmstudio-model');
  if (lmUrl) lmUrl.value = lm.base_url || '';
  if (lmModel) lmModel.value = lm.model || '';
  const lmUnload = document.getElementById('lmstudio-unload');
  if (lmUnload) lmUnload.checked = lm.unload_after !== false;
  setEnhEngineHint(r.engine);
  setRulesMeta(`${r.length} 字`);
  await loadRulesVersions(r.version || '');
}
async function pickRulesVersion() {
  const sel = document.getElementById('rules-version-select');
  const name = sel ? sel.value : '';
  if (!name) return;
  const r = await api('/api/rules/version?scope=' + RULE_SCOPE + '&name=' + encodeURIComponent(name));
  if (!r.ok) { showToast(r.error || '读取模板失败', 'error'); return; }
  const use = await api('/api/rules/use-version', {
    method:'POST', body: JSON.stringify({ scope: RULE_SCOPE, name, content: r.content })
  });
  document.getElementById('rules-text').value = r.content;
  if (use.ok) {
    fillRulesVersions(use.versions, name);
    setRulesMeta(`${r.length} 字 · 已应用模板「${r.name}」`);
    showToast('已应用模板「' + r.name + '」');
  } else {
    setRulesMeta(`${r.length} 字 · 已载入模板「${r.name}」，点保存生效`, true);
  }
}
async function saveRules() {
  const sel = document.getElementById('rules-version-select');
  const name = sel ? sel.value : '';
  const content = document.getElementById('rules-text').value;
  if (!content.trim()) { showToast('规则不能为空', 'error'); return; }
  if (!name) {
    const r = await api('/api/rules/save', { method:'POST', body: JSON.stringify({ scope: RULE_SCOPE, content }) });
    if (r.ok) {
      setRulesMeta(`${r.length} 字 · 已保存并生效`);
      showToast('规则已保存并生效');
    } else { showToast(r.error || '保存失败', 'error'); }
    return;
  }
  const sv = await api('/api/rules/save-version', {
    method:'POST', body: JSON.stringify({ scope: RULE_SCOPE, name, content })
  });
  if (!sv.ok) { showToast(sv.error || '保存模板失败', 'error'); return; }
  const use = await api('/api/rules/use-version', {
    method:'POST', body: JSON.stringify({ scope: RULE_SCOPE, name, content })
  });
  if (!use.ok) { showToast(use.error || '应用失败', 'error'); return; }
  fillRulesVersions(use.versions, name);
  setRulesMeta(`${use.length} 字 · 模板「${name}」已保存并生效`);
  showToast('模板「' + name + '」已保存并生效');
}
async function addRulesVersion() {
  const content = document.getElementById('rules-text').value;
  if (!content.trim()) { showToast('规则不能为空', 'error'); return; }
  const name = (prompt('新模板名称（最多 40 字）') || '').trim();
  if (!name) return;
  const sel = document.getElementById('rules-version-select');
  const exists = sel && Array.from(sel.options).some(function(o) { return o.value === name; });
  if (exists && !confirm('模板「' + name + '」已存在，覆盖它？')) return;
  const r = await api('/api/rules/save-version', {
    method:'POST', body: JSON.stringify({ scope: RULE_SCOPE, name, content })
  });
  if (r.ok) {
    fillRulesVersions(r.versions, r.name);
    setRulesMeta(`${r.length} 字 · 已新增模板「${r.name}」，点保存生效`);
    showToast('已新增模板「' + r.name + '」');
  } else { showToast(r.error || '新增失败', 'error'); }
}
async function deleteRulesVersion() {
  const sel = document.getElementById('rules-version-select');
  const name = sel ? sel.value : '';
  if (!name) { showToast('请先在下拉框选择一个模板', 'error'); return; }
  const opt = sel.options[sel.selectedIndex];
  if (opt && opt.textContent.indexOf('· 内置') >= 0) {
    showToast('内置模板不能删除；可编辑后另存为新模板', 'error');
    return;
  }
  if (!confirm('删除模板「' + name + '」？当前生效规则不受影响。')) return;
  const r = await api('/api/rules/delete-version', {
    method:'POST', body: JSON.stringify({ scope: RULE_SCOPE, name })
  });
  if (!r.ok) { showToast(r.error || '删除失败', 'error'); return; }
  fillRulesVersions(r.versions, '');
  setRulesMeta(`${document.getElementById('rules-text').value.length} 字 · 已删除模板「${name}」`);
  showToast('已删除模板「' + name + '」');
}
async function renameRulesVersion() {
  const sel = document.getElementById('rules-version-select');
  const name = sel ? sel.value : '';
  if (!name) { showToast('请先在下拉框选择一个模板', 'error'); return; }
  const newName = (prompt('新模板名称（最多 40 字）', name) || '').trim();
  if (!newName || newName === name) return;
  const r = await api('/api/rules/rename-version', {
    method:'POST', body: JSON.stringify({ scope: RULE_SCOPE, name, new_name: newName })
  });
  if (!r.ok) { showToast(r.error || '改名失败', 'error'); return; }
  fillRulesVersions(r.versions, r.name);
  setRulesMeta(`${document.getElementById('rules-text').value.length} 字 · 模板已改名为「${r.name}」`);
  showToast('模板已改名为「' + r.name + '」');
}
async function restoreDefault() {
  const sel = document.getElementById('rules-version-select');
  const name = sel ? sel.value : '';
  if (!name) {
    if (!confirm('恢复当前链路的默认规则并立即生效？')) return;
    const r = await api('/api/rules/restore-default', { method:'POST', body: JSON.stringify({ scope: RULE_SCOPE }) });
    if (!r.ok) { showToast(r.error || '恢复失败', 'error'); return; }
    document.getElementById('rules-text').value = r.content;
    await loadRulesVersions('');
    setRulesMeta(`${r.length} 字 · 已恢复默认规则并生效`);
    showToast('已恢复默认规则');
    return;
  }
  if (!confirm('把模板「' + name + '」恢复到初始内容并立即生效？')) return;
  const r = await api('/api/rules/restore-version-default', {
    method:'POST', body: JSON.stringify({ scope: RULE_SCOPE, name })
  });
  if (!r.ok) { showToast(r.error || '恢复失败', 'error'); return; }
  const use = await api('/api/rules/use-version', {
    method:'POST', body: JSON.stringify({ scope: RULE_SCOPE, name, content: r.content })
  });
  document.getElementById('rules-text').value = r.content;
  fillRulesVersions(use.ok ? use.versions : r.versions, name);
  setRulesMeta(`${r.length} 字 · 模板「${name}」已恢复默认并生效`);
  showToast('模板「' + name + '」已恢复默认并生效');
}
loadRules();
"""


LONG_VIDEO_CARD_HTML = """
  <div class="card">
    <h2 style="font-size:16px;">__TXT_long_video_title__ <span class="badge">8000</span></h2>
    <p class="rules-hint">__TXT_long_video_hint__</p>
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px;">
      <label class="switch" title="长视频总开关">
        <input type="checkbox" id="lv-enabled" onchange="setLongVideo(this.checked, null)">
        <span class="slider"></span>
      </label>
      <span style="font-size:13px;color:#374151;">__TXT_long_video_enabled__</span>
      <span class="rules-meta" id="lv-enabled-state">读取中...</span>
    </div>
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px;">
      <label class="switch" title="所有任务强制走长视频">
        <input type="checkbox" id="lv-force-all" onchange="setLongVideo(null, this.checked)">
        <span class="slider"></span>
      </label>
      <span style="font-size:13px;color:#374151;">__TXT_long_video_force_all__</span>
      <span class="rules-meta">__TXT_long_video_force_hint__</span>
    </div>
    <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;flex-wrap:wrap;">
      <span style="font-size:13px;color:#374151;">__TXT_long_video_rules_label__</span>
      <span class="rules-meta" id="lv-rules-file"></span>
    </div>
    <textarea id="lv-rules-text" spellcheck="false" placeholder="加载中..."
      style="width:100%;height:240px;padding:12px;border:1px solid #d1d5db;border-radius:8px;
             font-family:Consolas,Menlo,monospace;font-size:12px;line-height:1.6;
             background:#fafafa;resize:vertical;"></textarea>
    <div class="rules-actions">
      <button class="btn btn-primary" onclick="saveLongVideoRules()">__TXT_long_video_rules_save__</button>
      <span class="rules-meta" id="lv-rules-meta"></span>
    </div>
  </div>
"""

LONG_VIDEO_JS = """
function setLvState(r) {
  const el = document.getElementById('lv-enabled-state');
  if (!el) return;
  if (r.force_all) { el.textContent = '强制所有任务'; el.style.color = '#dc2626'; }
  else if (r.enabled) { el.textContent = '已开启（仅「长视频：」前缀触发）'; el.style.color = '#16a34a'; }
  else { el.textContent = '已关闭'; el.style.color = '#6b7280'; }
}
function setLvMeta(text, color) {
  const el = document.getElementById('lv-rules-meta');
  if (!el) return;
  el.textContent = text;
  el.style.color = color || '#6b7280';
}
async function loadLongVideo() {
  const r = await api('/api/long-video');
  if (!r.ok) { setLvMeta(r.error || '读取失败', '#ef4444'); return; }
  document.getElementById('lv-enabled').checked = !!r.enabled;
  document.getElementById('lv-force-all').checked = !!r.force_all;
  document.getElementById('lv-rules-file').textContent = r.rules_file || '';
  document.getElementById('lv-rules-text').value = r.rules_content || '';
  setLvState(r);
}
async function setLongVideo(enabled, forceAll) {
  const body = {};
  if (enabled !== null) body.enabled = enabled;
  if (forceAll !== null) body.force_all = forceAll;
  const r = await api('/api/long-video', { method:'POST', body: JSON.stringify(body) });
  if (!r.ok) { showToast(r.error || '保存失败', 'error'); await loadLongVideo(); return; }
  document.getElementById('lv-enabled').checked = !!r.enabled;
  document.getElementById('lv-force-all').checked = !!r.force_all;
  setLvState(r);
  showToast(r.force_all ? '长视频：所有任务强制开启'
                        : (r.enabled ? '长视频已开启' : '长视频已关闭'));
}
async function saveLongVideoRules() {
  const content = document.getElementById('lv-rules-text').value;
  const r = await api('/api/long-video/rules', { method:'POST', body: JSON.stringify({ content }) });
  if (!r.ok) { setLvMeta(r.error || '保存失败', '#ef4444'); showToast(r.error || '保存失败', 'error'); return; }
  setLvMeta(r.length + ' 字 · 已保存，下个任务生效', '#16a34a');
  showToast('拆段规则已保存');
}
loadLongVideo();
"""


def render_webui(wf, port):
    """按端口职责渲染，不再提供切换：
    8000 云端视频、8030 本地视频、8002 云端图片、8004 本地图片"""
    pinned = get_active_workflow() or wf
    is_local = pinned.get("backend") == "comfyui"
    is_video = _wf_type(pinned) != "image"
    variant = pinned.get("variant") or "standard"
    ui_labels = load_ui_labels()
    ui_texts, ui_overrides = load_ui_texts()
    mode_label = _html_label(ui_labels["local_video_modes"].get(variant, "标准"))
    local_llm = (_enhancer_cfg("local").get("llm") or "comfyui").strip().lower()
    image_mode = (_global_config["settings"].get("local_image_mode") or "standard").strip().lower()
    cloud_mode = (pinned.get("variant")
                  or get_output_policy()["video_mode"]
                  or "standard").strip().lower()
    if is_local and is_video:
        icon = "🖥️"
        title = ui_texts["page_title_local_video"]
        subtitle = ("UPdream → %d → ComfyUI · 单条视频 · 模式：%s · 提示词优化：%s（视频模式全局共用）"
                    % (port, mode_label,
                       "RunningHub LLM" if local_llm == "runninghub" else "本地 Qwen3-VL"))
        footer = ("UPdream 配置：协议 seedance · API 地址 http://127.0.0.1:%d · "
                  "API Key 任意非空字符串" % port)
    elif is_local:
        icon = "🖥️"
        title = ui_texts["page_title_local_image"]
        local_image_label = {
            "qwen": "Qwen 2.1 Turbo 8 步（无审查）",
            "fast": "p-h3-image 快速 6 步",
        }.get(image_mode, "p-h3-image 标准 8 步")
        subtitle = "UPdream → %d → ComfyUI · 文生图 / 图片编辑 · %s" % (
            port, local_image_label)
        footer = ("UPdream 配置：协议 OpenAI Images · API 地址 http://127.0.0.1:%d · "
                  "API Key 任意非空字符串" % port)
    elif is_video:
        icon = "☁️"
        title = ui_texts["page_title_cloud_video"]
        cloud_mode_label = _html_label(ui_labels["local_video_modes"].get(
            cloud_mode, ui_texts.get("cloud_mode_" + cloud_mode, cloud_mode)))
        cloud_llm = (_enhancer_cfg("cloud").get("llm") or "runninghub").strip().lower()
        subtitle = ("UPdream → %d → RunningHub · Seedance 2.5 · 模式：%s · 提示词优化：%s（视频模式全局共用）"
                    % (port, cloud_mode_label,
                       "RunningHub LLM" if cloud_llm == "runninghub" else "本地 Qwen3-VL"))
        footer = ("UPdream 配置：协议 seedance · API 地址 http://127.0.0.1:%d · "
                  "API Key 填 RunningHub Key" % port)
    else:
        icon = "🖼️"
        title = ui_texts["page_title_cloud_image"]
        subtitle = "UPdream → %d → RunningHub · OpenAI Images 协议 · 文生图 / 图生图" % port
        footer = ("UPdream 配置：协议 OpenAI Images · API 地址 http://127.0.0.1:%d · "
                  "API Key 填 RunningHub Key" % port)

    scope = _scope_for_workflow(pinned)
    scope_label = ("图片" if scope == "image"
                   else ("云端" if scope == "cloud" else "本地"))
    pipeline = ("图片提示词优化 + 图片生成" if scope == "image"
                else ("RunningHub LLM + RunningHub H3" if scope == "cloud"
                      else ("RunningHub LLM + ComfyUI H3" if local_llm == "runninghub"
                            else "ComfyUI LLM + ComfyUI H3")))
    rules_cfg = _enhancer_cfg(scope)
    rules_file = os.path.basename(rules_cfg.get("rules_file")
                                  or ENHANCER_DEFAULT_RULES.get(scope, "prompt_rules.md"))
    show_rules = True
    html = WEBUI_HTML
    html = html.replace("__ICON__", icon)
    html = html.replace("__TITLE__", title)
    html = html.replace("__SUBTITLE__", subtitle)
    html = html.replace("__FOOTER__", footer)
    html = html.replace("__COMFY_CARD__", COMFY_CARD_HTML if is_local else "")
    html = html.replace("__COMFY_JS__", COMFY_JS if is_local else "")
    show_long_video = is_video and not is_local  # 长视频只服务 8000 云端视频
    html = html.replace("__LONG_VIDEO_CARD__",
                        LONG_VIDEO_CARD_HTML if show_long_video else "")
    html = html.replace("__LONG_VIDEO_JS__",
                        LONG_VIDEO_JS if show_long_video else "")
    if show_rules:
        card = (RULES_CARD_HTML
                .replace("__SCOPE_LABEL__", scope_label)
                .replace("__SCOPE__", scope)
                .replace("__RULE_GROUP__", RULE_GROUPS.get(scope, scope))
                .replace("__PIPELINE__", pipeline)
                .replace("__RULES_FILE__", rules_file)
                .replace("__ENGINE_ROW__", RULES_ENGINE_ROW_HTML))
        if scope == "image":
            # 复用视频规则卡结构，仅换标题/说明文案（全局 __TXT_* 替换前完成）
            card = (card.replace("__TXT_rules_title__", "__TXT_rules_title_image__")
                        .replace("__TXT_rules_hint__", "__TXT_rules_hint_image__"))
        js = (RULES_JS
              .replace("__SCOPE__", scope)
              .replace("__SCOPE_LABEL__", scope_label))
        if is_video:
            video_modes = list(LOCAL_MODE_ORDER)
            if not is_local:
                video_modes += list(CLOUD_EXTRA_MODES)
            video_opts = "\n".join(
                '        <option value="%s">%s</option>'
                % (k, _html_label(ui_labels["local_video_modes"][k]))
                for k in video_modes)
            upscale_opts = "\n".join(
                '        <option value="%s">%s</option>'
                % (k, _html_label(ui_labels["local_upscale"][k]))
                for k in LOCAL_UPSCALE_ORDER)
            if is_local:
                mode_title = ui_texts["local_mode_title"]
                mode_hint = ui_texts["local_mode_hint"]
                mode_badge = str(port)
                mode_hints = {
                    "standard": "25 步，质量最稳",
                    "ultrafast4v80": "社区极速版：需 Dasiwa 4turbo 模型 / fp16 VAE / Spectrum 节点",
                }
                deploy_html = ""
            else:
                mode_title = ui_texts["cloud_mode_title"]
                mode_hint = ui_texts["cloud_mode_hint"]
                mode_badge = "8000"
                mode_hints = {
                    "standard": ui_texts.get("cloud_hint_standard", ""),
                    "ultrafast4v80": ui_texts.get("cloud_hint_ultrafast4v80", ""),
                    "updream_wan3.0": "Updream CLI wan-3.0：可选忽略分辨率，480P 生成后走 RunningHub 超分",
                    "magi2": "Magi-2：参考图/视频/音频生视频，1080p，原生音效，4~30 秒",
                }
                deploy = cloud_deploy_status()
                parts = []
                if deploy["missing_workflows"]:
                    parts.append("待填云端工作流 ID：%s"
                                 % "、".join(_html_label(n) for n in deploy["missing_workflows"]))
                if deploy["missing_upscale"]:
                    parts.append("待填云端超分工作流 ID：%s"
                                 % "、".join(_html_label(n) for n in deploy["missing_upscale"]))
                if parts:
                    deploy_html = ('<div class="rules-meta" style="display:block;margin-top:8px;'
                                   'color:#b45309;">%s。部署见 cloud_export/README.md</div>'
                                   % "；".join(parts))
                else:
                    deploy_html = ('<div class="rules-meta" style="display:block;margin-top:8px;'
                                   'color:#16a34a;">云端工作流与超分工作流均已配置</div>')
            card = (LOCAL_MODE_CARD_HTML
                    .replace("__MODE_CARD_TITLE__", mode_title)
                    .replace("__MODE_CARD_BADGE__", mode_badge)
                    .replace("__MODE_CARD_HINT__", mode_hint)
                    .replace("__MODE_CARD_DEPLOY__", deploy_html)
                    .replace("__VIDEO_MODE_OPTIONS__", video_opts)
                    .replace("__UPSCALE_OPTIONS__", upscale_opts)
                    .replace("__WAN3_CARD__", "" if is_local else WAN3_CARD_HTML)) + card
            # 本地端口不认识云端专属模式，下拉回退到实际生效的本地标准模式
            mode_value = ("standard"
                          if (is_local and variant in CLOUD_EXTRA_MODES)
                          else variant)
            js = (LOCAL_MODE_JS
                  .replace("__MODE_LABELS__", _js_json(ui_labels["local_video_modes"]))
                  .replace("__UPSCALE_LABELS__", _js_json(ui_labels["local_upscale"]))
                  .replace("__MODE_HINTS__", _js_json(mode_hints))
                  .replace("__MODE__", mode_value) + js)
        elif is_local:
            card = IMAGE_MODE_CARD_HTML + card
            js = IMAGE_MODE_JS.replace("__MODE__", image_mode) + js
        else:
            card = CLOUD_IMAGE_CARD_HTML + card
    html = html.replace("__RULES_CARD__", card)
    html = html.replace("__RULES_JS__", js)
    for k, v in ui_texts.items():
        html = html.replace("__TXT_%s__" % k, v)
    html = _apply_ui_overrides(html, ui_overrides)
    return html


# ============================ 启动 ============================

def main():
    parser = argparse.ArgumentParser(description="UPdream 中转服务（云端 RunningHub / 本地 ComfyUI 视频与图片）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=8000, help="监听端口")
    parser.add_argument("--runninghub-url", default=None, help="覆盖 RunningHub 地址")
    parser.add_argument("--workflow-id", default=None, help="固定使用的工作流 ID (用于多端口同时运行不同工作流)")
    args = parser.parse_args()

    load_config()
    for _scope in ENHANCER_SCOPES:
        init_rules_backup(_scope)
    # 长视频拆段规则文件（缺失时写入默认内容）
    try:
        long_video.ensure_rules_file(long_video.long_video_config(get_settings()))
    except Exception:
        pass
    if args.runninghub_url:
        _global_config["settings"]["runninghub_url"] = args.runninghub_url

    # 固定工作流 (多端口模式)
    global PINNED_WORKFLOW_ID
    if args.workflow_id:
        PINNED_WORKFLOW_ID = args.workflow_id
        log_info("[INFO] pinned workflow: %s" % args.workflow_id)
    apply_port_selection(args.port)

    wf = get_active_workflow()
    if not wf:
        log_error("[ERROR] No workflow in workflows.json")
        sys.exit(1)

    try:
        _port = runtime_plan.port_policy(args.port)
    except Exception as exc:
        log_debug("[Runtime] 端口策略读取失败: %s" % exc)
        _port = None
    if _port:
        _b = _port.get("backends") or {}
        log_info("[Port] %s %s | 本地=%s 云端=%s CLI=%s | 长视频=%s" % (
            _port.get("id"), _port.get("label") or "",
            "开" if _b.get("local") else "关",
            "开" if _b.get("cloud") else "关",
            "开" if _b.get("cli") else "关",
            "开" if (_port.get("long_video") or {}).get("enabled") else "关"))

    wf_type = wf.get("type", "video")
    server = ThreadingHTTPServer((args.host, args.port), ProxyHandler)
    log_info("=" * 50)
    log_info("UpComfyUI · ComfyUI" if wf.get("backend") == "comfyui"
             else "UpComfyUI · RunningHub")
    log_info("  Listen   : http://%s:%d" % (args.host, args.port))
    log_info("  Web UI   : http://%s:%d/" % (args.host, args.port))
    log_info("  Workflow : %s (%s / %s)" % (wf["name"], wf_type, wf.get("backend", "runninghub")))
    if wf_type == "image" and args.port == 8004:
        log_info("  ImgMode  : %s | 可选 standard / fast / qwen"
                 % (_global_config["settings"].get("local_image_mode") or "standard"))
    log_info("  ImgWait  : %ds" % IMAGE_SYNC_TIMEOUT)
    log_info("  Log file : %s" % _LOG_PATH)
    log_info("=" * 50)
    proto = "seedance | %s" % wf_type
    log_info("UPdream: %s | http://%s:%d" % (proto, args.host, args.port))
    if wf_type in ("video", "image"):
        _scope = _scope_for_workflow(wf)
        _cfg = _port_enhancer_cfg(_scope)
        log_info("[NOTE] 提示词优化(%s): %s | 规则 %s"
                 % ({"cloud": "云端", "local": "本地", "image": "图片"}.get(_scope, _scope),
                    "开启" if _cfg.get("enabled") else "关闭",
                    os.path.basename(_cfg.get("rules_file") or ENHANCER_DEFAULT_RULES[_scope])))

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log_info("\nService stopped.")
        server.shutdown()


if __name__ == "__main__":
    main()
