# -*- coding: utf-8 -*-
"""分阶段回归检查（第 1-4 阶段 + 第 5 阶段拆分）。

一条命令跑完各阶段的验收项，全部只读、不启动任何业务端口：
  S1 标准冻结：interface_standards.json 结构与扩展/信封契约
  S2 适配器契约：tools/adapters_contract_check.py（子进程，逐端口对照）
  S3 槽位语义：预留槽 reserved、扩展槽接线、盘点基线是否过期
  S4 输出信封：envelope 纯函数（成功/运行中/失败/OpenAI Images/不覆盖）
  S5 管理台上下文：Console.mapping_catalog 只读调用（工作流 + CLI）
  S6 proxy 拆分：迁出模块就位、入口只做重导出
  S7 残留函数：事故后重放的 4 个函数行为锁定（纯函数，不走网络）

用法：
  python tools/stage_check.py
  python tools/stage_check.py --json
  python tools/stage_check.py --skip-contract
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
for entry in (str(ROOT), str(TOOLS)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from updream_core import adapters  # noqa: E402
from updream_core import envelope  # noqa: E402

WORKS_FILE = ROOT / "workflows.json"
STANDARD_FILE = ROOT / "data" / "interface_standards.json"
INVENTORY_FILE = ROOT / "data" / "standards_v1_inventory.json"
CONTRACT_SCRIPT = TOOLS / "adapters_contract_check.py"

RESULTS = []


def load_json(path, default=None):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


class Stage:
    """一个阶段的检查集合：记录每项断言与失败明细。"""

    def __init__(self, key, title):
        self.key = key
        self.title = title
        self.checks = 0
        self.failures = []

    def check(self, label, actual, expected):
        self.checks += 1
        if actual != expected:
            self.failures.append("%s\n      expected: %r\n      actual:   %r"
                                 % (label, expected, actual))

    def truth(self, label, condition, detail=""):
        self.checks += 1
        if not condition:
            self.failures.append(label + (("：%s" % detail) if detail else ""))

    def finish(self):
        RESULTS.append({
            "stage": self.key,
            "title": self.title,
            "checks": self.checks,
            "failures": self.failures,
            "ok": not self.failures,
        })


def stage_standards(standards):
    stage = Stage("S1", "标准冻结与结构契约")
    import standards_v1_audit as audit  # noqa: E402  tools 目录已加入 sys.path

    errors, warnings = audit.validate_standards(standards)
    stage.check("validate_standards errors", errors, [])
    stage.truth("schema.status=frozen",
                (standards.get("schema") or {}).get("status") == "frozen")
    tiers = (standards.get("schema") or {}).get("slot_tiers") or {}
    stage.check("slot_tiers.runtime_status", tiers.get("runtime_status"), "reserved")
    stage.check("slot_tiers.gap_accounting", tiers.get("gap_accounting"), False)
    stage.check("extension 槽位键",
                [slot.get("key") for slot in adapters.extension_slots(standards)],
                ["extra_params", "extra_media"])
    envelope_block = (standards.get("outputs") or {}).get("envelope") or {}
    stage.truth("outputs.envelope.version 存在", bool(envelope_block.get("version")))
    stage.finish()
    return warnings


def stage_contract():
    stage = Stage("S2", "适配器契约对照（子进程）")
    proc = subprocess.run([sys.executable, str(CONTRACT_SCRIPT)],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    tail = (proc.stdout or proc.stderr or "").strip().splitlines()
    stage.check("adapters_contract_check 退出码", proc.returncode, 0)
    stage.truth("契约输出包含通过标记",
                "契约对照通过" in (proc.stdout or ""),
                tail[-1] if tail else "无输出")
    stage.finish()
    return tail[-1] if tail else ""


def stage_slots(data, standards):
    stage = Stage("S3", "预留槽与扩展槽语义 + 盘点基线")
    inventory = load_json(INVENTORY_FILE, {})
    baseline = {str(item.get("port")): item for item in inventory.get("ports") or []}
    stage.truth("盘点文件存在", bool(baseline), str(INVENTORY_FILE))

    seen_reserved = 0
    for port in data.get("ports") or []:
        port_id = str(port.get("id"))
        desc = adapters.describe_adapter(data, port, standards)
        caps = desc.get("slot_capabilities") or {}
        for key, capability in caps.items():
            if capability.get("tier") != "reserved":
                continue
            seen_reserved += 1
            stage.check("%s 预留槽 %s" % (port_id, key),
                        capability.get("status"), "reserved")
            stage.truth("%s 预留槽 %s 不参与支持判定" % (port_id, key),
                        capability.get("supported") is False)
        extension = desc.get("extension") or {}
        stage.check("%s 扩展槽键" % port_id, extension.get("slots"),
                    ["extra_params", "extra_media"])
        entry = baseline.get(port_id) or {}
        stage.check("%s 扩展能力与盘点一致" % port_id,
                    extension.get("capabilities"),
                    (entry.get("extension") or {}).get("capabilities"))
        stage.check("%s 扩展接线与盘点一致" % port_id,
                    bool(extension.get("wired")),
                    bool((entry.get("extension") or {}).get("wired")))
        for key, capability in caps.items():
            stage.check("%s 槽位 %s 与盘点一致" % (port_id, key),
                        capability.get("status"),
                        (entry.get("slot_statuses") or {}).get(key))

    stage.truth("标准中存在预留槽", seen_reserved > 0, "见 media.*.slots 的 tier")
    stage.check("盘点端口数", (inventory.get("summary") or {}).get("port_count"),
                len(data.get("ports") or []))
    stage.check("盘点工作流数", (inventory.get("summary") or {}).get("workflow_count"),
                len(data.get("workflows") or []))
    stage.finish()


def stage_envelope():
    stage = Stage("S4", "输出信封纯函数")
    video = {"id": "t1", "status": "succeeded",
             "content": {"video_url": "http://x/v.mp4"}}
    attached = envelope.attach(video)
    stage.check("旧键保持不变", {k: attached[k] for k in video}, video)
    stage.check("schema", attached["envelope"]["schema"], envelope.SCHEMA)
    stage.check("version", attached["envelope"]["version"], envelope.VERSION)
    stage.check("状态", attached["envelope"]["status"], "succeeded")
    stage.check("媒体", attached["envelope"]["media"], "video")
    stage.check("条目", attached["envelope"]["items"], [{"url": "http://x/v.mp4"}])
    stage.check("任务号", attached["envelope"]["task_id"], "t1")

    running = envelope.attach({"id": "t2", "status": "running"})
    stage.check("运行中状态", running["envelope"]["status"], "running")
    stage.check("运行中条目为空", running["envelope"]["items"], [])

    failed = envelope.attach({"id": "t3", "status": "failed",
                              "error": {"message": "boom"}})
    stage.check("失败状态", failed["envelope"]["status"], "failed")
    stage.check("失败错误", failed["envelope"]["error"]["message"], "boom")

    images = envelope.attach({"created": 1, "data": [{"url": "http://x/i.png"}]},
                             status="succeeded")
    stage.check("OpenAI Images 媒体", images["envelope"]["media"], "image")
    stage.check("OpenAI Images 条目", images["envelope"]["items"],
                [{"url": "http://x/i.png"}])

    alias = envelope.attach({"id": "t4", "status": "success",
                             "content": {"image_url": "http://x/i.png"}})
    stage.check("success 归一化", alias["envelope"]["status"], "succeeded")
    stage.check("媒体推断", alias["envelope"]["media"], "image")

    custom = {"id": "t5", "status": "running", "envelope": {"status": "custom"}}
    stage.check("已有信封不覆盖", envelope.attach(custom), custom)
    stage.finish()


def stage_admin():
    stage = Stage("S5", "管理台映射上下文（只读）")
    from updream_admin.api_v2 import Console, ApiError  # noqa: E402

    console = Console()
    try:
        catalog = console.mapping_catalog({"port": ["8000"]})
    except ApiError as exc:
        stage.truth("8000 目录可读", False, str(exc))
        stage.finish()
        return
    extension = catalog.get("extension") or {}
    stage.check("8000 扩展槽键", extension.get("slots"),
                ["extra_params", "extra_media"])
    stage.truth("8000 扩展含 capabilities", bool(extension.get("capabilities")))
    standards_doc = catalog.get("standards") or {}
    stage.check("8000 引用的标准版本", standards_doc.get("version"), 1)
    reserved_slots = [slot for media in ("image", "video")
                      for slot in ((standards_doc.get("media") or {}).get(media) or {}).get("slots") or []
                      if slot.get("tier") == "reserved"]
    stage.truth("8000 标准包含预留槽", bool(reserved_slots))
    stage.truth("8000 UPdream 模型来源可用",
                (catalog.get("updream_model") or {}).get("source") in
                ("port", "media", "default"))

    for port_id in ("8024", "8008"):
        try:
            cli_catalog = console.mapping_catalog({"port": [port_id]})
        except ApiError as exc:
            stage.truth("%s 目录可读" % port_id, False, str(exc))
            continue
        slots = [item.get("slot") for item in
                 (cli_catalog.get("capabilities") or {}).get("cli_params") or []]
        stage.check("%s CLI 模式" % port_id, cli_catalog.get("mode"), "cli")
        for expected in ("reference_images", "reference_videos",
                         "reference_audios", "seed"):
            stage.truth("%s CLI 槽位包含 %s" % (port_id, expected),
                        expected in slots, "实际：%s" % slots)
        profile = cli_catalog.get("extension") or {}
        stage.truth("%s 扩展能力可读" % port_id, "capabilities" in profile)
    stage.finish()


def stage_split():
    """S6 入口拆分：迁出模块就位，入口只做重导出。"""
    stage = Stage("S6", "proxy 拆分（updream_proxy 包）")
    try:
        import proxy_runninghub as proxy
        from updream_proxy import logs, media_math, runninghub_client
    except Exception as exc:
        stage.truth("proxy 与 updream_proxy 可导入", False, repr(exc))
        stage.finish()
        return

    moved = {
        "log_debug": logs, "log_info": logs, "log_error": logs,
        "comfy_tier": media_math, "comfy_aspect": media_math,
        "comfy_selector_dims": media_math, "comfy_target_dims": media_math,
        "nearest_image_ratio": media_math, "image_ratio_from_size": media_math,
        "image_megapixels": media_math, "size_to_megapixels": media_math,
        "resolution_megapixels": media_math,
        "rh_submit_workflow": runninghub_client, "rh_query_task": runninghub_client,
        "rh_submit_magi2": runninghub_client, "rh_upload_media": runninghub_client,
        "annotate_video_prompt": runninghub_client,
    }
    for name, module in moved.items():
        obj = getattr(proxy, name, None)
        stage.truth("%s 来自 %s" % (name, module.__name__),
                    obj is getattr(module, name, object()))
    stage.truth("ProxyHandler._send_task_json 存在",
                hasattr(proxy.ProxyHandler, "_send_task_json"))
    stage.truth("入口不再自定义 log_debug",
                proxy.log_debug is logs.log_debug)
    stage.finish()


def _node(nodes, node_id, field):
    """按 nodeId + fieldName 取 fieldValue；缺失返回哨兵字符串，便于失败时直读。"""
    for item in nodes:
        if item.get("nodeId") == node_id and item.get("fieldName") == field:
            return item.get("fieldValue")
    return "<缺失>"


def stage_residue():
    """S7 残留函数行为锁定。

    这 4 个函数在截断事故后是按 pyc 指纹重放的，与事故前版本存在 2-4 字节
    指令差异。这里用纯函数用例把「当前已抽查验收」的行为钉住，防止后续拆分
    （B3）或重构悄悄改变端口对外表现。全部不联网、不读端口、不写配置。
    """
    stage = Stage("S7", "残留函数行为锁定（纯函数）")
    try:
        import proxy_runninghub as proxy
        from updream_proxy import runninghub_client as rhc
    except Exception as exc:
        stage.truth("proxy 与 runninghub_client 可导入", False, repr(exc))
        stage.finish()
        return

    # ---- magi2_ratio / magi2_duration：Magi-2 只认 6 个比例，其余一律 16:9 ----
    for raw, expected in (("16:9", "16:9"), ("21:9", "21:9"), ("9:16", "9:16"),
                          (" 1:1 ", "1:1"), ("4:3 (Standard)", "4:3"),
                          ("9:21", "16:9"), ("2:3", "16:9"),
                          ("adaptive", "16:9"), (None, "16:9")):
        stage.check("magi2_ratio(%r)" % (raw,), rhc.magi2_ratio(raw), expected)
    for raw, expected in ((5, 5), (3, 4), (4, 4), (7.6, 8), (99, 30), ("bad", 5)):
        stage.check("magi2_duration(%r)" % (raw,), rhc.magi2_duration(raw), expected)

    # ---- comfy_resolution：档位优先于 megapixels，最后按上下限裁剪 ----
    stage.check("480p 档位", proxy.comfy_resolution("16:9", None, "480p"),
                ("16:9 (Widescreen)", 0.4))
    stage.check("720p 档位", proxy.comfy_resolution("16:9", None, "720p"),
                ("16:9 (Widescreen)", 0.88))
    stage.check("1080p 也落在 0.88（本地靠超分补像素）",
                proxy.comfy_resolution("9:16", 4.0, "1080p"),
                ("9:16 (Portrait Widescreen)", 0.88))
    stage.check("档位外的 resolution 回落 megapixels",
                proxy.comfy_resolution("3:4", 2.5, "3k"),
                ("3:4 (Portrait Standard)", 2.5))
    stage.check("无档位无 mp 用默认 1.0", proxy.comfy_resolution("16:9", None, ""),
                ("16:9 (Widescreen)", 1.0))
    stage.check("mp 上限裁剪到 4.0", proxy.comfy_resolution("1:1", 99, ""),
                ("1:1 (Square)", 4.0))
    stage.check("自定义上限", proxy.comfy_resolution("16:9", None, "720p", max_megapixels=0.5),
                ("16:9 (Widescreen)", 0.5))
    stage.check("mp 下限裁剪到 0.1", proxy.comfy_resolution("1:1", 0.001, ""),
                ("1:1 (Square)", 0.1))
    stage.check("未知比例回落 16:9 标签", proxy.comfy_resolution("5:4", 1.0, ""),
                ("16:9 (Widescreen)", 1.0))
    stage.check("mp 非法字符串走默认值",
                proxy.comfy_resolution("1:1", "abc", "", default_megapixels=2.0),
                ("1:1 (Square)", 2.0))
    stage.check("全角冒号不做归一（保持未知→16:9）",
                proxy.comfy_resolution("16：9", 1.0, ""),
                ("16:9 (Widescreen)", 1.0))

    # ---- comfy_frames：24fps + 对齐 17n+5，时长夹在 5-15 秒 ----
    for raw, expected in ((5, 124), (6, 158), (999, 362), ("bad", 124)):
        stage.check("comfy_frames(%r)" % (raw,), proxy.comfy_frames(raw), expected)

    # ---- rh_build_node_info_list：整表等值锁定（非 direct_api 的最常见形态） ----
    build = proxy.rh_build_node_info_list
    plain = {"prompt_node": "6", "prompt_field": "text",
             "resolution_node": "12", "duration_node": "27",
             "duration_unit": "seconds", "seed_node": "3",
             "ref_image_nodes": ["20", "21"], "ref_video_nodes": [], "ref_audio_nodes": []}
    no_manual = {"ignore_resolution": False}
    nodes = build(plain, "a prompt", ["http://x/1.png"], [], [], "9:16", 8,
                  body_resolution="720p", seed=42, policy=no_manual)
    stage.check("基础映射整表", nodes, [
        {"nodeId": "6", "fieldName": "text", "fieldValue": "a prompt"},
        {"nodeId": "12", "fieldName": "aspect_ratio", "fieldValue": "9:16 (Portrait)"},
        {"nodeId": "12", "fieldName": "megapixels", "fieldValue": 0.5},
        {"nodeId": "12", "fieldName": "multiple", "fieldValue": 32},
        {"nodeId": "27", "fieldName": "value", "fieldValue": 8},
        {"nodeId": "3", "fieldName": "noise_seed", "fieldValue": 42},
        {"nodeId": "20", "fieldName": "image", "fieldValue": "http://x/1.png"},
    ])

    # comfy 比例标签只影响标签写法，比例语义不变
    comfy_nodes = build({"resolution_node": "12", "ratio_labels": "comfy"},
                        "p", [], [], [], "9:16", 5, policy=no_manual)
    stage.check("comfy 比例标签",
                _node(comfy_nodes, "12", "aspect_ratio"), "9:16 (Portrait Widescreen)")
    # direct_api：fieldName 统一为 value，reservation 用模型原生档位名
    direct_nodes = build({"direct_api": True, "prompt_node": "prompt",
                          "resolution_node": "aspectRatio", "resolution_field": "resolution",
                          "duration_node": "duration"},
                         "p", [], [], [], "4:3", 6, body_resolution="720p",
                         policy=no_manual)
    stage.check("direct_api 整表", direct_nodes, [
        {"nodeId": "prompt", "fieldName": "value", "fieldValue": "p"},
        {"nodeId": "aspectRatio", "fieldName": "value", "fieldValue": "4:3"},
        {"nodeId": "resolution", "fieldName": "value", "fieldValue": "768p"},
        {"nodeId": "duration", "fieldName": "value", "fieldValue": 6},
    ])

    # megapixels 优先级：手动 MP > 档位表 > 固定档位 > 请求 MP > 默认
    mp_map = {"resolution_node": "12", "resolution_mp_field": "megapixels",
              "default_megapixels": 0.5, "resolution_mp_map": {"2k": 1.5},
              "manual_megapixels": True, "fixed_megapixels": 0.7}
    manual = {"ignore_resolution": True, "user_megapixels": 1.2}
    stage.check("手动 MP 优先于档位表",
                _node(build(mp_map, "p", [], [], [], "16:9", 5,
                            body_resolution="2k", policy=manual), "12", "megapixels"), 1.2)
    stage.check("手动 MP 上限 4.0",
                _node(build(mp_map, "p", [], [], [], "16:9", 5, body_resolution="2k",
                            policy={"ignore_resolution": True, "user_megapixels": 9.0}),
                      "12", "megapixels"), 4.0)
    stage.check("忽略分辨率时不走手动 MP，改用档位表",
                _node(build(mp_map, "p", [], [], [], "16:9", 5,
                            body_resolution="2k", policy=no_manual), "12", "megapixels"), 1.5)
    stage.check("档位表未命中走固定档位",
                _node(build(mp_map, "p", [], [], [], "16:9", 5,
                            body_resolution="3k", policy=no_manual), "12", "megapixels"), 0.7)
    free_mp = {"resolution_node": "12", "resolution_mp_field": "megapixels",
               "default_megapixels": 0.5}
    stage.check("固定档位缺失时用请求 MP",
                _node(build(free_mp, "p", [], [], [], "16:9", 5, body_megapixels=2.2,
                            body_resolution="3k", policy=no_manual), "12", "megapixels"), 2.2)
    stage.check("请求 MP 缺失时用默认 0.5",
                _node(build(free_mp, "p", [], [], [], "16:9", 5,
                            body_resolution="3k", policy=no_manual), "12", "megapixels"), 0.5)
    sec = dict(mp_map, secondary_resolution_node="13", secondary_megapixels_ratio=0.385)
    sec_nodes = build(sec, "p", [], [], [], "16:9", 5, body_resolution="2k", policy=no_manual)
    stage.check("双遍一采像素按比例缩小",
                _node(sec_nodes, "13", "megapixels"), round(1.5 * 0.385, 4))
    stage.check("双遍一采沿用同一比例标签",
                _node(sec_nodes, "13", "aspect_ratio"), "16:9 (Widescreen)")
    stage.check("双遍一采强制 multiple=32",
                _node(sec_nodes, "13", "multiple"), 32)
    # megapixels_node 的 select 档位
    sel = {"resolution_node": "12", "megapixels_node": "30", "default_megapixels": 0.5}
    sel_nodes = build(sel, "p", [], [], [], "16:9", 5, body_resolution="720p", policy=no_manual)
    stage.check("select 档位 720p→2", _node(sel_nodes, "30", "select"), 2)
    stage.check("select 关闭手填模式", _node(sel_nodes, "30", "sel_mode"), False)
    stage.check("select 档位 480p→1",
                _node(build(sel, "p", [], [], [], "16:9", 5, body_resolution="480p",
                            policy=no_manual), "30", "select"), 1)
    stage.check("select 按请求 MP 二分（≤0.5→1）",
                _node(build(sel, "p", [], [], [], "16:9", 5, body_megapixels=0.4,
                            body_resolution="4k", policy=no_manual), "30", "select"), 1)

    # ---- _long_video_upload_cached：同一 URL 只上传一次 + 扩展名推导 ----
    uploads = []

    def fake_download(job, url):
        return b"raw-bytes", "video/mp4", None

    def fake_upload(rh_base, api_key, raw, filename="", mime=""):
        uploads.append({"filename": filename, "mime": mime, "raw": raw})
        return "rh_uploaded.mp4", None

    def fail_upload(*args, **kwargs):
        uploads.append("不应被调用")
        return None, "不应被调用"

    real_upload = proxy.rh_upload_bytes
    real_download = proxy._long_video_download_cached
    try:
        proxy._long_video_download_cached = fake_download

        proxy.rh_upload_bytes = fail_upload
        hit_job = {"media_files": {"http://x/a.png": "cached.png"}, "downloads": {}}
        stage.check("缓存命中直接返回",
                    proxy._long_video_upload_cached(hit_job, "http://x/a.png", "http://rh", "k"),
                    ("cached.png", None))
        stage.check("缓存命中不触发上传", uploads, [])

        proxy.rh_upload_bytes = fake_upload
        miss_job = {"media_files": {}, "downloads": {}}
        stage.check("首次上传返回文件名",
                    proxy._long_video_upload_cached(miss_job, "http://x/b.mp4", "http://rh", "k"),
                    ("rh_uploaded.mp4", None))
        stage.check("上传 mime 透传", uploads[-1]["mime"], "video/mp4")
        stage.check("上传原始字节透传", uploads[-1]["raw"], b"raw-bytes")
        stage.truth("临时文件名前缀 lv_",
                    uploads[-1]["filename"].startswith("lv_"), uploads[-1]["filename"])
        stage.truth("扩展名取自 MIME 表",
                    uploads[-1]["filename"].endswith(".mp4"), uploads[-1]["filename"])
        stage.check("上传结果写入缓存", miss_job["media_files"].get("http://x/b.mp4"),
                    "rh_uploaded.mp4")
        stage.check("二次调用命中缓存",
                    proxy._long_video_upload_cached(miss_job, "http://x/b.mp4", "http://rh", "k"),
                    ("rh_uploaded.mp4", None))
        stage.check("二次调用不重复上传", len(uploads), 1)

        proxy._long_video_download_cached = lambda job, url: (
            b"raw-bytes", "application/x-unknownlongext", None)
        proxy._long_video_upload_cached({"media_files": {}, "downloads": {}},
                                       "http://x/c.bin", "http://rh", "k")
        stage.truth("未知长扩展名回落 bin",
                    uploads[-1]["filename"].endswith(".bin"), uploads[-1]["filename"])
        stage.check("未知 MIME 仍透传", uploads[-1]["mime"], "application/x-unknownlongext")

        proxy._long_video_download_cached = lambda job, url: (None, None, "下载失败")
        stage.check("下载失败直接返回错误",
                    proxy._long_video_upload_cached({"media_files": {}, "downloads": {}},
                                                   "http://x/d.png", "http://rh", "k"),
                    (None, "下载失败"))

        proxy._long_video_download_cached = fake_download
        proxy.rh_upload_bytes = lambda *a, **k: (None, "上传失败")
        err_job = {"media_files": {}, "downloads": {}}
        stage.check("上传失败返回错误",
                    proxy._long_video_upload_cached(err_job, "http://x/e.mp4", "http://rh", "k"),
                    (None, "上传失败"))
        stage.check("上传失败不写缓存", err_job["media_files"], {})
    finally:
        proxy.rh_upload_bytes = real_upload
        proxy._long_video_download_cached = real_download
    stage.finish()


def render(json_mode):
    ok = all(item["ok"] for item in RESULTS)
    if json_mode:
        print(json.dumps({"ok": ok, "stages": RESULTS}, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    total = sum(item["checks"] for item in RESULTS)
    failed = sum(len(item["failures"]) for item in RESULTS)
    for item in RESULTS:
        mark = "PASS" if item["ok"] else "FAIL"
        print("[%s] %s %s（%d 项）" % (mark, item["stage"], item["title"], item["checks"]))
        for failure in item["failures"]:
            print("  - " + failure)
    print("-" * 56)
    print("总检查 %d 项，失败 %d 项 → %s" % (total, failed, "PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    json_mode = "--json" in sys.argv
    skip_contract = "--skip-contract" in sys.argv

    data = load_json(WORKS_FILE, {})
    standards = load_json(STANDARD_FILE, {})
    if not data or not standards:
        print("[FAIL] 缺少 workflows.json 或 data/interface_standards.json")
        return 1

    warnings = stage_standards(standards)
    if skip_contract:
        RESULTS.append({"stage": "S2", "title": "适配器契约对照（已跳过）",
                        "checks": 0, "failures": [], "ok": True})
    else:
        stage_contract()
    stage_slots(data, standards)
    stage_envelope()
    stage_admin()
    stage_split()
    stage_residue()

    if warnings and not json_mode:
        print("[WARN] 标准校验提示：%s" % "；".join(warnings))
    return render(json_mode)


if __name__ == "__main__":
    sys.exit(main())
