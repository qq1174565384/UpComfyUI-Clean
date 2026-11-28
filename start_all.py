"""一键启动 ComfyUI 与 workflows.json 中所有已启用端口。

由同目录的 start_all.bat 调用。服务全部在后台运行，
输出写入 data/logs（ComfyUI 为 comfyui.log，端口为 port-<端口>.log），
可在 8010 控制台的「控制台」页查看。"""

import json
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from updream_core import paths, port_process


def _load_config():
    config_path = os.path.join(paths.BASE_DIR, "workflows.json")
    with open(config_path, encoding="utf-8") as fp:
        data = json.load(fp)
    # 旧绝对路径就地改写，保证复制到新目录后仍能启动
    paths.normalize_config_paths(data)
    return data


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    dry_run = "--dry-run" in argv
    data = _load_config()
    ports = [p for p in data.get("ports") or [] if p.get("enabled", True) is not False]
    comfy = dict((data.get("base") or {}).get("comfyui") or {})

    print("=" * 56)
    print("UPdream 一键启动：ComfyUI + %d 个已启用端口" % len(ports))
    print("=" * 56)

    if dry_run:
        print("[dry-run] ComfyUI: %s" % (comfy.get("url") or "-"))
        for port in ports:
            print("[dry-run] 端口 %s · %s" % (port.get("id"), port.get("label") or ""))
        return 0

    comfy_dir = str(comfy.get("dir") or "").strip()
    if comfy_dir and os.path.isdir(paths.resolve(comfy_dir)):
        result = port_process.start_comfyui(comfy)
        print("[ComfyUI] %s" % (result.get("message") or result.get("error") or "已处理"))
    elif comfy_dir:
        print("[ComfyUI] 目录不存在，跳过：%s" % paths.resolve(comfy_dir))
    else:
        print("[ComfyUI] 未配置 base.comfyui，跳过")

    for port in ports:
        pid = port.get("id")
        result = port_process.start_port(pid)
        mark = "OK " if result.get("ok") else "ERR"
        print("[%s] 端口 %s · %s" % (mark, pid, result.get("message") or result.get("error") or ""))

    print()
    print("日志目录：%s" % port_process.LOG_DIR)
    print("可在 8010 控制台的「控制台」页查看各服务输出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
