"""图片缩略图：按宽度分档生成并缓存到 data/cache/thumbs。

历史任务里的参考图/输出图动辄 8-10MB，直接铺到页面上会明显卡顿。
这里统一按 160 / 320 / 640 三档生成 JPEG 缩略图，落盘缓存后重复访问直接读文件。
"""

import hashlib
import io
import os
import threading
import uuid

from . import paths

WIDTHS = (160, 320, 640)
QUALITY = 82

_LOCK = threading.Lock()


def normalize_width(value):
    """把任意宽度归一到最近的档位；0 表示不需要缩略图。"""
    try:
        width = int(float(value or 0))
    except (TypeError, ValueError):
        return 0
    if width <= 0:
        return 0
    return min(WIDTHS, key=lambda item: abs(item - width))


def _thumb_dir():
    folder = os.path.join(paths.CACHE_DIR, "thumbs")
    os.makedirs(folder, exist_ok=True)
    return folder


def _read_cache(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _write_cache(path, data):
    tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex[:8])
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _resize(raw, width):
    """解码原图并缩放成 JPEG；Pillow 不可用时返回 None。"""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(raw)) as image:
        try:
            image.seek(0)
        except (EOFError, OSError):
            pass
        image = ImageOps.exif_transpose(image)
        if image.mode == "RGBA":
            background = Image.new("RGB", image.size, (17, 17, 19))
            background.paste(image, mask=image.split()[-1])
            image = background
        elif image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        if image.width > width:
            height = max(1, int(round(image.height * width / float(image.width))))
            image = image.resize((width, height), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=QUALITY, optimize=True, progressive=True)
        return buffer.getvalue()


def from_file(path, width):
    """本地图片 → 缩略图字节；失败返回 None。"""
    width = normalize_width(width)
    if not width or not path or not os.path.isfile(path):
        return None
    try:
        stat = os.stat(path)
        raw_key = "%s|%s|%s|%s|v1" % (
            os.path.abspath(path), stat.st_mtime_ns, stat.st_size, width)
        key = hashlib.sha1(raw_key.encode("utf-8", "replace")).hexdigest()
        folder = _thumb_dir()
        target = os.path.join(folder, key + ".jpg")
        cached = _read_cache(target)
        if cached is not None:
            return cached
        with open(path, "rb") as f:
            raw = f.read()
        with _LOCK:
            data = _resize(raw, width)
        if not data:
            return None
        _write_cache(target, data)
        return data
    except Exception:
        return None


def from_bytes(raw, cache_id, width):
    """远端图片（ComfyUI）→ 缩略图字节；失败返回 None。"""
    width = normalize_width(width)
    if not width or not raw:
        return None
    try:
        raw_key = "%s|%s|%s|v1" % (cache_id or "", len(raw), width)
        key = hashlib.sha1(raw_key.encode("utf-8", "replace")).hexdigest()
        folder = _thumb_dir()
        target = os.path.join(folder, key + ".jpg")
        cached = _read_cache(target)
        if cached is not None:
            return cached
        with _LOCK:
            data = _resize(raw, width)
        if not data:
            return None
        _write_cache(target, data)
        return data
    except Exception:
        return None
