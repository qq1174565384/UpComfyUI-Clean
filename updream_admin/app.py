"""8010 控制台 HTTP 服务：静态页面 + /api/v2 路由。"""

import json
import mimetypes
import os
import posixpath
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from updream_core import config_store, paths

from .api_v2 import ApiError, Console


LONGVIDEO_UNDER_CONSTRUCTION = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>UpComfyUI · 长视频功能开发中</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
         background: radial-gradient(1200px 600px at 20% 0%, #1a1030 0%, #0b0a17 55%, #070610 100%);
         color: #f2f0ff; font-family: "Segoe UI", "Microsoft YaHei", system-ui, sans-serif; }
  .card { width: min(560px, calc(100vw - 48px)); padding: 40px 38px; border-radius: 20px;
          border: 1px solid rgba(251, 114, 153, .28); background: rgba(20, 18, 36, .86);
          box-shadow: 0 24px 80px rgba(0, 0, 0, .45); text-align: center; }
  .badge { display: inline-flex; align-items: center; gap: 8px; padding: 6px 14px; border-radius: 999px;
           background: rgba(251, 114, 153, .14); color: #fb7299; font-size: 12px; letter-spacing: .5px; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: #fb7299; box-shadow: 0 0 10px #fb7299; }
  h1 { margin: 20px 0 10px; font-size: 26px; }
  p { margin: 0 0 8px; color: #a9a5c4; font-size: 13.5px; line-height: 1.75; }
  a { display: inline-block; margin-top: 22px; padding: 10px 22px; border-radius: 10px;
      background: #fb7299; color: #fff; font-size: 13px; text-decoration: none; }
  a:hover { background: #ff86ac; }
</style>
</head>
<body>
  <div class="card">
    <span class="badge"><span class="dot"></span>UNDER CONSTRUCTION</span>
    <h1>长视频功能开发中</h1>
    <p>该功能暂时下线维护，后续版本开放。</p>
    <p>当前任务的视频生成、图片生成与端口映射均不受影响。</p>
    <a href="/">返回控制台</a>
  </div>
</body>
</html>"""


class ConsoleServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "UpdreamConsole/2.0"
    console = None  # 由 admin_server 注入

    # ---------------- 工具 ----------------

    def log_message(self, fmt, *args):
        return

    def _send(self, status, body, content_type, cache="no-store"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, status, payload):
        self._send(status, json.dumps(payload, ensure_ascii=False, indent=2),
                   "application/json; charset=utf-8")

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 8 * 1024 * 1024:
            raise ApiError(413, "请求体超过 8MB")
        content_type = (self.headers.get("Content-Type") or "").lower()
        if "application/json" not in content_type:
            raise ApiError(415, "请求必须是 application/json")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "JSON 解析失败：%s" % exc)
        if not isinstance(data, dict):
            raise ApiError(400, "请求体必须是 JSON 对象")
        return data

    def _serve_static(self, rel_path):
        rel_path = rel_path.lstrip("/").replace("\\", "/")
        rel_path = posixpath.normpath(rel_path)
        if rel_path.startswith("../") or rel_path == "..":
            self._send_json(403, {"ok": False, "error": "路径越界"})
            return
        absolute = os.path.join(paths.CONSOLE_STATIC_DIR, rel_path)
        if not os.path.isfile(absolute):
            self._send_json(404, {"ok": False, "error": "Not Found"})
            return
        mime = mimetypes.guess_type(absolute)[0] or "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript",):
            mime += "; charset=utf-8"
        with open(absolute, "rb") as f:
            body = f.read()
        # 入口页不缓存，避免控制台升级后仍加载旧导航；静态资源用版本查询串刷新
        cache = "no-store" if rel_path == "index.html" else "no-cache"
        self._send(200, body, mime, cache=cache)

    def _dispatch_error(self, exc):
        if isinstance(exc, ApiError):
            self._send_json(exc.status, {"ok": False, "error": exc.message})
        elif isinstance(exc, config_store.ConfigError):
            self._send_json(500, {"ok": False, "error": str(exc),
                                  "hint": "请检查 workflows.json，或使用 workflows.v1.bak.json 回滚"})
        elif isinstance(exc, ValueError):
            self._send_json(400, {"ok": False, "error": str(exc)})
        else:
            traceback.print_exc()
            self._send_json(500, {"ok": False, "error": "服务器内部错误：%s" % exc})

    # ---------------- GET ----------------

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        try:
            if path == "/":
                self._serve_static("index.html")
                return
            if path in ("/longvideo", "/long-video"):
                self._send(200, LONGVIDEO_UNDER_CONSTRUCTION, "text/html; charset=utf-8")
                return
            if path.startswith("/static/"):
                self._serve_static(path[len("/static/"):])
                return
            if path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return
            if path.startswith("/api/v2/"):
                self._handle_api_get(path, parse_qs(parsed.query))
                return
            if path.startswith("/api/"):
                self._send_json(404, {"ok": False, "error": "旧版 API 请访问对应端口",
                                      "hint": "8010 只提供 /api/v2/*"})
                return
            self._send_json(404, {"ok": False, "error": "Not Found"})
        except Exception as exc:
            self._dispatch_error(exc)

    def _handle_api_get(self, path, query):
        console = self.console
        parts = [unquote(p) for p in path.strip("/").split("/")]
        # ['api', 'v2', ...]
        rest = parts[2:]
        if rest == ["health"]:
            self._send_json(200, console.health())
            return
        if rest == ["update", "check"]:
            force = (query.get("force") or [""])[0] in ("1", "true", "yes")
            self._send_json(200, console.update_check(force))
            return
        if rest == ["system", "comfyui"]:
            self._send_json(200, console.system_comfyui())
            return
        if rest == ["overview"]:
            self._send_json(200, console.overview())
            return
        if rest == ["config"]:
            self._send_json(200, console.snapshot())
            return
        if rest == ["bases"]:
            self._send_json(200, console.snapshot())
            return
        if rest == ["fs", "dirs"]:
            remote = str(self.client_address[0] if self.client_address else "")
            if remote not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                self._send_json(403, {"ok": False, "error": "目录浏览仅支持本机访问"})
                return
            self._send_json(200, console.fs_dirs((query.get("path") or [""])[0]))
            return
        if rest == ["diagnostics"]:
            self._send_json(200, console.diagnostics())
            return
        if rest == ["workflows"]:
            self._send_json(200, console.workflows(query))
            return
        if rest == ["repair", "status"]:
            self._send_json(200, console.repair_status((query.get("job") or [""])[0]))
            return
        if rest == ["workflows", "scan"]:
            self._send_json(200, console.workflow_scan_status())
            return
        if rest == ["setup", "status"]:
            self._send_json(200, console.setup_status())
            return
        if rest == ["updream", "status"]:
            self._send_json(200, console.updream_status())
            return
        if rest == ["longvideo", "tasks"]:
            self._send_json(200, console.longvideo_tasks())
            return
        if rest == ["tasks"]:
            self._send_json(200, console.tasks_list(query))
            return
        if rest == ["tasks", "asset"]:
            mime, body = console.tasks_asset(query)
            self._send(200, body, mime)
            return
        if rest == ["updream", "configs"]:
            self._send_json(200, console.updream_configs())
            return
        if rest == ["updream", "models"]:
            self._send_json(200, console.updream_models())
            return
        if len(rest) >= 2 and rest[0] == "workflows":
            self._send_json(200, console.workflow_detail(rest[1]))
            return
        if rest == ["mapping", "catalog"]:
            self._send_json(200, console.mapping_catalog(query))
            return
        if rest == ["mapping", "cli-capabilities"]:
            self._send_json(200, console.mapping_cli_capabilities(query))
            return
        if rest == ["ports"]:
            self._send_json(200, console.ports())
            return
        if rest == ["pipelines"]:
            self._send_json(200, console.pipelines())
            return
        if rest == ["ports", "status"]:
            self._send_json(200, console.port_status())
            return
        if rest == ["console"]:
            self._send_json(200, console.console_index())
            return
        if rest == ["console", "log"]:
            self._send_json(200, console.console_log(
                (query.get("target") or ["comfy"])[0],
                (query.get("lines") or ["300"])[0],
            ))
            return
        if rest == ["templates"]:
            self._send_json(200, console.templates())
            return
        if rest == ["cli", "models"]:
            self._send_json(200, console.cli_list())
            return
        if rest == ["settings"]:
            self._send_json(200, console.settings_get())
            return
        if rest == ["tela"]:
            self._send_json(200, console.tela_config(query))
            return
        if rest == ["tela", "jobs"]:
            self._send_json(200, console.tela_jobs(query))
            return
        if rest == ["settings", "llm"]:
            self._send_json(200, console.llm_info())
            return
        if rest == ["llm", "endpoints"]:
            self._send_json(200, console.llm_endpoints())
            return
        if len(rest) == 3 and rest[0] == "export" and rest[1] == "workflow":
            self._send_json(200, console.export_workflow(unquote(rest[2])))
            return
        if len(rest) == 3 and rest[0] == "export" and rest[1] == "cli":
            self._send_json(200, console.export_cli(unquote(rest[2])))
            return
        if rest == ["export", "bundle"]:
            include = (query.get("include") or [""])[0]
            self._send_json(200, console.export_bundle(include))
            return
        if rest == ["chains"]:
            self._send_json(200, console.chains())
            return
        if len(rest) == 2 and rest[0] == "chains":
            self._send_json(200, console.export_chain(unquote(rest[1])))
            return
        if rest == ["migrate", "manifests"]:
            self._send_json(200, console.migrate_manifests())
            return
        if len(rest) == 4 and rest[0] == "templates" and rest[3] == "content":
            self._send_json(200, console.template_content(rest[1], rest[2]))
            return
        if len(rest) == 3 and rest[0] == "templates":
            self._send_json(200, {"template": console._template(rest[1], rest[2])})
            return
        if rest == ["p2p", "status"]:
            self._send_json(200, console.p2p_status())
            return
        if rest == ["p2p", "job"]:
            self._send_json(200, console.p2p_job(query))
            return
        if rest == ["p2p", "project"]:
            self._send_json(200, console.p2p_project(query))
            return
        if rest == ["p2p", "file"]:
            mime, body = console.p2p_file(query)
            self._send(200, body, mime)
            return
        if rest == ["p2p", "view"]:
            mime, body = console.p2p_view(query)
            self._send(200, body, mime)
            return
        if rest == ["p2p", "asset"]:
            mime, body = console.p2p_asset(query)
            self._send(200, body, mime)
            return
        self._send_json(404, {"ok": False, "error": "未知 API：%s" % path})

    # ---------------- POST ----------------

    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            if not path.startswith("/api/v2/"):
                self._send_json(404, {"ok": False, "error": "Not Found"})
                return
            body = self._read_json_body()
            self._handle_api_post(path, body)
        except Exception as exc:
            self._dispatch_error(exc)

    def _handle_api_post(self, path, body):
        console = self.console
        rest = [unquote(p) for p in path.strip("/").split("/")][2:]
        if rest == ["update", "apply"]:
            self._send_json(200, console.update_apply())
            return
        if rest == ["p2p", "config"]:
            self._send_json(200, console.p2p_save(body))
            return
        if rest == ["p2p", "refresh"]:
            self._send_json(200, console.p2p_refresh())
            return
        if rest == ["p2p", "quick-start"]:
            self._send_json(200, console.p2p_quick_start())
            return
        if rest == ["p2p", "quick-stop"]:
            self._send_json(200, console.p2p_quick_stop())
            return
        if rest == ["p2p", "submit"]:
            self._send_json(200, console.p2p_submit(body))
            return
        if rest == ["setup", "apply"]:
            self._send_json(200, console.setup_apply(body))
            return
        if rest == ["setup", "launch"]:
            self._send_json(200, console.setup_launch(body))
            return
        if rest == ["workflows", "scan"]:
            self._send_json(200, console.workflow_scan(body))
            return
        if rest == ["pipelines", "save"]:
            self._send_json(200, console.save_pipeline(body))
            return
        if rest == ["pipelines", "delete"]:
            self._send_json(200, console.delete_pipeline(body))
            return
        if rest == ["pipelines", "bind"]:
            self._send_json(200, console.bind_pipeline(body))
            return
        if rest == ["pipelines", "runtime"]:
            self._send_json(200, console.save_pipeline_runtime(body))
            return
        if rest == ["pipelines", "dry-run"]:
            self._send_json(200, console.dry_run_pipeline(body))
            return
        if rest == ["updream", "restart"]:
            self._send_json(200, console.updream_restart())
            return
        if rest == ["updream", "import"]:
            self._send_json(200, console.import_updream())
            return
        if rest == ["updream", "reset"]:
            self._send_json(200, console.reset_updream())
            return
        if rest == ["updream", "detect"]:
            self._send_json(200, console.updream_detect(body))
            return
        if rest == ["updream", "models"]:
            self._send_json(200, console.save_updream_model_mapping(body))
            return
        if rest == ["longvideo", "tasks"]:
            self._send_json(200, console.longvideo_submit(body))
            return
        if rest == ["longvideo", "tasks", "clear"]:
            self._send_json(200, console.longvideo_clear())
            return
        if len(rest) == 4 and rest[0] == "longvideo" and rest[1] == "tasks" and rest[3] == "cancel":
            self._send_json(200, console.longvideo_cancel(rest[2]))
            return
        if rest == ["settings", "updream"]:
            self._send_json(200, console.save_updream_path(body))
            return
        if rest == ["tela"]:
            self._send_json(200, console.save_tela_config(body))
            return
        if rest == ["import", "analyze"]:
            self._send_json(200, console.import_analyze(body))
            return
        if rest == ["import", "validate"]:
            self._send_json(200, console.import_validate(body))
            return
        if rest == ["import", "publish"]:
            self._send_json(200, console.import_publish(body))
            return
        if rest == ["cli", "models", "smoke"]:
            self._send_json(200, console.cli_model_smoke(body))
            return
        if rest == ["cli", "models"]:
            self._send_json(200, console.cli_update(body))
            return
        if rest == ["cli", "probe"]:
            self._send_json(200, console.cli_probe(body))
            return
        if rest == ["settings", "upscale"]:
            self._send_json(200, console.save_upscale(body))
            return
        if rest == ["settings", "llm", "enhancer"]:
            self._send_json(200, console.save_enhancer(body))
            return
        if rest == ["llm", "models"]:
            self._send_json(200, console.llm_models(body))
            return
        if rest == ["llm", "endpoints"]:
            self._send_json(200, console.save_llm_endpoint(body))
            return
        if rest == ["cli", "platforms"]:
            self._send_json(200, console.cli_platform_save(body))
            return
        if rest == ["cli", "platforms", "probe"]:
            self._send_json(200, console.cli_platform_probe(body))
            return
        if rest == ["import", "bundle"]:
            self._send_json(200, console.import_bundle(body))
            return
        if rest == ["chains", "preview"]:
            self._send_json(200, console.preview_chain(body))
            return
        if rest == ["chains", "import"]:
            self._send_json(200, console.import_chain(body))
            return
        if rest == ["process", "stop-all"]:
            self._send_json(200, console.process_stop_all())
            return
        if rest == ["system", "comfyui", "free-memory"]:
            self._send_json(200, console.free_comfyui_memory())
            return
        if rest == ["system", "llm", "free-memory"]:
            self._send_json(200, console.free_llm_memory())
            return
        if rest == ["process", "restart-all"]:
            self._send_json(200, console.process_restart_all())
            return
        if len(rest) == 4 and rest[0] == "process" and rest[1] == "port":
            self._send_json(200, console.process_port(rest[2], rest[3]))
            return
        if len(rest) == 3 and rest[0] == "process" and rest[1] == "comfyui":
            self._send_json(200, console.process_comfyui(rest[2]))
            return
        if rest == ["migrate", "scan"]:
            self._send_json(200, console.migrate_scan(body))
            return
        if rest == ["migrate", "apply"]:
            self._send_json(200, console.migrate_apply(body))
            return
        if rest == ["migrate", "rollback"]:
            self._send_json(200, console.migrate_rollback(body))
            return
        if rest == ["test", "comfyui"]:
            self._send_json(200, console.test_comfyui(body))
            return
        if rest == ["comfyui", "validate-dir"]:
            self._send_json(200, console.comfyui_validate_dir(body))
            return
        if rest == ["test", "llm"]:
            self._send_json(200, console.test_llm(body))
            return
        if rest == ["test", "enhancer"]:
            self._send_json(200, console.test_enhancer(body))
            return
        if rest == ["diag", "chat"]:
            self._send_json(200, console.diag_chat(body))
            return
        if rest == ["repair", "rtx"]:
            self._send_json(200, console.repair_rtx())
            return
        if rest == ["probe", "port"]:
            self._send_json(200, console.probe_port(body))
            return
        if len(rest) == 4 and rest[0] == "mapping" and rest[1] == "port" \
                and rest[3] == "media":
            self._send_json(200, console.set_port_media(rest[2], body))
            return
        if len(rest) == 4 and rest[0] == "mapping" and rest[1] == "port" \
                and rest[3] == "cli-model":
            self._send_json(200, console.set_port_cli_model(rest[2], body))
            return
        if len(rest) == 3 and rest[0] == "mapping" and rest[1] == "port":
            self._send_json(200, console.save_port_mapping(rest[2], body))
            return
        if len(rest) == 3 and rest[0] == "ports" and rest[2] == "workflow-settings":
            self._send_json(200, console.save_port_workflow_settings(rest[1], body))
            return
        if rest == ["ports"]:
            self._send_json(200, console.save_port(body))
            return
        if rest == ["ports", "reorder"]:
            self._send_json(200, console.reorder_ports(body.get("ids") or []))
            return
        if rest == ["templates"]:
            self._send_json(200, console.create_template(body.get("kind"), body))
            return
        if len(rest) == 3 and rest[0] == "templates":
            self._send_json(200, console.save_template(rest[1], rest[2], body))
            return
        if len(rest) == 4 and rest[0] == "templates" and rest[3] == "content":
            self._send_json(200, console.save_template_content(rest[1], rest[2], body))
            return
        if len(rest) == 3 and rest[0] == "workflows" and rest[2] == "repair":
            self._send_json(200, console.repair_workflow(rest[1]))
            return
        if len(rest) == 3 and rest[0] == "workflows" and rest[2] == "rename":
            self._send_json(200, console.rename_workflow(rest[1], body))
            return
        if len(rest) == 3 and rest[0] == "workflows" and rest[2] == "archive":
            self._send_json(200, console.archive_workflow(rest[1], body))
            return
        if len(rest) == 3 and rest[0] == "workflows" and rest[2] == "mapping":
            self._send_json(200, console.update_workflow_mapping(rest[1], body))
            return
        if len(rest) == 3 and rest[0] == "workflows" and rest[2] == "capabilities":
            self._send_json(200, console.update_workflow_capabilities(rest[1], body))
            return
        if len(rest) == 3 and rest[0] == "workflows" and rest[2] == "tuning":
            self._send_json(200, console.update_workflow_tuning(rest[1], body))
            return
        if len(rest) == 3 and rest[0] == "workflows" and rest[2] == "backends":
            self._send_json(200, console.update_workflow_backends(rest[1], body))
            return
        if len(rest) == 2 and rest[0] == "base":
            self._send_json(200, console.save_base(rest[1], body))
            return
        self._send_json(404, {"ok": False, "error": "未知 API：%s" % path})

    # ---------------- DELETE ----------------

    def do_DELETE(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            if not path.startswith("/api/v2/"):
                self._send_json(404, {"ok": False, "error": "Not Found"})
                return
            rest = [unquote(p) for p in path.strip("/").split("/")][2:]
            if len(rest) == 2 and rest[0] == "workflows":
                self._send_json(200, self.console.delete_workflow(rest[1]))
                return
            if len(rest) == 3 and rest[0] == "cli" and rest[1] == "models":
                self._send_json(200, self.console.cli_delete(rest[2]))
                return
            if len(rest) == 2 and rest[0] == "ports":
                self._send_json(200, self.console.delete_port(rest[1]))
                return
            if len(rest) == 3 and rest[0] == "templates":
                query = parse_qs(urlparse(self.path).query)
                force = str((query.get("force") or ["0"])[0]).lower() in ("1", "true", "yes")
                self._send_json(200, self.console.delete_template(rest[1], rest[2], force=force))
                return
            if len(rest) == 3 and rest[0] == "llm" and rest[1] == "endpoints":
                self._send_json(200, self.console.delete_llm_endpoint(rest[2]))
                return
            self._send_json(404, {"ok": False, "error": "未知 API：%s" % path})
        except Exception as exc:
            self._dispatch_error(exc)
