# -*- coding: utf-8 -*-
"""比例、尺寸与百万像素换算：纯函数，无配置与网络依赖。

从 proxy_runninghub.py 迁出，入口仍以同名符号重导出，保持旧调用不变。
"""

import math

RATIO_MAP = {
    "1:1": "1:1 (Square)", "16:9": "16:9 (Widescreen)", "9:16": "9:16 (Portrait)",
    "4:3": "4:3 (Standard)", "3:4": "3:4 (Portrait)", "2:3": "2:3 (Portrait)",
    "3:2": "3:2 (Landscape)", "21:9": "21:9 (Ultrawide)", "9:21": "9:21 (Tall)",
    "adaptive": "16:9 (Widescreen)",
}

# 本地 ComfyUI ResolutionSelector 的比例取值（与云端工作流同一套）
COMFY_RATIO_MAP = {
    "1:1": "1:1 (Square)",
    "2:3": "2:3 (Portrait Photo)",
    "3:2": "3:2 (Photo)",
    "3:4": "3:4 (Portrait Standard)",
    "4:3": "4:3 (Standard)",
    "9:16": "9:16 (Portrait Widescreen)",
    "16:9": "16:9 (Widescreen)",
    "21:9": "21:9 (Ultrawide)",
    "adaptive": "16:9 (Widescreen)",
}
COMFY_DEFAULT_MEGAPIXELS = 1.0
# 本地 ComfyUI 画质档位 -> 百万像素（云端走 rh_build_node_info_list 的 select 映射）
COMFY_RESOLUTION_MP_MAP = {
    # 只切 480p/720p；1080p 不切像素数（本地靠 RTX 超分，见 mid_rtx 的 resolution_tiers）
    "480p": 0.4, "480": 0.4, "sd": 0.4,
    "720p": 0.88, "720": 0.88, "hd": 0.88,
    # 1080P 的所有参数与 720P 完全一致（短边同样按 720 收尾）
    "1080p": 0.88, "1080": 0.88, "fhd": 0.88, "fullhd": 0.88,
}
COMFY_TIER_ALIASES = {
    "480p": "480p", "480": "480p", "sd": "480p",
    "720p": "720p", "720": "720p", "hd": "720p",
    "1080p": "1080p", "1080": "1080p", "fhd": "1080p", "fullhd": "1080p",
}
COMFY_TIER_SHORT_SIDE = {"480p": 480, "720p": 720, "1080p": 720}

VIDEO_EXTS = (".mp4", ".webm", ".mov", ".mkv", ".avi", ".gif", ".m4v")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
MIME_EXT = {
    "image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/webp": "webp",
    "image/gif": "gif", "image/bmp": "bmp",
    "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/wav": "wav", "audio/x-wav": "wav",
    "audio/ogg": "ogg", "audio/mp4": "m4a", "audio/aac": "aac", "audio/flac": "flac",
    "video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov",
}

IMAGE_RATIOS = ["1:1", "4:3", "3:2", "16:9", "3:4", "2:3", "9:16", "21:9"]


def comfy_tier(resolution):
    """把 updream 的画质档位归一成 480p/720p/1080p；识别不了返回空串"""
    return COMFY_TIER_ALIASES.get(str(resolution or "").lower().strip(), "")


def comfy_aspect(ratio):
    """把 16:9 这类比例字符串换算成数值；识别不了按 16:9"""
    s = str(ratio or "").strip().replace("：", ":")
    try:
        a, b = s.split(":")[:2]
        a = float("".join(ch for ch in a if ch.isdigit() or ch == "."))
        b = float("".join(ch for ch in b if ch.isdigit() or ch == "."))
        if a > 0 and b > 0:
            return a / b
    except Exception:
        pass
    return 16.0 / 9.0


def comfy_selector_dims(ratio, megapixels, multiple=32):
    """复刻 ResolutionSelector 的算法（1MP=1024×1024，按 multiple 取整）"""
    aspect = comfy_aspect(ratio)
    total = max(0.000001, float(megapixels)) * 1024 * 1024
    w = round(math.sqrt(total * aspect) / multiple) * multiple
    h = round(math.sqrt(total / aspect) / multiple) * multiple
    return max(multiple, w), max(multiple, h)


def comfy_target_dims(ratio, resolution, short_side=None):
    """updream 档位对应的最终成片尺寸（短边 480/720/1080，长边按比例，偶数）"""
    if short_side:
        short = int(short_side)
    else:
        tier = comfy_tier(resolution)
        if not tier:
            return None
        short = COMFY_TIER_SHORT_SIDE[tier]
    aspect = comfy_aspect(ratio)
    if aspect >= 1:
        return int(round(short * aspect / 2.0)) * 2, short
    return short, int(round(short / aspect / 2.0)) * 2


def nearest_image_ratio(width, height):
    """把任意宽高吸附到 p-h3-image ResolutionSelector 支持的比例"""
    try:
        target = float(width) / float(height)
    except (TypeError, ValueError, ZeroDivisionError):
        return "1:1"
    return min(IMAGE_RATIOS, key=lambda r: abs(
        (int(r.split(":")[0]) / int(r.split(":")[1])) - target))


def image_ratio_from_size(size):
    size = str(size or "").lower().strip()
    if ":" in size:
        w, h = size.split(":", 1)
        if w.strip().isdigit() and h.strip().isdigit():
            return nearest_image_ratio(int(w), int(h))
        if size in IMAGE_RATIOS:
            return size
    if "x" in size:
        try:
            w, h = size.split("x", 1)
            return nearest_image_ratio(int(w), int(h))
        except (TypeError, ValueError):
            pass
    return "1:1"


def image_ratio_from_bytes(raw):
    """读参考图真实宽高；失败时返回 None（沿用请求里的 size 比例）"""
    try:
        import io as _io
        from PIL import Image
        with Image.open(_io.BytesIO(raw)) as im:
            return nearest_image_ratio(im.width, im.height)
    except Exception:
        return None


def image_resolution_from_request(resolution="", quality="", size=""):
    """把 resolution / size / quality 归一成 GPT-Image-2 的 1k/2k/4k。

    UPdream 有时不传 resolution，只把档位编码在 size 里（4K=3840x2160），
    此时按长边反推档位；显式 resolution 仍然优先。
    """
    mapping = {
        "1k": "1k", "1mp": "1k",
        "2k": "2k", "4mp": "2k",
        "4k": "4k", "8mp": "4k",
        "480p": "1k", "720p": "1k", "1080p": "2k",
        "low": "1k", "medium": "2k", "high": "4k",
    }
    explicit = mapping.get(str(resolution or "").lower().strip())
    if explicit:
        return explicit

    by_size = ""
    text = str(size or "").lower().strip()
    if "x" in text:
        try:
            w, h = [int(float(v)) for v in text.split("x")[:2]]
            long_side = max(w, h)
            if long_side >= 3000:
                by_size = "4k"
            elif long_side >= 1500:
                by_size = "2k"
            else:
                by_size = "1k"
        except (TypeError, ValueError):
            by_size = ""

    # UPdream 的 quality 固定为 medium，只有 size 才代表用户选的档位，因此 size 优先
    if by_size:
        return by_size
    return mapping.get(str(quality or "").lower().strip(), "2k")


def image_megapixels(quality, resolution, size, default_mp=4.0):
    """OpenAI Images 的 quality/resolution -> p-h3-image 百万像素（官方 1/4/8MP 档）"""
    val = str(resolution or quality or "").lower().strip()
    table = {
        "low": 1.0, "medium": 4.0, "high": 8.0,
        "1k": 1.0, "2k": 4.0, "4k": 8.0,
        "1mp": 1.0, "2mp": 2.0, "4mp": 4.0, "8mp": 8.0,
    }
    if val in table:
        return table[val]
    try:
        mp = float(val)
        if mp > 0:
            return mp
    except (TypeError, ValueError):
        pass
    size = str(size or "").lower().strip()
    if "x" in size:
        try:
            w, h = size.split("x", 1)
            return max(0.1, (int(w) * int(h)) / (1024.0 * 1024.0))
        except (TypeError, ValueError):
            pass
    return default_mp


def size_to_megapixels(size):
    """'1024x1024' -> 1.0（百万像素）；无法解析返回 None。"""
    text = str(size or "").lower().strip()
    if "x" not in text:
        return None
    try:
        w, h = text.split("x", 1)
        return max(0.1, (int(float(w)) * int(float(h))) / (1024.0 * 1024.0))
    except (TypeError, ValueError):
        return None


def resolution_megapixels(resolution):
    """分辨率档位 -> 百万像素；无法识别返回 None。"""
    key = str(resolution or "").lower().strip()
    if not key:
        return None
    mp = COMFY_RESOLUTION_MP_MAP.get(key)
    if mp is None:
        mp = {"1k": 1.0, "2k": 4.0, "4k": 8.0}.get(key)
    return mp
