"""UpComfyUI 网关控制台入口：python admin_server.py [--port 8010]"""

import argparse
import os
import sys
import threading
import time
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from updream_admin.api_v2 import Console  # noqa: E402
from updream_admin.app import ConsoleHandler, ConsoleServer  # noqa: E402
from updream_core import cloud_seed, config_store, paths, schema  # noqa: E402


def _print_banner(args, store, migration):
    try:
        data = store.read()
    except Exception as exc:
        print("[WARN] 读取配置失败：%s" % exc)
        return
    issues = schema.validate_config(data)
    errors = [i for i in issues if i.get("level") == "error"]
    warnings = [i for i in issues if i.get("level") == "warning"]
    print("=" * 64)
    print("  UpComfyUI 网关控制台")
    print("=" * 64)
    print("  地址      : http://%s:%d/" % (args.host, args.port))
    print("  配置文件  : %s" % store.path)
    print("  配置版本  : v%s" % data.get("version", 1))
    print("  端口/工作流: %d / %d" % (len(data.get("ports") or []),
                                    len(data.get("workflows") or [])))
    if migration.get("migrated"):
        print("  迁移      : v1 → v2 完成，备份 %s" % migration.get("backup", ""))
    elif migration.get("backup"):
        print("  备份      : %s" % migration.get("backup"))
    print("  配置问题  : %d error / %d warning" % (len(errors), len(warnings)))
    for issue in (errors + warnings)[:6]:
        print("    [%s] %s" % (issue.get("level", "info").upper(), issue.get("message")))
    print("-" * 64)
    print("  提示：控制台只管理配置与诊断；8000/8002/8004/8030 等业务端口保持独立。")
    print("=" * 64)


def main():
    parser = argparse.ArgumentParser(description="UpComfyUI 网关控制台（8010）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=8010, help="监听端口，默认 8010")
    parser.add_argument("--no-migrate", action="store_true", help="只读模式，不自动迁移配置")
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    # 运行时目录与临时目录都固定到项目 data 下，随目录整体迁移
    paths.ensure_data_dirs()
    os.environ["TEMP"] = paths.TEMP_DIR
    os.environ["TMP"] = paths.TEMP_DIR

    store = config_store.ConfigStore()
    migration = {}
    if args.no_migrate:
        try:
            data = store.read()
            issues = schema.validate_config(data)
            migration = {"migrated": False, "backup": "", "issues": issues}
        except Exception as exc:
            print("[ERROR] %s" % exc)
            return 2
    else:
        try:
            migration = store.ensure_v2()
        except config_store.ConfigError as exc:
            print("[ERROR] %s" % exc)
            print("[HINT] 可手动恢复 workflows.v1.bak.json 后重试")
            return 2
        except Exception as exc:
            print("[ERROR] 配置迁移失败：%s" % exc)
            return 2

    # 初始化包隔离模式：不读取本机 RunningHub 环境变量与 keys.json
    try:
        settings = (store.read().get("settings") or {})
    except Exception:
        settings = {}
    if settings.get("portable_isolated"):
        os.environ["UPDREAM_PORTABLE_ISOLATED"] = "1"
        for name in list(os.environ):
            if name.startswith("RUNNINGHUB") and name.endswith("KEY"):
                os.environ.pop(name, None)

    # RunningHub Key 已就绪时自动补齐内置云端工作流与端口
    if not args.no_migrate:
        try:
            seeded = cloud_seed.ensure_builtins(store)
            if seeded.get("added_workflows") or seeded.get("added_ports"):
                print("[INFO] 已补齐内置云端工作流 %d 个，端口 %s" % (
                    len(seeded.get("added_workflows") or []),
                    "、".join(seeded.get("added_ports") or []) or "无"))
        except Exception as exc:
            print("[WARN] 内置云端工作流补齐失败：%s" % exc)

    console = Console(store, migration)
    ConsoleHandler.console = console
    try:
        server = ConsoleServer((args.host, args.port), ConsoleHandler)
    except OSError as exc:
        print("[ERROR] 无法监听 %s:%d：%s" % (args.host, args.port, exc))
        print("[HINT] 端口被占用时可用 --port 8011 启动")
        return 3

    _print_banner(args, store, migration)

    def _request_console_shutdown():
        """终止服务时关闭控制台自身：延迟到当前响应写完后退出。"""
        stopper = threading.Timer(0.8, server.shutdown)
        stopper.daemon = True
        stopper.start()
        # 兜底：若优雅退出卡住，4.5 秒后强制结束进程，避免 8010 残留
        killer = threading.Timer(4.5, lambda: os._exit(0))
        killer.daemon = True
        killer.start()

    console.request_shutdown = _request_console_shutdown

    def _auto_scan_workflows():
        time.sleep(1.2)
        try:
            settings = store.read().get("settings") or {}
            # 默认不自动扫描；只允许在设置里显式开启，或用户在
            # 「工作流库 → 探测新增工作流」手动触发，避免启动时自动建端口。
            if settings.get("auto_scan_on_start") is not True:
                return
            from updream_core import workflow_sync
            result = workflow_sync.scan(source="startup")
            if result.get("imported") or result.get("failed"):
                print("[工作流] 扫描 %d 个，导入 %d 个，跳过 %d 个，待导出 %d 个" % (
                    result.get("scanned", 0), len(result.get("imported") or []),
                    len(result.get("skipped") or []), len(result.get("failed") or [])))
                if result.get("failed"):
                    print("[工作流] 转换失败的文件已放到：%s" % result.get("need_api_dir"))
        except Exception as exc:
            print("[WARN] 工作流自动扫描失败：%s" % exc)

    threading.Thread(target=_auto_scan_workflows, daemon=True).start()

    if args.open:
        threading.Timer(0.8, lambda: webbrowser.open(
            "http://%s:%d/" % (args.host, args.port))).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[INFO] 控制台已停止")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
