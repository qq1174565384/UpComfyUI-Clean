"""端口进程管理：在 8010 控制台里查看占用、停止占用并重启业务端口。

只管理业务端口（proxy_runninghub.py）与本地 ComfyUI，不触碰 8010 自身。
"""

import datetime
import json
import os
import re
import subprocess
import time

from . import paths

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010
LOG_DIR = paths.LOG_DIR
COMFY_LOG = os.path.join(LOG_DIR, "comfyui.log")
COMFY_START_STATE = os.path.join(paths.DATA_DIR, "comfyui_start.json")
PROXY_LOG = os.path.join(LOG_DIR, "runninghub_proxy.log")
PYTHON = paths.python_executable()


def _netstat():
    """解析 netstat -ano，返回 {port: pid}。"""
    result = {}
    try:
        proc = subprocess.run(["netstat", "-ano", "-p", "tcp"],
                              capture_output=True, text=True, errors="replace", timeout=12)
    except (OSError, subprocess.SubprocessError):
        return result
    pattern = re.compile(r"^\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$", re.I)
    for line in (proc.stdout or "").splitlines():
        match = pattern.match(line)
        if match:
            result[int(match.group(1))] = int(match.group(2))
    return result


def listener_pid(port):
    try:
        return _netstat().get(int(port))
    except (TypeError, ValueError):
        return None


def listeners_snapshot():
    return _netstat()


def log_meta(path):
    try:
        size = os.path.getsize(path)
        updated = datetime.datetime.fromtimestamp(os.path.getmtime(path)).isoformat(timespec="seconds")
        return {"exists": True, "size": size, "updated_at": updated}
    except OSError:
        return {"exists": False, "size": 0, "updated_at": None}


def read_log_tail(path, lines=300, max_bytes=512 * 1024):
    """读取日志文件末尾若干行；只读取最后 512KB，避免大文件拖慢页面。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return ""
    try:
        with open(path, "rb") as fp:
            pos = max(0, size - max_bytes)
            fp.seek(pos)
            raw = fp.read()
    except OSError:
        return ""
    text = raw.decode("utf-8", errors="replace")
    if pos > 0:
        head = text.find("\n")
        if head >= 0:
            text = text[head + 1:]
    try:
        lines = max(20, min(2000, int(lines)))
    except (TypeError, ValueError):
        lines = 300
    return "\n".join(text.splitlines()[-lines:])


def _taskkill(pid):
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                       capture_output=True, text=True, errors="replace", timeout=15)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def stop_port(port_id):
    port = int(str(port_id))
    pid = listener_pid(port)
    if not pid:
        return {"ok": True, "stopped": False, "pid": None,
                "message": "端口 %s 当前未被占用" % port}
    _taskkill(pid)
    for _ in range(10):
        if listener_pid(port) is None:
            break
        time.sleep(0.3)
    return {"ok": listener_pid(port) is None, "stopped": True, "pid": pid,
            "message": "已结束占用端口 %s 的进程 %s" % (port, pid)}


def start_port(port_id):
    port = int(str(port_id))
    pid = listener_pid(port)
    if pid:
        return {"ok": True, "started": False, "pid": pid,
                "message": "端口 %s 已在运行（PID %s）" % (port, pid)}
    os.makedirs(LOG_DIR, exist_ok=True)
    log_path = os.path.join(LOG_DIR, "port-%s.log" % port)
    log_file = open(log_path, "ab")
    try:
        proc = subprocess.Popen(
            [PYTHON, "proxy_runninghub.py", "--port", str(port)],
            cwd=paths.BASE_DIR,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            env=paths.child_env({"PYTHONIOENCODING": "utf-8"}),
            creationflags=CREATE_NO_WINDOW,
            close_fds=True,
        )
    except OSError as exc:
        log_file.close()
        return {"ok": False, "error": "启动失败：%s" % exc}
    started_pid = proc.pid
    for _ in range(20):
        time.sleep(0.4)
        if listener_pid(port):
            break
    listener = listener_pid(port)
    return {
        "ok": bool(listener),
        "started": True,
        "pid": listener or started_pid,
        "log": log_path,
        "message": ("端口 %s 已启动（PID %s）" % (port, listener)) if listener
                   else "进程已启动但端口尚未监听，请查看日志 %s" % log_path,
    }


def restart_port(port_id):
    stop = stop_port(port_id)
    time.sleep(0.6)
    start = start_port(port_id)
    return {"ok": bool(start.get("ok")), "stop": stop, "start": start}


def _comfy_port(comfy_base):
    url = str((comfy_base or {}).get("url") or "")
    match = re.search(r":(\d+)", url)
    if match:
        return int(match.group(1))
    try:
        return int((comfy_base or {}).get("port") or 8188)
    except (TypeError, ValueError):
        return 8188


def comfyui_pid(comfy_base):
    return listener_pid(_comfy_port(comfy_base))


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as fp:
            value = json.load(fp)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, payload):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temp_path = path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False)
        os.replace(temp_path, path)
        return True
    except OSError:
        return False


def pid_alive(pid):
    """安全判断进程是否存活；Windows 下不能用 os.kill(pid, 0)。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.windll.kernel32
            # PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE
            handle = kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)
            if not handle:
                return False
            try:
                code = wintypes.DWORD()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _comfy_wait_seconds(comfy_base):
    try:
        return max(10, int((comfy_base or {}).get("wait") or 900))
    except (TypeError, ValueError):
        return 900


def comfy_start_state(comfy_base):
    """读取启动标记：启动进程仍存活且在等待时间内，才算「正在启动」。"""
    limit = _comfy_wait_seconds(comfy_base)
    idle = {"starting": False, "pid": None, "elapsed_s": 0,
            "alive": False, "limit_s": limit}
    state = _read_json(COMFY_START_STATE)
    if not state:
        return idle
    try:
        state_port = int(state.get("port"))
    except (TypeError, ValueError):
        state_port = None
    if state_port != _comfy_port(comfy_base):
        return idle
    try:
        started_at = float(state.get("started_at") or 0)
    except (TypeError, ValueError):
        started_at = 0
    elapsed = max(0, int(time.time() - started_at)) if started_at else 0
    pid = state.get("pid")
    alive = pid_alive(pid)
    return {
        "starting": bool(alive and started_at and elapsed < limit),
        "pid": pid if alive else None,
        "elapsed_s": elapsed,
        "alive": alive,
        "limit_s": limit,
    }


def clear_comfy_start_state():
    try:
        os.remove(COMFY_START_STATE)
    except OSError:
        pass


def stop_comfyui(comfy_base):
    port = _comfy_port(comfy_base)
    state = comfy_start_state(comfy_base)
    pid = listener_pid(port)
    if not pid:
        # 端口尚未监听，但启动进程仍在：视为「正在启动」，直接结束它
        if state.get("starting") and state.get("pid"):
            _taskkill(state["pid"])
            clear_comfy_start_state()
            for _ in range(10):
                if not pid_alive(state["pid"]):
                    break
                time.sleep(0.3)
            return {"ok": True, "stopped": True, "pid": state["pid"],
                    "message": "已停止正在启动的 ComfyUI 进程 %s" % state["pid"]}
        clear_comfy_start_state()
        return {"ok": True, "stopped": False, "pid": None,
                "message": "ComfyUI（%s）当前未运行" % port}
    _taskkill(pid)
    clear_comfy_start_state()
    for _ in range(20):
        if listener_pid(port) is None:
            break
        time.sleep(0.4)
    return {"ok": listener_pid(port) is None, "stopped": True, "pid": pid,
            "message": "已结束 ComfyUI 进程 %s" % pid}


def start_comfyui(comfy_base):
    port = _comfy_port(comfy_base)
    pid = listener_pid(port)
    if pid:
        clear_comfy_start_state()
        return {"ok": True, "started": False, "pid": pid,
                "message": "ComfyUI 已在运行（PID %s）" % pid}
    state = comfy_start_state(comfy_base)
    if state.get("starting"):
        return {"ok": True, "started": False, "starting": True,
                "pid": state.get("pid"), "elapsed_s": state.get("elapsed_s"),
                "message": "ComfyUI 正在启动（已等待 %s 秒），请稍候" % state.get("elapsed_s")}
    clear_comfy_start_state()
    comfy_dir = paths.resolve((comfy_base or {}).get("dir") or "ComfyUI_windows_portable")
    launcher = os.path.join(comfy_dir, "run_nvidia_gpu.bat")
    if not os.path.isfile(launcher):
        return {"ok": False, "error": "未找到启动脚本：%s" % launcher,
                "hint": "在「运行状态」确认 ComfyUI 目录"}
    os.makedirs(LOG_DIR, exist_ok=True)
    log_file = open(COMFY_LOG, "ab")
    try:
        log_file.write(("\n===== %s 启动 ComfyUI =====\n"
                        % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")).encode("utf-8"))
        log_file.flush()
    except OSError:
        pass
    # TEMP/TMP 默认跟随项目目录；ComfyUI 的匿名临时文件需要支持稀疏文件的卷
    comfy_temp = paths.comfy_temp_dir()
    if os.path.normcase(os.path.abspath(comfy_temp)) != os.path.normcase(
            os.path.abspath(paths.TEMP_DIR)):
        try:
            log_file.write(("[TEMP] 项目临时目录不支持稀疏文件，ComfyUI 使用系统临时目录：%s\n"
                            % comfy_temp).encode("utf-8"))
            log_file.flush()
        except OSError:
            pass
    env = paths.child_env({
        "PYTHONUNBUFFERED": "1",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }, temp_dir=comfy_temp)
    try:
        proc = subprocess.Popen(["cmd", "/c", launcher], cwd=comfy_dir,
                                stdin=subprocess.DEVNULL,
                                stdout=log_file, stderr=subprocess.STDOUT,
                                env=env,
                                creationflags=CREATE_NO_WINDOW, close_fds=True)
    except OSError as exc:
        log_file.close()
        return {"ok": False, "error": "启动失败：%s" % exc}
    _write_json(COMFY_START_STATE, {
        "pid": proc.pid,
        "port": port,
        "dir": comfy_dir,
        "started_at": time.time(),
        "started_at_text": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    return {"ok": True, "started": True, "starting": True, "pid": proc.pid,
            "log": COMFY_LOG,
            "message": "已在后台启动 ComfyUI，正在等待端口 %s 就绪" % port}


def restart_comfyui(comfy_base):
    stop = stop_comfyui(comfy_base)
    time.sleep(0.8)
    start = start_comfyui(comfy_base)
    return {"ok": bool(start.get("ok")), "stop": stop, "start": start}


def snapshot(port_id):
    port = int(str(port_id))
    pid = listener_pid(port)
    return {"port": port, "listening": bool(pid), "pid": pid,
            "occupied": bool(pid)}
