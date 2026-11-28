"""路径常量与路径归一化：所有模块都以项目根目录为基准，避免受启动目录影响。

可迁移约定：
- 配置里只保存项目内的相对路径；
- 临时文件、缓存、日志、长视频输出全部放在 data 下；
- 旧版本留下的绝对路径在启动时自动改写为相对路径；
- 项目被复制到新目录后，旧绝对路径失效时按路径后缀在项目内重新定位。
"""

import os
import re

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WORKFLOWS_FILE = os.environ.get("UPDREAM_CONFIG") or os.path.join(BASE_DIR, "workflows.json")
CONFIG_BACKUP_V1 = os.path.join(BASE_DIR, "workflows.v1.bak.json")
DATA_DIR = os.path.join(BASE_DIR, "data")
TEMPLATES_DIR = os.path.join(DATA_DIR, "templates")
MIGRATION_MANIFEST = os.path.join(DATA_DIR, "migration_manifest.json")
CONSOLE_STATIC_DIR = os.path.join(BASE_DIR, "updream_admin", "static")

TEMP_DIR = os.path.join(DATA_DIR, "temp")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
OUTPUT_DIR = os.path.join(DATA_DIR, "outputs")
LOG_DIR = os.path.join(DATA_DIR, "logs")
LONG_VIDEO_DIR = os.path.join(OUTPUT_DIR, "longvideo")

RUNTIME_DIR = os.path.join(BASE_DIR, "runtime")
RUNTIME_PYTHON = os.path.join(RUNTIME_DIR, "python", "python.exe")
COMFY_PYTHON = os.path.join(BASE_DIR, "ComfyUI_windows_portable",
                            "python_embeded", "python.exe")

# 这些字段保存的是「程序自身或随包数据」的路径，迁移后必须仍然有效。
_MIGRATABLE_SETTINGS = ("comfyui_dir", "updream_client_path", "updream_cli_path",
                        "ffmpeg_path", "lms_path")
_MIGRATABLE_WORKFLOW = ("workflow_file", "workflow_file_fast", "ui_file")
_MIGRATABLE_TEMPLATE = ("file",)


def ensure_data_dirs():
    for path in (DATA_DIR, TEMPLATES_DIR, TEMP_DIR, CACHE_DIR, OUTPUT_DIR,
                 LOG_DIR, LONG_VIDEO_DIR):
        os.makedirs(path, exist_ok=True)


def is_inside(path, root=None):
    """判断路径是否位于项目目录内（大小写不敏感）。"""
    try:
        target = os.path.normcase(os.path.abspath(path))
        base = os.path.normcase(os.path.abspath(root or BASE_DIR))
    except (TypeError, ValueError, OSError):
        return False
    return target == base or target.startswith(base + os.sep)


def resolve(path):
    """把配置里的相对路径解析为项目内绝对路径。"""
    if not path:
        return ""
    path = str(path).strip().strip('"').strip("'")
    if not path:
        return ""
    if os.path.isabs(path):
        return path
    return os.path.normpath(os.path.join(BASE_DIR, path))


def relative(path):
    """尽量转成相对项目根目录的展示路径。"""
    if not path:
        return ""
    try:
        rel = os.path.relpath(path, BASE_DIR)
    except (ValueError, OSError):
        return path
    return path if rel.startswith("..") else rel


def store(path):
    """保存路径：项目内路径一律存相对路径，项目外路径原样保留。"""
    value = str(path or "").strip().strip('"').strip("'")
    if not value:
        return ""
    expanded = os.path.normpath(os.path.expanduser(os.path.expandvars(value)))
    if os.path.isabs(expanded) and is_inside(expanded):
        return relative(expanded)
    return expanded if os.path.isabs(expanded) else value


def normalize(path):
    """把已有配置里的路径改写成可迁移形式。

    - 项目内绝对路径 -> 相对路径；
    - 已失效的旧绝对路径 -> 在项目内按路径后缀重新定位；
    - 项目外且仍存在的路径（如外部 ComfyUI）-> 保留绝对路径。
    """
    value = str(path or "").strip().strip('"').strip("'")
    if not value:
        return ""
    expanded = os.path.normpath(os.path.expanduser(os.path.expandvars(value)))
    if not os.path.isabs(expanded):
        # 相对路径保持原样（兼容配置里既有的 / 分隔符）
        return value
    if is_inside(expanded):
        return relative(expanded)
    if os.path.exists(expanded):
        return expanded
    parts = [part for part in re.split(r"[\\/]+", expanded)
             if part and not re.fullmatch(r"[A-Za-z]:", part)]
    # 从最长的后缀开始找，命中即认为随包数据被一起搬走了
    for index in range(1, len(parts)):
        candidate = os.path.join(BASE_DIR, *parts[index:])
        if os.path.exists(candidate):
            return relative(candidate)
    return expanded


def normalize_config_paths(data):
    """就地归一化配置中的可迁移路径，返回是否有改动。"""
    if not isinstance(data, dict):
        return False
    changed = [False]

    def fix(container, key):
        if not isinstance(container, dict):
            return
        value = container.get(key)
        if not isinstance(value, str) or not value.strip():
            return
        updated = normalize(value)
        if updated != value:
            container[key] = updated
            changed[0] = True

    settings = data.get("settings")
    if isinstance(settings, dict):
        for key in _MIGRATABLE_SETTINGS:
            fix(settings, key)
        wan3 = settings.get("updream_wan3")
        if isinstance(wan3, dict):
            fix(wan3, "cli")
        for name in ("prompt_enhancer_cloud", "prompt_enhancer_local"):
            fix(settings.get(name), "rules_file")

    base = data.get("base")
    if isinstance(base, dict):
        fix(base.get("comfyui"), "dir")

    for wf in data.get("workflows") or []:
        if not isinstance(wf, dict):
            continue
        for key in _MIGRATABLE_WORKFLOW:
            fix(wf, key)
        for variant in (wf.get("variants") or {}).values():
            if isinstance(variant, dict):
                for key in _MIGRATABLE_WORKFLOW:
                    fix(variant, key)

    templates = data.get("templates")
    if isinstance(templates, dict):
        for items in templates.values():
            if not isinstance(items, list):
                continue
            for item in items:
                for key in _MIGRATABLE_TEMPLATE:
                    fix(item, key)

    return changed[0]


def child_env(extra=None):
    """子进程环境：TEMP/TMP 指向项目内 data/temp，避免污染用户临时目录。"""
    ensure_data_dirs()
    env = os.environ.copy()
    env["TEMP"] = TEMP_DIR
    env["TMP"] = TEMP_DIR
    if extra:
        env.update(extra)
    return env


def python_executable():
    """优先使用随包 Python，其次 ComfyUI 自带 Python，最后当前解释器。"""
    if os.path.isfile(RUNTIME_PYTHON):
        return RUNTIME_PYTHON
    if os.path.isfile(COMFY_PYTHON):
        return COMFY_PYTHON
    import sys
    return sys.executable or "python"
