"""UpComfyUI 桌面启动器（由 UpComfyUI.exe 调用）。

做的事只有四件：
1. 8010 控制台没在跑就把它拉起来；
2. 通过 8010 的接口启动 ComfyUI 和全部已启用端口；
3. 启动 Updream 客户端（已运行则跳过，未配置路径则忽略）；
4. 用默认浏览器打开 http://127.0.0.1:8010/ 。

不打包、不修改任何业务代码，所以改完代码照常重启对应端口即可调试。
"""

import json
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
PYTHON = os.path.join(ROOT, "runtime", "python", "python.exe")
if not os.path.exists(PYTHON):
    PYTHON = os.path.join(ROOT, "ComfyUI_windows_portable", "python_embeded", "python.exe")
if not os.path.exists(PYTHON):
    PYTHON = sys.executable
ADMIN_PORT = 8010
ADMIN_API = "http://127.0.0.1:%d/api/v2" % ADMIN_PORT
LOG_DIR = os.path.join(ROOT, "data", "logs")
TEMP_DIR = os.path.join(ROOT, "data", "temp")


def _child_env(extra=None):
    os.makedirs(TEMP_DIR, exist_ok=True)
    env = os.environ.copy()
    env["TEMP"] = TEMP_DIR
    env["TMP"] = TEMP_DIR
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if extra:
        env.update(extra)
    return env


def _http(path, method="GET", body=None, timeout=10):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(ADMIN_API + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _admin_health(timeout=1.5):
    try:
        return _http("/health", timeout=timeout)
    except Exception:
        return None


def _admin_alive():
    return _admin_health() is not None


def _port_open(port):
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(1)
    try:
        return sock.connect_ex(("127.0.0.1", int(port))) == 0
    except OSError:
        return False
    finally:
        sock.close()


def _show_error(message):
    print(message)
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, "UpComfyUI", 0x10)
        except Exception:
            pass


def _start_admin():
    os.makedirs(LOG_DIR, exist_ok=True)
    log = open(os.path.join(LOG_DIR, "console-8010.log"), "ab")
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    subprocess.Popen(
        [PYTHON, os.path.join(ROOT, "admin_server.py"), "--port", str(ADMIN_PORT)],
        cwd=ROOT,
        stdout=log,
        stderr=log,
        stdin=subprocess.DEVNULL,
        env=_child_env(),
        creationflags=flags,
        close_fds=True,
    )


def _wait_admin(timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _admin_alive():
            return True
        time.sleep(0.4)
    return False


def _ensure_services():
    config_path = os.path.join(ROOT, "workflows.json")
    if not os.path.exists(config_path):
        # 首次运行：控制台会自动创建空白配置并展示初始化向导，这里不启动任何服务
        return
    with open(config_path, encoding="utf-8") as fp:
        data = json.load(fp)
    comfy = (data.get("base") or {}).get("comfyui") or {}
    comfy_dir = str(comfy.get("dir") or "").strip()
    if comfy_dir:
        abs_dir = comfy_dir if os.path.isabs(comfy_dir) else os.path.join(ROOT, comfy_dir)
        if os.path.isdir(abs_dir):
            try:
                _http("/process/comfyui/start", "POST", {}, timeout=120)
            except Exception:
                pass
    for port in data.get("ports") or []:
        if port.get("enabled", True) is False:
            continue
        try:
            _http("/process/port/%s/start" % port.get("id"), "POST", {}, timeout=120)
        except Exception:
            pass
    # 端口就绪后再拉起 Updream 客户端，让它直接看到已启动的服务
    try:
        _http("/setup/launch", "POST", {}, timeout=30)
    except Exception:
        pass


def main():
    info = _admin_health()
    if info:
        # 8010 已被占用：确认它是否属于当前目录，避免打开另一个实例的配置
        running_root = str(info.get("base_dir") or "")
        if not running_root:
            config_path = str(info.get("config_path") or "")
            running_root = os.path.dirname(config_path) if config_path else ""
        if running_root and os.path.normcase(os.path.abspath(running_root)) != os.path.normcase(ROOT):
            message = (
                "检测到另一个 UpComfyUI 实例正在运行：\n%s\n\n"
                "请先打开该实例，在「运行状态」点击「终止服务」，"
                "再启动当前目录：\n%s" % (running_root, ROOT))
            _show_error(message)
            return 4
    elif _port_open(ADMIN_PORT):
        _show_error(
            "8010 已被其他程序占用，无法启动控制台。\n"
            "请先关闭占用 8010 的程序后重试。")
        return 5
    else:
        _start_admin()
        if not _wait_admin():
            print("8010 控制台启动超时，请查看 data\\logs\\console-8010.log")
            _show_error("8010 控制台启动超时，请查看 data\\logs\\console-8010.log")
            return 1
    try:
        _ensure_services()
    except Exception as exc:
        print("启动服务时出错：%s" % exc)

    url = "http://127.0.0.1:%d/" % ADMIN_PORT
    no_browser = "--no-browser" in sys.argv or os.environ.get("UPDREAM_NO_BROWSER")
    if not no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    print("UpComfyUI 已就绪：%s" % url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())