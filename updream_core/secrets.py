"""密钥解析与脱敏：RunningHub Key 支持显式配置、环境变量、keys.json。"""

import json
import os


def mask_secret(value):
    if not value:
        return ""
    value = str(value)
    if len(value) <= 8:
        return "已配置"
    return value[:4] + "…" + value[-4:]


def _read_keys_file(path):
    if not path:
        return {}
    path = os.path.expanduser(path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _extract_key(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("api_key", "apiKey", "key", "token"):
            if value.get(key):
                return str(value[key]).strip()
    return ""


def resolve_runninghub_key(base):
    rh = (base or {}).get("runninghub") or {}
    explicit = (rh.get("api_key") or "").strip()
    if explicit:
        return explicit, "config"
    if os.environ.get("UPDREAM_PORTABLE_ISOLATED") == "1":
        # 初始化包只使用界面里显式填写的 Key，不读取本机环境变量或用户文件
        return "", ""
    env_name = (rh.get("api_key_env") or "").strip()
    if env_name:
        value = os.environ.get(env_name, "").strip()
        if value:
            return value, "env:" + env_name
    keys = _read_keys_file(rh.get("keys_file"))
    if keys:
        name = rh.get("keys_name") or "default"
        value = _extract_key(keys.get(name))
        if not value and len(keys) == 1:
            value = _extract_key(next(iter(keys.values())))
        if value:
            return value, "keys_file"
    return "", ""


def runninghub_key_status(base):
    key, source = resolve_runninghub_key(base)
    return {
        "configured": bool(key),
        "source": source,
        "masked": mask_secret(key),
    }
