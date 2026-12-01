# -*- coding: utf-8 -*-
"""流水线接口等价性校验（阶段 1）。

把 ingest.request / route.model / emit.cloud_nodes / emit.comfy_workflow
四个步骤的输出，与 proxy_runninghub、adapters 里原函数的直接调用结果逐项对照，
证明「抽接口没有改变行为」。全部纯函数：不联网、不写配置、不起服务。

用法：python tools/pipeline_equiv_check.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from updream_core import (adapters, pipeline, pipeline_executors, pipeline_graph,
                          pipeline_runtime, pipeline_steps)  # noqa: E402
import proxy_runninghub as proxy  # noqa: E402

checks = 0
fails = []

POLICY = {"ignore_resolution": False}
DEFAULTS = {"default_ratio": "adaptive", "default_duration": 5}


def check(name, actual, expected):
    global checks
    checks += 1
    if actual != expected:
        fails.append((name, expected, actual))


def truth(name, value, detail=""):
    global checks
    checks += 1
    if not value:
        fails.append((name, True, detail or value))


def load_json(rel):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def case_ingest():
    body = {
        "content": [
            {"type": "text", "text": "一只猫在雨里走路"},
            {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}},
            {"type": "video_url", "video_url": "https://example.com/v.mp4"},
            {"type": "audio_url", "audio_url": {"url": "https://example.com/a.wav"}},
        ],
        "ratio": "9:16", "duration": 6, "resolution": "720p", "megapixels": 0.9,
    }
    ctx = pipeline.new_context(port_id="8000", body=body, backend="cloud")
    ctx["meta"]["output_policy"] = DEFAULTS
    pipeline.run_pipeline(ctx, [{"id": "ingest", "type": "ingest.request"}])

    prompt, images, videos, audios = proxy.parse_seedance_content(body["content"])
    check("ingest prompt", ctx["input"]["prompt_raw"], prompt)
    check("ingest images", ctx["input"]["images"], images)
    check("ingest videos", ctx["input"]["videos"], videos)
    check("ingest audios", ctx["input"]["audios"], audios)
    check("ingest media 项数", len(ctx["input"]["media"]),
          len(images) + len(videos) + len(audios))
    check("ingest ratio", ctx["request"]["ratio"], "9:16")
    check("ingest duration", ctx["request"]["duration"], 6)
    check("ingest resolution", ctx["request"]["resolution"], "720p")
    check("ingest megapixels", ctx["request"]["megapixels"], 0.9)
    check("ingest 媒体段同步", ctx["media"]["images"], images)

    body_default = {"content": [{"type": "text", "text": "x"}]}
    ctx2 = pipeline.new_context(body=body_default, backend="cloud")
    ctx2["meta"]["output_policy"] = DEFAULTS
    pipeline.run_pipeline(ctx2, [{"id": "ingest", "type": "ingest.request"}])
    check("缺省 ratio 回落策略", ctx2["request"]["ratio"], "adaptive")
    check("缺省 duration 回落策略", ctx2["request"]["duration"], 5)
    check("空素材", ctx2["input"]["media"], [])

    ctx3 = pipeline.new_context(body={"content": [], "aspect_ratio": "16:9"})
    ctx3["meta"]["output_policy"] = DEFAULTS
    pipeline.run_pipeline(ctx3, [{"id": "ingest", "type": "ingest.request"}])
    check("aspect_ratio 兜底", ctx3["request"]["ratio"], "16:9")

    check("parse_seedance_content 非字典项忽略",
          proxy.parse_seedance_content([None, 1, {"type": "text", "text": "ok"}])[0],
          "ok")


def case_model():
    data = load_json("workflows.json")
    templates = load_json("data/mapping_templates.json")
    models = templates.get("models") or {}
    selected = templates.get("selected_models") or {}
    ports = data.get("ports") or []
    truth("端口数 >= 12", len(ports) >= 12, len(ports))
    for port in ports:
        pid = port.get("id")
        ctx = pipeline.new_context(port_id=pid, backend="cloud")
        ctx["request"]["port_config"] = port
        ctx["request"]["models"] = models
        ctx["request"]["selected_models"] = selected
        pipeline.run_pipeline(ctx, [{"id": "model", "type": "route.model"}])
        picked = adapters.select_updream_model(port, models, selected)
        check("%s 模型 key" % pid, ctx["routing"]["model_key"], picked["key"])
        check("%s 模型 source" % pid, ctx["routing"]["model_source"], picked["source"])
        check("%s 模型对象" % pid, ctx["routing"]["model"], picked["model"])

    ctx = pipeline.new_context()
    ctx["request"]["port_config"] = {"id": "x", "type": "video", "updream_model": "nope"}
    ctx["request"]["models"] = {"v1": {"type": "video"}, "i1": {"type": "image"}}
    pipeline.run_pipeline(ctx, [{"id": "model", "type": "route.model"}])
    check("非法端口绑定回落默认", ctx["routing"]["model_key"], "v1")
    check("非法端口绑定来源", ctx["routing"]["model_source"], "default")


def case_cloud():
    data = load_json("workflows.json")
    wf = next((w for w in data.get("workflows") or []
               if w.get("id") == "runninghub_speed_h3_v2"), None)
    truth("找到云端视频工作流", bool(wf))
    if not wf:
        return
    mapping = wf.get("mapping") or {}
    ctx = pipeline.new_context(port_id="8000", backend="cloud", workflow=wf)
    ctx["input"]["prompt_raw"] = "云上测试提示词"
    ctx["prompt"]["seed"] = 12345
    ctx["media"] = {"images": ["https://example.com/a.png"], "videos": [], "audios": []}
    ctx["request"].update({"ratio": "9:16", "duration": 6,
                           "resolution": "720p", "megapixels": None})
    pipeline.run_pipeline(ctx, [{
        "id": "cloud", "type": "emit.cloud_nodes", "on_error": "abort",
        "params": {"wf": wf, "policy": POLICY},
    }])
    expected = proxy.rh_build_node_info_list(
        mapping, "云上测试提示词", ["https://example.com/a.png"], [], [],
        "9:16", 6, None, "720p", wf=wf, seed=12345, policy=POLICY)
    check("云端 nodeInfoList 整表", ctx["backend_payload"]["node_info_list"], expected)
    check("云端节点数非空", len(expected) > 0, True)


def case_comfy():
    template = {
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": ""}},
        "7": {"class_type": "KSampler", "inputs": {"seed": 0}},
    }
    wf = {"id": "tpl", "type": "video",
          "mapping": {"prompt_node": "6", "prompt_field": "text",
                      "seed_node": "7", "seed_field": "seed"}}
    ctx = pipeline.new_context(backend="local", workflow=wf)
    ctx["input"]["prompt_raw"] = "本地测试提示词"
    ctx["prompt"]["seed"] = 777
    ctx["media"] = {"images": ["updream_img_0_abc.png"], "videos": [], "audios": []}
    ctx["request"].update({"ratio": "16:9", "duration": 5,
                           "resolution": "", "megapixels": None})
    pipeline.run_pipeline(ctx, [{
        "id": "comfy", "type": "emit.comfy_workflow", "on_error": "abort",
        "params": {"wf": wf, "template": template},
    }])
    expected = proxy.comfy_build_workflow(
        template, wf, "本地测试提示词", ["updream_img_0_abc.png"], [],
        "16:9", 5, None, "", seed=777)
    check("本地工作流 JSON 整表", ctx["backend_payload"]["workflow"], expected)
    check("本地提示词写入节点",
          expected["6"]["inputs"]["text"], "本地测试提示词")

    ctx2 = pipeline.new_context(backend="local", workflow=wf)
    try:
        pipeline.run_step({"type": "emit.comfy_workflow",
                           "params": {"wf": wf}}, ctx2)
        check("缺模板必须报错", "未报错", "报错")
    except ValueError as exc:
        check("缺模板报错信息", "需要注入 workflow 模板" in str(exc), True)


def case_runner():
    def boom(ctx, params):
        raise RuntimeError("boom")

    def touch(ctx, params):
        ctx["meta"]["touched"] = ctx["meta"].get("touched", 0) + 1
        return ctx

    pipeline.register("test.boom", boom, kind="processor")
    pipeline.register("test.touch", touch, kind="processor")

    ctx = pipeline.new_context(backend="local")
    pipeline.run_pipeline(ctx, [
        {"id": "a", "type": "test.touch"},
        {"id": "skip", "type": "test.touch", "when": {"request.backend": "cloud"}},
        {"id": "b", "type": "test.boom", "on_error": "fallback"},
        {"id": "c", "type": "test.touch"},
    ])
    check("fallback 后继续执行", ctx["meta"]["touched"], 2)
    trace = ctx["meta"]["trace"]
    check("trace 条数", len(trace), 4)
    check("when 跳过标记", trace[1].get("skipped"), "when")
    check("失败步骤标记", trace[2].get("ok"), False)
    truth("trace 含耗时", isinstance(trace[0].get("ms"), float))

    ctx2 = pipeline.new_context(backend="local")
    try:
        pipeline.run_pipeline(ctx2, [{"id": "b", "type": "test.boom"},
                                     {"id": "c", "type": "test.touch"}])
        check("abort 抛出", False, True)
    except pipeline.PipelineError:
        check("abort 抛出", True, True)
    check("abort 不执行后续", ctx2["meta"].get("touched", 0), 0)

    ctx3 = pipeline.new_context()
    try:
        pipeline.run_pipeline(ctx3, [{"id": "x", "type": "nope"}])
        check("未注册类型报错", False, True)
    except pipeline.PipelineError:
        check("未注册类型报错", True, True)

    ctx4 = pipeline.new_context(port_id="8000", body={"content": []}, backend="cloud")
    ctx4["meta"]["output_policy"] = DEFAULTS
    pipeline.run_pipeline(ctx4, [{"id": "i", "type": "ingest.request"}])
    try:
        json.dumps(ctx4, ensure_ascii=False)
        check("上下文可 JSON 序列化", True, True)
    except (TypeError, ValueError) as exc:
        check("上下文可 JSON 序列化", False, str(exc))

    for step in pipeline.default_pipeline_v1():
        truth("默认流水线步骤已注册: %s" % step["type"],
              pipeline.get(step["type"]) is not None)

    ctx5 = pipeline.new_context()
    ctx5["input"]["prompt_raw"] = "原文"
    check("prompt_text 取原文", pipeline.prompt_text(ctx5), "原文")
    ctx5["prompt"]["final"] = "优化后"
    check("prompt_text 取改写结果", pipeline.prompt_text(ctx5), "优化后")


def case_media():
    downloaded = []
    uploaded = []

    def download(url):
        downloaded.append(url)
        if url.endswith(".wav"):
            return b"AUD", "audio/wav", None
        return b"IMG", "image/png", None

    def upload(raw, name):
        uploaded.append((raw, name))
        return "up_" + name, None

    def factory(prefix, ext):
        return "%s.%s" % (prefix, ext)

    def ext_of(mime, default):
        return "png" if str(mime).startswith("image/") else default

    common = {"download": download, "upload": upload,
              "name_factory": factory, "ext_of": ext_of}

    ctx = pipeline.new_context(backend="local")
    ctx["media"]["images"] = ["https://e/a.png", "https://e/b.png"]
    ctx["media"]["audios"] = ["https://e/c.wav"]
    pipeline.run_pipeline(ctx, [{
        "id": "media", "type": "media.ingest", "on_error": "abort",
        "params": dict(common, backend="local", cache={})}])
    check("本地图片文件名", ctx["media"]["image_names"],
          ["up_updream_img_0.png", "up_updream_img_1.png"])
    check("本地音频文件名", ctx["media"]["audio_names"], ["up_updream_aud_0.wav"])
    check("本地下载次数", len(downloaded), 3)
    check("上传原始字节", uploaded[0][0], b"IMG")
    check("ingested 标记", ctx["media"]["ingested"], True)

    downloaded.clear()
    uploaded.clear()
    cache = {"https://e/a.png": (b"CACHED", "image/png")}
    ctx2 = pipeline.new_context(backend="local")
    ctx2["media"]["images"] = ["https://e/a.png"]
    pipeline.run_pipeline(ctx2, [{
        "id": "media", "type": "media.ingest",
        "params": dict(common, backend="local", cache=cache)}])
    check("缓存命中不下载", downloaded, [])
    check("缓存命中用缓存字节", uploaded[0][0], b"CACHED")

    downloaded.clear()
    uploaded.clear()
    ctx3 = pipeline.new_context(backend="cloud")
    ctx3["media"]["images"] = ["https://e/a.png"]
    pipeline.run_pipeline(ctx3, [{
        "id": "media", "type": "media.ingest", "params": dict(common)}])
    check("云端不下载不上传", (downloaded, uploaded), ([], []))
    check("云端不产出文件名", ctx3["media"]["image_names"], [])

    def bad_download(url):
        return None, "", "网络错误"

    ctx4 = pipeline.new_context(backend="local")
    ctx4["media"]["images"] = ["https://e/x.png"]
    try:
        pipeline.run_pipeline(ctx4, [{
            "id": "media", "type": "media.ingest",
            "params": {"backend": "local", "download": bad_download,
                       "upload": upload}}])
        check("下载失败抛错", False, True)
    except pipeline.PipelineError as exc:
        check("下载失败抛错", "参考图上传失败" in str(exc), True)

    template = {"6": {"class_type": "CLIPTextEncode", "inputs": {"text": ""}},
                "20": {"class_type": "LoadImage", "inputs": {"image": ""}}}
    wf = {"id": "tpl", "type": "video",
          "mapping": {"prompt_node": "6", "prompt_field": "text",
                      "ref_image_nodes": ["20"]}}
    ctx5 = pipeline.new_context(backend="local", workflow=wf)
    ctx5["input"]["prompt_raw"] = "链路提示词"
    ctx5["media"]["images"] = ["https://e/a.png"]
    ctx5["request"].update({"ratio": "16:9", "duration": 5})
    pipeline.run_pipeline(ctx5, [
        {"id": "media", "type": "media.ingest",
         "params": dict(common, backend="local", cache={})},
        {"id": "comfy", "type": "emit.comfy_workflow", "on_error": "abort",
         "params": {"wf": wf, "template": template}},
    ])
    expected = proxy.comfy_build_workflow(
        template, wf, "链路提示词", ["up_updream_img_0.png"], [],
        "16:9", 5, None, "", seed=None)
    check("入站后本地工作流整表", ctx5["backend_payload"]["workflow"], expected)


def case_prompt():
    cfg = {"enabled": True, "llm": "runninghub", "model": "m1",
           "max_images": 6, "rules_file": "prompt_rules_video.md"}

    def make_ctx(backend="cloud", media="video", prompt="原始提示词"):
        ctx = pipeline.new_context(port_id="8000", backend=backend, media=media)
        ctx["request"].update({"ratio": "9:16", "duration": 6})
        ctx["input"]["prompt_raw"] = prompt
        ctx["media"]["images"] = ["https://e/a.png"]
        return ctx

    stored = {}

    def cache_store(key, raw, final, seed=None):
        stored[key] = {"raw": raw, "prompt": final, "seed": seed}

    enh_calls = []

    def enhancer(prompt, images, videos, audios, cfg2, api_key, downloader, **kw):
        enh_calls.append(list(images))
        return ("PROMPT：一只猫在雨中行走\nNEGATIVE：模糊",
                {"https://e/a.png": (b"IMG", "image/png")}, None)

    media_store = {}
    ctx = make_ctx()
    pipeline.run_pipeline(ctx, [{
        "id": "enh", "type": "process.prompt_enhance", "on_error": "abort",
        "params": {"scope": "cloud", "cfg": cfg, "enhancer": enhancer,
                   "cache_lookup": lambda key: None, "cache_store": cache_store,
                   "media_store": media_store}}])
    cleaned = proxy._clean_video_prompt("PROMPT：一只猫在雨中行走\nNEGATIVE：模糊")
    check("优化后清洗结果", ctx["prompt"]["final"], cleaned)
    check("标记已增强", ctx["prompt"]["enhanced"], True)
    truth("生成了 seed", isinstance(ctx["prompt"]["seed"], int))
    key = proxy._prompt_cache_key("cloud", "原始提示词", 6, "9:16", cfg, 1, 0, 0)
    check("缓存 key 与原函数一致", ctx["meta"]["cache_key"], key)
    check("缓存写入提示词", (stored.get(key) or {}).get("prompt"), cleaned)
    check("缓存写入原文", (stored.get(key) or {}).get("raw"), "原始提示词")
    check("增强器收到参考图", enh_calls, [["https://e/a.png"]])
    check("媒体缓存回传", media_store,
          {"https://e/a.png": (b"IMG", "image/png")})

    enh_calls.clear()
    hit = {"prompt": "缓存分镜正文\nNEGATIVE：模糊", "seed": 99}
    ctx2 = make_ctx()
    pipeline.run_pipeline(ctx2, [{
        "id": "enh", "type": "process.prompt_enhance",
        "params": {"scope": "cloud", "cfg": cfg, "enhancer": enhancer,
                   "cache_lookup": lambda key: dict(hit),
                   "cache_store": cache_store}}])
    check("缓存命中不调增强器", enh_calls, [])
    check("缓存命中保留 seed", ctx2["prompt"]["seed"], 99)
    check("缓存命中清洗结果", ctx2["prompt"]["final"],
          proxy._clean_video_prompt(hit["prompt"]))
    check("缓存命中标记", ctx2["meta"].get("cache_hit"), True)

    def failing(prompt, images, videos, audios, cfg2, api_key, downloader, **kw):
        return None, {}, "LLM 超时"

    ctx3 = make_ctx()
    pipeline.run_pipeline(ctx3, [{
        "id": "enh", "type": "process.prompt_enhance", "on_error": "fallback",
        "params": {"scope": "cloud", "cfg": cfg, "enhancer": failing,
                   "cache_lookup": lambda key: None, "cache_store": cache_store}}])
    check("失败回退保留原文", pipeline.prompt_text(ctx3), "原始提示词")
    check("失败写入 trace", ctx3["meta"]["trace"][0]["ok"], False)

    ctx4 = make_ctx()
    try:
        pipeline.run_pipeline(ctx4, [{
            "id": "enh", "type": "process.prompt_enhance", "on_error": "abort",
            "params": {"scope": "cloud", "cfg": cfg, "enhancer": failing,
                       "cache_lookup": lambda key: None,
                       "cache_store": cache_store}}])
        check("失败按严格策略中止", False, True)
    except pipeline.PipelineError as exc:
        check("失败按严格策略中止", "LLM 超时" in str(exc), True)

    enh_calls.clear()
    ctx5 = make_ctx()
    pipeline.run_pipeline(ctx5, [{
        "id": "enh", "type": "process.prompt_enhance",
        "params": {"cfg": {"enabled": False}}}])
    check("关闭时跳过优化", (enh_calls, ctx5["prompt"]["final"]), ([], None))

    def image_enhancer(prompt, images, videos, audios, cfg2, api_key,
                       downloader, **kw):
        return "PROMPT：一只猫\nNEGATIVE：模糊", {}, None

    ctx6 = make_ctx(media="image", prompt="原始图片提示词")
    pipeline.run_pipeline(ctx6, [{
        "id": "enh", "type": "process.prompt_enhance",
        "params": {"scope": "image", "cfg": cfg, "enhancer": image_enhancer,
                   "cache_lookup": lambda key: None,
                   "cache_store": cache_store}}])
    check("图片作用域清洗", ctx6["prompt"]["final"],
          proxy._clean_image_prompt("PROMPT：一只猫\nNEGATIVE：模糊"))


def case_executor():
    ex = pipeline_executors
    wf = {"id": "w", "workflow_id": "rh_wf_1", "instance_type": "plus",
          "endpoint_type": "workflow"}
    ctx = pipeline.new_context(port_id="8000", backend="cloud", workflow=wf)
    nodes = [{"nodeId": "1", "fieldName": "text", "fieldValue": "x"}]
    ctx["backend_payload"]["node_info_list"] = list(nodes)
    ctx["request"]["rh_base"] = "https://rh.test"
    ctx["request"]["api_key"] = "k1"
    submit_calls = []

    def submit(*args):
        submit_calls.append(args)
        return "task_1", None

    pipeline.run_pipeline(ctx, [{
        "id": "sub", "type": "execute.submit", "on_error": "abort",
        "params": {"executor": "runninghub", "submit": submit}}])
    check("云端提交参数", submit_calls[0],
          ("https://rh.test", "k1", "rh_wf_1", nodes, "plus", "workflow"))
    check("云端句柄", ctx["meta"]["handle"]["task_id"], "task_1")
    check("提交后状态", ctx["meta"]["status"], "running")
    check("路由记录执行器", ctx["routing"]["executor"], "runninghub")

    results = [{"type": "video", "url": "https://cdn/x.mp4"}]
    pipeline.run_pipeline(ctx, [{
        "id": "poll", "type": "execute.poll",
        "params": {"executor": "runninghub",
                   "query": lambda base, key, tid: ("SUCCESS", results, "")}}])
    check("云端轮询状态", ctx["meta"]["status"], "succeeded")
    check("云端视频地址", ctx["artifact"]["video_url"],
          proxy.ProxyHandler._extract_video_url(results))

    ctx2 = pipeline.new_context(backend="cloud")
    ctx2["meta"]["handle"] = {"executor": "runninghub", "task_id": "t2"}
    pipeline.run_pipeline(ctx2, [{
        "id": "poll", "type": "execute.poll",
        "params": {"executor": "runninghub",
                   "query": lambda base, key, tid: ("FAILED", None, "任务失败")}}])
    check("云端失败状态", ctx2["meta"]["status"], "failed")
    check("云端失败错误", ctx2["meta"]["error"], "任务失败")
    check("失败不写产物", ctx2["artifact"]["video_url"], "")

    ctx2b = pipeline.new_context(backend="cloud")
    ctx2b["meta"]["handle"] = {"executor": "runninghub", "task_id": "t3"}
    pipeline.run_pipeline(ctx2b, [{
        "id": "poll", "type": "execute.poll",
        "params": {"executor": "runninghub",
                   "query": lambda base, key, tid: ("RUNNING", None, "")}}])
    check("云端进行中状态", ctx2b["meta"]["status"], "running")
    check("进行中不写产物", ctx2b["artifact"]["video_url"], "")

    wf2 = {"6": {"class_type": "X", "inputs": {}}}
    ctx3 = pipeline.new_context(backend="local")
    ctx3["backend_payload"]["workflow"] = wf2
    comfy_calls = []

    def comfy_submit(wf_arg, timeout=120, extra_workflow=None):
        comfy_calls.append((wf_arg, extra_workflow))
        return "pid_1", None

    pipeline.run_pipeline(ctx3, [{
        "id": "sub", "type": "execute.submit", "on_error": "abort",
        "params": {"executor": "comfyui", "submit": comfy_submit}}])
    check("本地提交参数", comfy_calls[0], (wf2, None))
    check("本地句柄", ctx3["meta"]["handle"]["prompt_id"], "pid_1")

    item = {"filename": "a.mp4", "type": "output", "subfolder": ""}
    pipeline.run_pipeline(ctx3, [{
        "id": "poll", "type": "execute.poll",
        "params": {"executor": "comfyui", "host": "127.0.0.1:8012",
                   "query": lambda pid: ("success", item, "")}}])
    check("本地轮询状态", ctx3["meta"]["status"], "succeeded")
    check("本地视频地址", ctx3["artifact"]["video_url"],
          proxy.ProxyHandler._comfy_view_url("127.0.0.1:8012", item))
    check("本地视频条目", ctx3["artifact"]["video_item"], item)

    ctx4 = pipeline.new_context(backend="local")
    ctx4["meta"]["handle"] = {"executor": "comfyui", "prompt_id": "p2"}
    pipeline.run_pipeline(ctx4, [{
        "id": "poll", "type": "execute.poll",
        "params": {"executor": "comfyui",
                   "query": lambda pid: ("failed", None, "本地失败")}}])
    check("本地失败状态", ctx4["meta"]["status"], "failed")
    check("本地失败错误", ctx4["meta"]["error"], "本地失败")

    ctx5 = pipeline.new_context(backend="cli")
    pipeline.run_pipeline(ctx5, [{
        "id": "sub", "type": "execute.submit", "on_error": "abort",
        "params": {"executor": "cli",
                   "submit": lambda c, p: {"job_id": "j1"}}}])
    check("CLI 句柄", ctx5["meta"]["handle"], {"executor": "cli", "job_id": "j1"})
    pipeline.run_pipeline(ctx5, [{
        "id": "poll", "type": "execute.poll",
        "params": {"executor": "cli",
                   "poll": lambda h, p: {"status": "SUCCESS",
                                         "video_url": "file:///tmp/a.mp4"}}}])
    check("CLI 状态归一", ctx5["meta"]["status"], "succeeded")
    check("CLI 产物", ctx5["artifact"]["video_url"], "file:///tmp/a.mp4")

    ctx6 = pipeline.new_context(backend="cli")
    try:
        pipeline.run_pipeline(ctx6, [{"id": "sub", "type": "execute.submit",
                                      "params": {"executor": "cli"}}])
        check("CLI 未注入应报错", False, True)
    except pipeline.PipelineError as exc:
        check("CLI 未注入应报错", "请注入 submit" in str(exc), True)

    ctx7 = pipeline.new_context(backend="cloud")
    try:
        pipeline.run_pipeline(ctx7, [{"id": "sub", "type": "execute.submit",
                                      "params": {"executor": "nope"}}])
        check("未知执行器应报错", False, True)
    except pipeline.PipelineError as exc:
        check("未知执行器应报错", "未知执行器" in str(exc), True)

    for raw, want in (("SUCCESS", "succeeded"), ("done", "succeeded"),
                      ("QUEUED", "running"), ("error", "failed"),
                      ("weird", "running")):
        check("状态归一 %s" % raw, ex.normalize_result({"status": raw})["status"], want)
    check("执行器注册", [e["name"] for e in ex.registered_executors()],
          ["cli", "comfyui", "runninghub"])
    check("提交步骤类别", pipeline.get("execute.submit")["kind"], "executor")
    check("轮询步骤类别", pipeline.get("execute.poll")["kind"], "executor")


def case_gray():
    data = load_json("workflows.json")
    wf = next((w for w in data.get("workflows") or []
               if w.get("id") == "runninghub_speed_h3_v2"), None)
    truth("灰度对照使用云端视频工作流", bool(wf))
    if not wf:
        return
    mapping = wf.get("mapping") or {}
    prompt = "灰度对照提示词"
    images = ["https://example.com/a.png"]
    actual = proxy.rh_build_node_info_list(
        mapping, prompt, images, [], [], "9:16", 6, None, "720p",
        wf=wf, seed=12345, policy=POLICY)

    real_cfg = proxy.pipeline_gray_cfg
    real_log_error = proxy.log_error
    real_log_debug = proxy.log_debug
    proxy.log_error = lambda *a, **k: None
    proxy.log_debug = lambda *a, **k: None

    def run(actual_nodes):
        return proxy.pipeline_shadow_cloud_nodes(
            "8000", wf, mapping, prompt, images, [], [],
            "9:16", 6, None, "720p", 12345, POLICY, actual_nodes, label="test")

    try:
        proxy.pipeline_gray_cfg = lambda: {"enabled": False, "mode": "shadow",
                                           "backends": ["cloud"], "ports": [],
                                           "max_logs": 20}
        check("灰度关闭不执行", run(actual), None)
        proxy.pipeline_gray_cfg = lambda: {"enabled": True, "mode": "shadow",
                                           "backends": ["cloud"], "ports": ["9999"],
                                           "max_logs": 20}
        check("端口不在白名单跳过", run(actual), None)
        proxy.pipeline_gray_cfg = lambda: {"enabled": True, "mode": "shadow",
                                           "backends": ["local"], "ports": [],
                                           "max_logs": 20}
        check("后端不在白名单跳过", run(actual), None)
        proxy.pipeline_gray_cfg = lambda: {"enabled": True, "mode": "shadow",
                                           "backends": ["cloud"], "ports": [],
                                           "max_logs": 20}
        check("灰度对照结果一致", run(actual), True)
        bad = list(actual) + [{"nodeId": "x", "fieldName": "y", "fieldValue": "z"}]
        check("灰度对照能发现差异", run(bad), False)

        template = {"6": {"class_type": "CLIPTextEncode", "inputs": {"text": ""}}}
        wf2 = {"id": "tpl", "type": "video",
               "mapping": {"prompt_node": "6", "prompt_field": "text"}}
        actual2 = proxy.comfy_build_workflow(
            template, wf2, "本地灰度", ["a.png"], [], "16:9", 5, None, "", seed=9)

        def run_local(nodes):
            return proxy.pipeline_shadow_comfy_workflow(
                "8028", wf2, template, "本地灰度", ["a.png"], [],
                "16:9", 5, None, "", 9, nodes, label="test")

        proxy.pipeline_gray_cfg = lambda: {"enabled": True, "mode": "shadow",
                                           "backends": ["cloud"], "ports": [],
                                           "max_logs": 20}
        check("本地链路不在白名单跳过", run_local(actual2), None)
        proxy.pipeline_gray_cfg = lambda: {"enabled": True, "mode": "shadow",
                                           "backends": ["local"], "ports": [],
                                           "max_logs": 20}
        check("本地灰度对照一致", run_local(actual2), True)
        bad2 = {"6": {"class_type": "CLIPTextEncode", "inputs": {"text": "差异"}}}
        check("本地灰度能发现差异", run_local(bad2), False)
    finally:
        proxy.pipeline_gray_cfg = real_cfg
        proxy.log_error = real_log_error
        proxy.log_debug = real_log_debug

    snap = proxy.pipeline_gray_snapshot()
    check("灰度计数 total", snap["total"], 4)
    check("灰度计数 match", snap["match"], 2)
    check("灰度计数 mismatch", snap["mismatch"], 2)
    check("差异定位下标", proxy._first_diff([1, 2, 3], [1, 9, 3]),
          "第 1 项不一致: 2 != 9")
    check("差异定位长度", proxy._first_diff([1], [1, 2]), "长度不一致: 1 != 2")


def case_active():
    data = load_json("workflows.json")
    wf = next((w for w in data.get("workflows") or []
               if w.get("id") == "runninghub_speed_h3_v2"), None)
    truth("正式模式使用云端视频工作流", bool(wf))
    if not wf:
        return
    mapping = wf.get("mapping") or {}
    prompt = "正式模式提示词"
    images = ["https://example.com/a.png"]
    actual = proxy.rh_build_node_info_list(
        mapping, prompt, images, [], [], "9:16", 6, None, "720p",
        wf=wf, seed=12345, policy=POLICY)

    real_cfg = proxy.pipeline_gray_cfg
    real_bound = pipeline_runtime.bound_pipeline
    real_log_error = proxy.log_error
    real_log_debug = proxy.log_debug
    proxy.log_error = lambda *a, **k: None
    proxy.log_debug = lambda *a, **k: None

    def snapshot():
        return proxy.pipeline_gray_snapshot()

    def bind_steps(steps):
        pipeline_runtime.bound_pipeline = lambda port_id: (
            {"id": "qa_active", "steps": steps} if str(port_id) == "8000" else None)

    def run_cloud(nodes):
        return proxy.pipeline_apply_cloud_nodes(
            "8000", wf, mapping, prompt, images, [], [],
            "9:16", 6, None, "720p", 12345, POLICY, nodes, label="test")

    try:
        proxy._PIPELINE_GRAY_STATS.update(
            {"total": 0, "match": 0, "mismatch": 0, "skip": 0, "last": ""})
        proxy.pipeline_gray_cfg = lambda: {"enabled": True, "mode": "active",
                                           "backends": ["cloud"], "ports": [],
                                           "max_logs": 20}
        pipeline_runtime.bound_pipeline = lambda port_id: None
        check("正式模式未绑定保留旧结果", run_cloud(actual) is actual, True)
        check("正式模式未绑定不计数", snapshot()["total"], 0)

        bind_steps(pipeline.default_pipeline_v1())
        check("正式模式不再重建后端参数", run_cloud(actual) is actual, True)
        check("正式模式不参与对照计数", snapshot()["total"], 0)

        # 正式模式的参数处理在请求入口完成：只改标准层取值
        bind_steps([{"id": "rules", "type": "process.param_rules",
                     "enabled": True, "when": {}, "on_error": "fallback",
                     "params": {"rules": [
                         {"slot": "prompt", "enabled": True,
                          "ops": [{"op": "trim", "enabled": True, "params": {}}]},
                         {"slot": "duration", "enabled": True,
                          "ops": [{"op": "clamp", "enabled": True,
                                   "params": {"min": 1, "max": 15}}]},
                     ]}}])
        proc = proxy.pipeline_process_request(
            "8000", wf, {"prompt": "  正式模式提示词  ", "ratio": "9:16",
                         "duration": 99, "resolution": "720p",
                         "megapixels": None, "images": images,
                         "videos": [], "audios": []}, label="test")
        truth("正式模式参数处理生效", bool(proc and proc.get("applied")))
        if proc:
            check("参数处理提示词去空白", proc["prompt"], "正式模式提示词")
            check("参数处理时长钳制", proc["duration"], 15)

        bind_steps(pipeline.default_pipeline_v1())
        check("无处理动作时不生效",
              proxy.pipeline_process_request(
                  "8000", wf, {"prompt": "  x  ", "ratio": "",
                               "duration": 5, "resolution": "",
                               "megapixels": None, "images": images,
                               "videos": [], "audios": []}, label="test"), None)

        proxy.pipeline_gray_cfg = lambda: {"enabled": False, "mode": "off",
                                           "backends": ["cloud"], "ports": [],
                                           "max_logs": 20}
        check("正式模式关闭保留旧结果", run_cloud(actual) is actual, True)
        check("关闭后参数处理不生效",
              proxy.pipeline_process_request(
                  "8000", wf, {"prompt": "  x  "}, label="test"), None)

        template = {"6": {"class_type": "CLIPTextEncode", "inputs": {"text": ""}}}
        wf2 = {"id": "tpl", "type": "video",
               "mapping": {"prompt_node": "6", "prompt_field": "text"}}
        actual2 = proxy.comfy_build_workflow(
            template, wf2, "本地正式", ["a.png"], [], "16:9", 5, None, "", seed=9)
        proxy.pipeline_gray_cfg = lambda: {"enabled": True, "mode": "active",
                                           "backends": ["local"], "ports": [],
                                           "max_logs": 20}
        bind_steps(pipeline.default_pipeline_v1())
        got2 = proxy.pipeline_apply_comfy_workflow(
            "8000", wf2, template, "本地正式", ["a.png"], [],
            "16:9", 5, None, "", 9, actual2, label="test")
        check("正式模式本地保留旧结果", got2 is actual2, True)
    finally:
        proxy.pipeline_gray_cfg = real_cfg
        pipeline_runtime.bound_pipeline = real_bound
        proxy.log_error = real_log_error
        proxy.log_debug = real_log_debug


def case_graph():
    graph = pipeline_graph.default_graph()
    result = pipeline_graph.validate_graph(graph)
    truth("默认图校验通过", result["ok"], result["errors"])
    check("默认图节点数", len(graph["nodes"]), len(pipeline.default_pipeline_v1()))
    check("默认图拓扑顺序", pipeline_graph.topological_order(graph),
          ["ingest", "model", "cloud", "comfy"])
    cloud_inputs = graph["nodes"]["cloud"]["inputs"]
    truth("云端节点连到入参", str((cloud_inputs.get("media.images") or [""])[0]) == "ingest",
          cloud_inputs.get("media.images"))
    truth("云端节点连到画幅", str((cloud_inputs.get("request.ratio") or [""])[0]) == "ingest",
          cloud_inputs.get("request.ratio"))
    truth("图片构建节点连到入参",
          str((graph["nodes"]["comfy"]["inputs"].get("request.ratio") or [""])[0]) == "ingest")

    data = load_json("workflows.json")
    wf = next((w for w in data.get("workflows") or []
               if w.get("id") == "runninghub_speed_h3_v2"), None)
    truth("图执行使用云端视频工作流", bool(wf))
    if wf:
        def make_ctx():
            ctx = pipeline.new_context(port_id="8000", backend="cloud", workflow=wf)
            ctx["meta"]["output_policy"] = DEFAULTS
            ctx["request"]["body"] = {
                "content": [{"type": "text", "text": "图执行提示词"}],
                "ratio": "9:16", "duration": 6, "resolution": "720p",
            }
            ctx["prompt"]["seed"] = 4242
            return ctx

        ctx_linear = make_ctx()
        pipeline.run_pipeline(ctx_linear, pipeline.default_pipeline_v1())
        ctx_graph = make_ctx()
        pipeline_graph.run_graph(ctx_graph, graph)
        check("图执行云端产物一致", ctx_graph["backend_payload"],
              ctx_linear["backend_payload"])
        check("图执行请求一致", ctx_graph["request"], ctx_linear["request"])
        check("图执行 trace 状态一致",
              [(t.get("step"), t.get("ok"), t.get("skipped"))
               for t in ctx_graph["meta"]["trace"]],
              [(t.get("step"), t.get("ok"), t.get("skipped"))
               for t in ctx_linear["meta"]["trace"]])
        truth("图执行写入元数据", bool(ctx_graph["meta"].get("graph")))

    seen = {}

    def echo(ctx, params):
        seen.update(params.get("__inputs__") or {})
        ctx["routing"]["echo"] = True
        return ctx

    pipeline.register("test.echo", echo, kind="processor",
                      consumes=["routing.model"], produces=["routing.echo"],
                      network=False)
    small = pipeline_graph.graph_from_steps([
        {"id": "m", "type": "route.model"},
        {"id": "e", "type": "test.echo"},
    ], graph_id="qa_echo")
    ctx_small = pipeline.new_context(backend="cloud")
    pipeline_graph.run_graph(ctx_small, small)
    truth("节点能读取上游产物", "routing.model" in seen, seen)
    check("节点产物写入图输出", ctx_small["meta"]["graph"]["outputs"]["e"],
          [True])

    cyclic = json.loads(json.dumps(graph))
    cyclic["nodes"]["ingest"]["inputs"] = {"request.body": ["comfy", 0]}
    check("环路被识别", pipeline_graph.validate_graph(cyclic)["ok"], False)
    broken = json.loads(json.dumps(graph))
    broken["nodes"]["model"]["inputs"] = {"request.body": ["nope", 0]}
    check("缺失节点被识别", pipeline_graph.validate_graph(broken)["ok"], False)
    unknown = json.loads(json.dumps(graph))
    unknown["nodes"]["x"] = {"id": "x", "type": "nope", "inputs": {}}
    check("未知节点类型被识别", pipeline_graph.validate_graph(unknown)["ok"], False)


def main():
    case_ingest()
    case_model()
    case_cloud()
    case_comfy()
    case_media()
    case_prompt()
    case_executor()
    case_gray()
    case_active()
    case_runner()
    case_graph()

    registered = [item["type"] for item in pipeline.registered()
                  if not item["type"].startswith("test.")]
    print("[OK] 已注册步骤: %s" % ", ".join(registered))
    if fails:
        for name, expected, actual in fails:
            print("[FAIL] %s | 期望 %r | 实际 %r" % (name, expected, actual))
        print("-" * 56)
        print("等价性检查 %d 项，失败 %d 项 -> FAIL" % (checks, len(fails)))
        return 1
    print("-" * 56)
    print("等价性检查 %d 项，失败 0 项 -> PASS" % checks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
