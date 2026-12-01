# -*- coding: utf-8 -*-
"""进程日志：关键信息走控制台，调试细节写入 data/logs/runninghub_proxy.log。"""

import datetime
import os

from updream_core import paths

LOG_DIR = paths.LOG_DIR
LOG_PATH = os.path.join(LOG_DIR, "runninghub_proxy.log")

_fp = None


def _get_fp():
    global _fp
    if _fp is None:
        os.makedirs(LOG_DIR, exist_ok=True)
        _fp = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    return _fp


def log_debug(msg):
    """调试日志 -> 写入 data/logs/runninghub_proxy.log"""
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    try:
        fp = _get_fp()
        fp.write("[%s] %s\n" % (ts, msg))
        fp.flush()
    except Exception:
        pass


def log_info(msg):
    """关键信息 -> 控制台输出（立即刷新，避免看起来卡住）"""
    print(msg, flush=True)


def log_error(msg):
    """错误信息 -> 控制台 + 日志文件"""
    print(msg, flush=True)
    log_debug("ERROR: " + msg)
