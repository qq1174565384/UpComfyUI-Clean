# -*- coding: utf-8 -*-
"""阶段 1 / 2 的流水线步骤实现。

全部是对 proxy_runninghub 现有纯函数的薄包装，不联网、不读端口、不写配置；
处理器步骤（媒体入站 / 提示词优化）的外部依赖一律可注入，便于等价性校验。
"""

import random
import uuid

from .pipeline import field, prompt_text, register

# 参数处理面板可编排的标准槽位 -> 上下文路径
PARAM_SLOT_PATHS = {
    "prompt": ("prompt", "final"),
    "ratio": ("request", "ratio"),
    "duration": ("request", "duration"),
    "resolution": ("request", "resolution"),
    "megapixels": ("request", "megapixels"),
    "seed": ("prompt", "seed"),
    "reference_images": ("media", "images"),
    "reference_videos": ("media", "videos"),
    "reference_audios": ("media", "audios"),
}

# 转换类动作只登记换算方式，由 emit 步骤合并进 mapping.transforms，
# 仍交给后端构建器换算一次，避免提前改值导致二次换算。
TRANSFORM_OPS = {"ratio_comfy", "sec_frames", "res_mp", "size_mp"}


def _proxy():
    """延迟导入入口模块，避免 core 包反向依赖启动副作用。"""
    import proxy_runninghub
    return proxy_runninghub


def ingest_request(ctx, params):
    """入参解析：body.content -> prompt / 参考素材 / ratio / duration / 画质。"""
    proxy = _proxy()
    body = ctx["request"].get("body") or {}
    policy = (params.get("output_policy") or ctx["meta"].get("output_policy")
              or proxy.get_output_policy())
    prompt, images, videos, audios = proxy.parse_seedance_content(
        body.get("content") or [])
    ctx["request"]["ratio"] = (body.get("ratio") or body.get("aspect_ratio")
                               or policy.get("default_ratio") or "")
    ctx["request"]["duration"] = body.get("duration", policy.get("default_duration"))
    ctx["request"]["resolution"] = (body.get("resolution") or body.get("quality") or "")
    ctx["request"]["megapixels"] = body.get("megapixels")
    ctx["input"]["prompt_raw"] = prompt
    ctx["input"]["images"] = list(images)
    ctx["input"]["videos"] = list(videos)
    ctx["input"]["audios"] = list(audios)
    ctx["input"]["media"] = (
        [{"kind": "image", "ref": u} for u in images]
        + [{"kind": "video", "ref": u} for u in videos]
        + [{"kind": "audio", "ref": u} for u in audios]
    )
    ctx["media"] = {"images": list(images), "videos": list(videos),
                    "audios": list(audios)}
    return ctx


def route_model(ctx, params):
    """左中间件：端口绑定 > 媒体级选择 > 首个同类型模型。"""
    from . import adapters
    req = ctx["request"]
    port = params.get("port") or req.get("port_config") or {}
    models = params.get("models") or req.get("models") or {}
    selected = params.get("selected") or req.get("selected_models") or {}
    picked = adapters.select_updream_model(port, models, selected)
    ctx["routing"]["model"] = picked.get("model") or {}
    ctx["routing"]["model_key"] = picked.get("key") or ""
    ctx["routing"]["model_source"] = picked.get("source") or "none"
    return ctx


def emit_cloud_nodes(ctx, params):
    """右中间件（云端）：构建 RunningHub nodeInfoList。"""
    proxy = _proxy()
    wf = params.get("wf") or ctx["request"].get("workflow") or {}
    mapping = params.get("mapping") or wf.get("mapping") or {}
    req = ctx["request"]
    transforms = req.get("transforms") or {}
    if transforms:
        mapping = dict(mapping or {})
        mapping["transforms"] = {**(mapping.get("transforms") or {}), **transforms}
    policy = params.get("policy")
    if policy is None:
        policy = ctx["meta"].get("output_policy") or None
    ctx["backend_payload"]["node_info_list"] = proxy.rh_build_node_info_list(
        mapping, prompt_text(ctx),
        ctx["media"]["images"], ctx["media"]["videos"], ctx["media"]["audios"],
        req.get("ratio") or "", req.get("duration"),
        req.get("megapixels"), req.get("resolution") or "",
        wf=wf, seed=ctx["prompt"].get("seed"), policy=policy)
    return ctx


def emit_comfy_workflow(ctx, params):
    """右中间件（本地）：构建 ComfyUI 工作流。

    注意：images/audios 优先取 media.ingest 产出的上传文件名；
    模板由调用方注入（步骤内不读盘）。
    """
    proxy = _proxy()
    wf = params.get("wf") or ctx["request"].get("workflow") or {}
    template = params.get("template")
    if template is None:
        raise ValueError("emit.comfy_workflow 需要注入 workflow 模板")
    req = ctx["request"]
    media = ctx["media"]
    ingested = bool(media.get("ingested"))
    images = media.get("image_names") if ingested else media.get("images")
    audios = media.get("audio_names") if ingested else media.get("audios")
    transforms = req.get("transforms") or {}
    if transforms:
        wf = dict(wf)
        wf_mapping = dict(wf.get("mapping") or {})
        wf_mapping["transforms"] = {**(wf_mapping.get("transforms") or {}), **transforms}
        wf["mapping"] = wf_mapping
    ctx["backend_payload"]["workflow"] = proxy.comfy_build_workflow(
        template, wf, prompt_text(ctx),
        images or [], audios or [],
        req.get("ratio") or "", req.get("duration"),
        req.get("megapixels"), req.get("resolution") or "",
        seed=ctx["prompt"].get("seed"))
    return ctx


def media_ingest(ctx, params):
    """参考素材入站：缓存优先，其次下载；本地后端再上传 ComfyUI 取名。

    二进制不写进上下文（保证上下文可序列化）：bytes 只存在调用方传入的
    params["cache"] 字典里，供后续上传或优化步骤复用。
    """
    proxy = _proxy()
    backend = params.get("backend") or ctx["request"].get("backend") or ""
    if backend != "local":
        ctx["media"]["image_names"] = []
        ctx["media"]["audio_names"] = []
        ctx["media"]["ingested"] = False
        return ctx

    images = params.get("images")
    if images is None:
        images = ctx["media"]["images"]
    audios = params.get("audios")
    if audios is None:
        audios = ctx["media"]["audios"]
    cache = params.setdefault("cache", {})
    download = params.get("download") or proxy._download_media_bytes
    upload = params.get("upload") or proxy.comfy_upload_bytes
    ext_of = params.get("ext_of") or proxy._guess_ext
    factory = params.get("name_factory") or (
        lambda prefix, ext: "%s_%s.%s" % (prefix, uuid.uuid4().hex[:8], ext))
    image_prefix = params.get("image_prefix") or "updream_img_%d"
    audio_prefix = params.get("audio_prefix") or "updream_aud_%d"
    image_ext = params.get("image_ext") or "png"
    audio_ext = params.get("audio_ext") or "wav"

    def ingest_one(url, prefix, default_ext):
        cached = cache.get(url)
        if cached:
            raw, mime = cached[0], cached[1]
        else:
            raw, mime, dl_err = download(url)
            if dl_err:
                return None, dl_err
            cache[url] = (raw, mime)
        fname = factory(prefix, ext_of(mime, default_ext))
        return upload(raw, fname)

    image_names, audio_names = [], []
    for index, url in enumerate(images or []):
        name, err = ingest_one(url, image_prefix % index, image_ext)
        if err:
            raise RuntimeError("参考图上传失败: %s" % err)
        image_names.append(name)
    for index, url in enumerate(audios or []):
        name, err = ingest_one(url, audio_prefix % index, audio_ext)
        if err:
            raise RuntimeError("参考音频上传失败: %s" % err)
        audio_names.append(name)
    ctx["media"]["image_names"] = image_names
    ctx["media"]["audio_names"] = audio_names
    ctx["media"]["ingested"] = True
    return ctx


def _enhancer_scope(ctx):
    media = (ctx.get("request") or {}).get("media") or "video"
    if media == "image":
        return "image"
    backend = (ctx.get("request") or {}).get("backend") or "cloud"
    return "local" if backend == "local" else "cloud"


def _clean_prompt(proxy, text, scope):
    if scope == "image":
        return proxy._clean_image_prompt(text)
    return proxy._clean_video_prompt(text)


def process_prompt_enhance(ctx, params):
    """提示词优化：缓存命中优先，其次调用 LLM，最后按作用域清洗并回写上下文。

    失败一律抛错，由流水线的 on_error 决定中止还是回退原文
    （对应现有云端严格、本地宽松的差异）。
    """
    proxy = _proxy()
    scope = params.get("scope") or _enhancer_scope(ctx)
    cfg = params.get("cfg") or proxy._port_enhancer_cfg(scope)
    if not cfg.get("enabled"):
        return ctx
    prompt = prompt_text(ctx)
    if not (prompt or "").strip():
        return ctx

    req = ctx["request"]
    media = ctx["media"]
    images, videos, audios = media.get("images") or [], media.get("videos") or [], \
        media.get("audios") or []
    key = params.get("cache_key") or proxy._prompt_cache_key(
        scope, prompt, req.get("duration"), req.get("ratio"), cfg,
        len(images), len(videos), len(audios))
    lookup = params.get("cache_lookup") or proxy.prompt_cache_lookup
    store = params.get("cache_store") or proxy.prompt_cache_store

    cached = lookup(key)
    if cached and cached.get("prompt"):
        final = _clean_prompt(proxy, cached["prompt"], scope)
        ctx["prompt"]["final"] = final
        ctx["prompt"]["enhanced"] = True
        seed = cached.get("seed")
        if not seed:
            seed = random.randint(1, 2 ** 50)
            store(key, cached.get("raw") or prompt, final, seed)
        ctx["prompt"]["seed"] = seed
        ctx["meta"]["cache_key"] = key
        ctx["meta"]["cache_hit"] = True
        return ctx

    enhancer = params.get("enhancer") or proxy._enhance_prompt_guarded
    downloader = params.get("downloader") or proxy._download_media_bytes
    new_prompt, media_cache, err = enhancer(
        prompt, images, videos, audios, cfg,
        params.get("api_key") or "", downloader,
        logger=params.get("logger") or proxy.log_info,
        duration=req.get("duration"), ratio=req.get("ratio"),
        logger_detail=params.get("logger_detail") or proxy.log_debug,
        extra_instruction=params.get("extra_instruction"))
    media_store = params.get("media_store")
    if isinstance(media_store, dict) and isinstance(media_cache, dict):
        media_store.update(media_cache)
    if err:
        raise RuntimeError(err)

    final = _clean_prompt(proxy, new_prompt, scope) if new_prompt else ""
    ctx["meta"]["cache_key"] = key
    if final and final != prompt:
        seed = params.get("seed") or random.randint(1, 2 ** 50)
        ctx["prompt"]["final"] = final
        ctx["prompt"]["enhanced"] = True
        ctx["prompt"]["seed"] = seed
        store(key, prompt, final, seed)
        return ctx
    if "seed" in params:
        ctx["prompt"]["seed"] = params.get("seed")
    return ctx


def _param_value(ctx, slot):
    if slot == "prompt":
        return prompt_text(ctx)
    section, key = PARAM_SLOT_PATHS[slot]
    return (ctx.get(section) or {}).get(key)


def _param_update(ctx, slot, value):
    section, key = PARAM_SLOT_PATHS[slot]
    ctx.setdefault(section, {})[key] = value


def process_param_rules(ctx, params):
    """按槽位执行参数处理链：值处理直接回写标准层，转换类只登记换算方式。

    转换类动作写入 ctx.request.transforms，由 emit 步骤合并进 mapping.transforms，
    后端构建器仍按原有逻辑换算一次（不提前改值，避免双重换算）。
    """
    rules = params.get("rules")
    if not isinstance(rules, list):
        return ctx
    request = ctx.setdefault("request", {})
    transforms = dict(request.get("transforms") or {})
    for rule in rules[:50]:
        if not isinstance(rule, dict) or rule.get("enabled") is False:
            continue
        slot = str(rule.get("slot") or "").strip()
        if slot not in PARAM_SLOT_PATHS:
            continue
        for op in (rule.get("ops") or [])[:20]:
            if not isinstance(op, dict) or op.get("enabled") is False:
                continue
            name = str(op.get("op") or "").strip()
            data = op.get("params") if isinstance(op.get("params"), dict) else {}
            if name in TRANSFORM_OPS:
                transforms[slot] = name
                continue
            value = _param_value(ctx, slot)
            if name == "default":
                if value in (None, ""):
                    _param_update(ctx, slot, data.get("value"))
            elif name == "clamp":
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                low, high = data.get("min"), data.get("max")
                if low not in (None, ""):
                    number = max(float(low), number)
                if high not in (None, ""):
                    number = min(float(high), number)
                if slot in ("duration", "seed") and float(number).is_integer():
                    number = int(number)
                _param_update(ctx, slot, number)
            elif name == "trim" and slot == "prompt":
                _param_update(ctx, slot, str(value or "").strip())
            elif name in ("prefix", "suffix") and slot == "prompt":
                affix = str(data.get("text") or "")
                text = str(value or "")
                if not affix:
                    continue
                if name == "prefix" and not text.startswith(affix):
                    _param_update(ctx, slot, affix + text)
                elif name == "suffix" and not text.endswith(affix):
                    _param_update(ctx, slot, text + affix)
            elif name == "limit" and isinstance(value, list):
                try:
                    cap = max(1, int(data.get("max") or 1))
                except (TypeError, ValueError):
                    cap = 1
                _param_update(ctx, slot, value[:cap])
            elif name == "dedupe" and isinstance(value, list):
                seen, unique = set(), []
                for item in value:
                    marker = str(item)
                    if marker in seen:
                        continue
                    seen.add(marker)
                    unique.append(item)
                _param_update(ctx, slot, unique)
    if transforms:
        request["transforms"] = transforms
    return ctx


register("ingest.request", ingest_request, kind="adapter",
         summary="解析请求体为统一入参（prompt/素材/画幅/时长）",
         label="入参解析",
         consumes=["request.body"],
         produces=["input.prompt_raw", "input.images", "input.videos", "input.audios",
                   "media.images", "media.videos", "media.audios",
                   "request.ratio", "request.duration", "request.resolution",
                   "request.megapixels"],
         network=False)
register("route.model", route_model, kind="adapter",
         summary="按端口绑定与媒体类型选择 UPdream 模型",
         label="选择模型",
         consumes=["request.port_config", "request.models",
                   "input.images", "input.videos", "input.audios"],
         produces=["routing.model"],
         network=False)
register("emit.cloud_nodes", emit_cloud_nodes, kind="adapter",
         summary="翻译为 RunningHub nodeInfoList",
         label="云端参数构建",
         consumes=["prompt.final", "prompt.seed", "media.images", "media.videos",
                   "media.audios", "request.ratio", "request.duration",
                   "request.resolution", "request.megapixels"],
         produces=["backend_payload.node_info_list"],
         network=False)
register("emit.comfy_workflow", emit_comfy_workflow, kind="adapter",
         summary="翻译为 ComfyUI 工作流 JSON",
         label="本地工作流构建",
         consumes=["prompt.final", "prompt.seed", "media.image_names",
                   "media.audio_names", "request.ratio", "request.duration",
                   "request.resolution", "request.megapixels"],
         produces=["backend_payload.workflow"],
         network=False)
register("media.ingest", media_ingest, kind="processor",
         summary="参考素材下载/缓存/上传 ComfyUI",
         label="素材入站",
         consumes=["media.images", "media.audios"],
         produces=["media.image_names", "media.audio_names"],
         fields=[
             field("backend", "执行位置", "enum", default="local",
                   options=[{"value": "local", "label": "本地 ComfyUI"},
                            {"value": "cloud", "label": "云端（只用 URL）"}],
                   help_="本地才会下载并上传取名"),
             field("image_ext", "图片扩展名", "text", default="png"),
             field("audio_ext", "音频扩展名", "text", default="wav"),
         ])
register("process.prompt_enhance", process_prompt_enhance, kind="processor",
         summary="提示词优化（缓存 + LLM + 清洗）",
         label="提示词优化",
         consumes=["input.prompt_raw", "media.images", "media.videos", "media.audios"],
         produces=["prompt.final", "prompt.seed"],
         fields=[
             field("scope", "优化作用域", "enum", default="",
                   options=[{"value": "", "label": "自动（按端口类型）"},
                            {"value": "cloud", "label": "云端"},
                            {"value": "local", "label": "本地"},
                            {"value": "image", "label": "图片"}],
                   help_="决定使用哪套规则与引擎配置"),
             field("seed", "固定 seed", "number",
                   help_="留空则命中率优先，自动生成"),
             field("extra_instruction", "追加要求", "text",
                   help_="额外拼接到优化提示里，可留空"),
         ])
register("process.param_rules", process_param_rules, kind="processor",
         summary="标准参数处理链（默认值/钳制/文本/媒体/转换方式）",
         label="参数处理",
         consumes=["input.prompt_raw", "request.ratio", "request.duration",
                   "request.resolution", "request.megapixels", "media.images",
                   "media.videos", "media.audios"],
         produces=["prompt.final", "request.ratio", "request.duration",
                   "request.resolution", "request.megapixels", "prompt.seed",
                   "media.images", "media.videos", "media.audios",
                   "request.transforms"],
         fields=[field("rules", "处理规则", "json", default=[])],
         network=False)
