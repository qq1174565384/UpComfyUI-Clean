# -*- coding: utf-8 -*-
"""RunningHub HTTP 客户端：提交、查询、上传、Magi-2 与 AI App 字段过滤。

只做网络与报文组装，不读取端口配置；配置由入口层解析后作为参数传入。
"""

import time
import uuid
from urllib.parse import urlencode

import httpx

from updream_proxy.logs import log_debug
from updream_proxy.media_math import RATIO_MAP


def _safe_json(resp):
    text = resp.text or ""
    if not text.strip():
        return None, "响应为空 (HTTP %s)" % resp.status_code
    try:
        return resp.json(), None
    except Exception as e:
        return None, "响应非 JSON (HTTP %s): %s | body: %s" % (resp.status_code, e, text[:300])


# ============================ RunningHub 后端 ============================

def _rh_headers(api_key):
    return {"Authorization": "Bearer " + (api_key or ""), "Content-Type": "application/json"}


def _download_media_bytes(media_url, max_retries=3):
    """流式下载媒体, 源服务器中途断开时自动重试 (部分图床/CDN 不稳定)"""
    import time as _time
    last_err = None
    for attempt in range(1, max_retries + 1):
        try:
            buf = bytearray()
            with httpx.stream("GET", media_url, timeout=120, follow_redirects=True) as dl:
                if dl.status_code >= 400:
                    return None, None, "下载媒体失败 HTTP %s" % dl.status_code
                ctype = dl.headers.get("content-type", "application/octet-stream")
                for chunk in dl.iter_bytes():
                    buf.extend(chunk)
            return bytes(buf), ctype, None
        except (httpx.HTTPError,) as e:
            last_err = str(e)[:200]
            if attempt < max_retries:
                _time.sleep(2 * attempt)
    return None, None, "下载媒体失败(已重试%d次): %s" % (max_retries, last_err)


def rh_upload_media(rh_base, api_key, media_url):
    upload_url = rh_base.rstrip("/") + "/openapi/v2/media/upload/binary"
    headers = {"Authorization": "Bearer " + (api_key or "")}
    raw, ctype, err = _download_media_bytes(media_url)
    if err:
        return None, err
    ext = (ctype or "").split("/")[-1].split(";")[0].strip() if "/" in (ctype or "") else "bin"
    if not ext or len(ext) > 10:
        ext = "bin"
    files = {"file": ("ref_%s.%s" % (uuid.uuid4().hex[:8], ext), raw)}
    resp = httpx.post(upload_url, headers=headers, files=files, timeout=180)
    if resp.status_code >= 400:
        return None, "上传媒体失败 HTTP %s: %s" % (resp.status_code, resp.text[:200])
    data, err = _safe_json(resp)
    if err:
        return None, "上传媒体 %s" % err
    if data.get("code") != 0:
        return None, "上传媒体失败: %s" % data.get("message", resp.text[:200])
    file_name = (data.get("data") or {}).get("fileName")
    if not file_name:
        return None, "上传媒体返回中缺少 fileName"
    return file_name, None


def url_to_base64_data_uri(url, timeout=60):
    """下载 URL 内容并转为 base64 data URI (标准模型API需要)"""
    import base64 as _b64
    if not url or url == "None":
        return None, "空 URL"
    # 已经是 data URI
    if url.startswith("data:"):
        return url, None
    try:
        r = httpx.get(url, timeout=timeout, follow_redirects=True)
        if r.status_code >= 400:
            return None, "下载媒体 HTTP %s" % r.status_code
        content_type = r.headers.get("content-type", "application/octet-stream").split(";")[0].strip()
        b64 = _b64.b64encode(r.content).decode("ascii")
        return "data:%s;base64,%s" % (content_type, b64), None
    except Exception as e:
        return None, "下载媒体失败: %s" % str(e)[:200]


def rh_upload_bytes(rh_base, api_key, raw_bytes, filename="image.png", mime="image/png"):
    """直接上传二进制图片到 RunningHub 存储, 返回 fileName"""
    upload_url = rh_base.rstrip("/") + "/openapi/v2/media/upload/binary"
    headers = {"Authorization": "Bearer " + (api_key or "")}
    files = {"file": (filename, raw_bytes, mime)}
    resp = httpx.post(upload_url, headers=headers, files=files, timeout=180)
    if resp.status_code >= 400:
        return None, "上传媒体失败 HTTP %s: %s" % (resp.status_code, resp.text[:200])
    data, err = _safe_json(resp)
    if err:
        return None, "上传媒体 %s" % err
    if data.get("code") != 0:
        return None, "上传媒体失败: %s" % data.get("message", resp.text[:200])
    file_name = (data.get("data") or {}).get("fileName")
    if not file_name:
        return None, "上传媒体返回中缺少 fileName"
    return file_name, None


def rh_submit_workflow(rh_base, api_key, workflow_id, node_info_list, instance_type="default", endpoint_type="workflow"):
    url = rh_base.rstrip("/") + "/openapi/v2/run/" + endpoint_type + "/" + workflow_id
    body = {"nodeInfoList": node_info_list, "instanceType": instance_type, "addMetadata": False}
    r = httpx.post(url, headers=_rh_headers(api_key), json=body, timeout=120)
    log_debug("submit response: %s" % r.text[:500])
    if r.status_code >= 400:
        return None, "提交 HTTP %s: %s" % (r.status_code, r.text[:300])
    data, err = _safe_json(r)
    if err:
        return None, "提交响应解析失败: %s" % err
    task_id = data.get("taskId")
    if not task_id and isinstance(data.get("data"), dict):
        task_id = data["data"].get("taskId")
    if not task_id:
        return None, "提交响应中未找到 taskId: %s" % r.text[:300]
    return task_id, None


def rh_submit_standard_api(rh_base, api_key, submit_path, node_info_list):
    """标准模型 API: 直接 POST 到模型 URL, 扁平 JSON 参数"""
    url = rh_base.rstrip("/") + submit_path
    # node_info_list -> 扁平 dict
    body = {}
    for n in node_info_list:
        body[n["nodeId"]] = n["fieldValue"]
    r = httpx.post(url, headers=_rh_headers(api_key), json=body, timeout=120)
    log_debug("standard submit response: %s" % r.text[:500])
    if r.status_code >= 400:
        return None, "提交 HTTP %s: %s" % (r.status_code, r.text[:300])
    data, err = _safe_json(r)
    if err:
        return None, "提交响应解析失败: %s" % err
    task_id = data.get("taskId")
    if not task_id and isinstance(data.get("data"), dict):
        task_id = data["data"].get("taskId")
    if not task_id:
        return None, "提交响应中未找到 taskId: %s" % r.text[:300]
    return task_id, None


MAGI2_SUBMIT_PATH = "/openapi/v2/sand-ai/magi-2/reference-to-video"
MAGI2_RATIOS = ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16")


def magi2_ratio(ratio):
    r = str(ratio or "").strip()
    if r in MAGI2_RATIOS:
        return r
    simple = str(RATIO_MAP.get(r, r) or "").split(" ")[0].strip()
    return simple if simple in MAGI2_RATIOS else "16:9"


def magi2_duration(duration):
    try:
        d = int(round(float(duration)))
    except (TypeError, ValueError):
        d = 5
    return max(4, min(30, d))


def magi2_payload(prompt, images, videos, audios, duration, ratio, seed=None):
    body = {
        "prompt": prompt,
        "imageUrls": list(images or [])[:10],
        "videoUrls": list(videos or [])[:5],
        "audioUrls": list(audios or [])[:5],
        "duration": magi2_duration(duration),
        "aspectRatio": magi2_ratio(ratio),
        "resolution": "1080p",
        "generateAudio": True,
    }
    if seed is not None:
        try:
            body["seed"] = int(seed) % 4294967295
        except (TypeError, ValueError):
            pass
    return body


def rh_submit_magi2(rh_base, api_key, prompt, images, videos, audios,
                    duration, ratio, seed=None):
    """RunningHub 标准模型 API：Magi-2 参考生视频，固定 1080p"""
    body = magi2_payload(prompt, images, videos, audios, duration, ratio, seed)
    url = rh_base.rstrip("/") + MAGI2_SUBMIT_PATH
    r = httpx.post(url, headers=_rh_headers(api_key), json=body, timeout=120)
    log_debug("magi2 submit response: %s" % r.text[:500])
    if r.status_code >= 400:
        return None, "提交 HTTP %s: %s" % (r.status_code, r.text[:300])
    data, err = _safe_json(r)
    if err:
        return None, "提交响应解析失败: %s" % err
    task_id = data.get("taskId")
    if not task_id and isinstance(data.get("data"), dict):
        task_id = data["data"].get("taskId")
    if not task_id:
        return None, "提交响应中未找到 taskId: %s" % r.text[:300]
    return task_id, None


def rh_query_task(rh_base, api_key, task_id):
    url = rh_base.rstrip("/") + "/openapi/v2/query"
    q = httpx.post(url, headers=_rh_headers(api_key), json={"taskId": task_id}, timeout=30)
    log_debug("query response: %s" % q.text[:500])
    if q.status_code >= 400:
        return None, None, "查询 HTTP %s: %s" % (q.status_code, q.text[:200])
    d, err = _safe_json(q)
    if err:
        return None, None, "查询响应解析失败: %s" % err
    # 兼容嵌套 data 结构
    if isinstance(d.get("data"), dict) and "status" in d["data"]:
        d = d["data"]
    # 兼容多种结果字段名
    results = d.get("results") or d.get("outputs") or d.get("files") or d.get("data") or []
    status = d.get("status")
    err_msg = d.get("errorMessage") or d.get("errorCode") or d.get("msg")
    if status not in ("SUCCESS", "FAILED", "RUNNING", "PENDING"):
        # 兼容小写状态
        status_map = {"success": "SUCCESS", "failed": "FAILED", "running": "RUNNING", "pending": "PENDING"}
        status = status_map.get(str(status).lower(), status)
    return status, results, err_msg


AUDIO_EXTS = (".wav", ".mp3", ".pcm", ".ogg", ".opus", ".m4a", ".aac", ".flac")

_RH_APP_FIELDS_CACHE = {}


def rh_app_fields(rh_base, api_key, app_id):
    """AI 应用暴露的 (nodeId, fieldName) 集合；查询失败返回 None（不做过滤）"""
    cache_key = (rh_base.rstrip("/"), str(app_id))
    cached = _RH_APP_FIELDS_CACHE.get(cache_key)
    if cached and time.time() - cached[0] < 600:
        return cached[1]
    try:
        url = (rh_base.rstrip("/") + "/api/webapp/apiCallDemo?"
               + urlencode({"apiKey": api_key, "webappId": app_id}))
        r = httpx.get(url, timeout=20)
        data, err = _safe_json(r)
        if err:
            return None
        nodes = (data.get("data") or {}).get("nodeInfoList") or []
        fields = {(str(n.get("nodeId")), str(n.get("fieldName")))
                  for n in nodes if n.get("nodeId")}
        if not fields:
            return None
        _RH_APP_FIELDS_CACHE[cache_key] = (time.time(), fields)
        return fields
    except Exception:
        return None


def rh_filter_node_info_for_app(rh_base, api_key, app_id, node_info_list):
    """AI 应用只接受已暴露的输入；其余字段（如 multiple/sel_mode）直接跳过"""
    fields = rh_app_fields(rh_base, api_key, app_id)
    if not fields:
        return node_info_list
    kept, dropped = [], []
    for n in node_info_list:
        if (str(n.get("nodeId")), str(n.get("fieldName"))) in fields:
            kept.append(n)
        else:
            dropped.append("%s.%s" % (n.get("nodeId"), n.get("fieldName")))
    if dropped:
        log_debug("AI App %s 未暴露字段已跳过: %s" % (app_id, ", ".join(dropped)))
    return kept


def _h3_inject_audio_note(prompt, def_line, sound_line=None):
    """把 <Audio 1> 的角色写进 H3 六段式；不是六段式时返回 None"""
    p = prompt or ""
    if not p.lstrip().startswith("subject_definitions:"):
        return None
    if "\nsummary:" not in p or "\nnon_diegetic_music:" not in p:
        return None
    if "<Audio 1>" in p:
        return p
    p = p.replace("\nsummary:", "\n" + def_line + "\n\nsummary:", 1)
    if sound_line and "\noverall_soundscape:" in p:
        p = p.replace("\nnon_diegetic_music:",
                      "\n" + sound_line + "\n\nnon_diegetic_music:", 1)
    return p


def annotate_video_prompt(prompt, lang="zh"):
    """在视频提示词末尾标注：以 <Audio 1> 为最终声音轨"""
    h3 = _h3_inject_audio_note(
        prompt,
        ("<Audio 1> is the complete final soundtrack of the target video, fully_copy; "
         "all visuals, lip movement and action timing must align to it."),
        ("The final soundtrack is <Audio 1>, copied in full: dialogue, ambience and "
         "sound effects are heard from it."))
    if h3 is not None:
        return h3
    if lang == "en":
        note = ("[SOUNDTRACK] <Audio 1> is the final soundtrack of this video. Visuals, character "
                "lip movements and action timing must align strictly with <Audio 1>; keep its dialogue, "
                "ambience and sound effects, and do not regenerate or replace the audio.")
    else:
        note = ("[声音轨] <Audio 1> 是本次视频的最终声音轨：画面、人物口型与动作节奏必须与该音频严格对齐，"
                "对白、环境音和音效沿用该音频，不要重新生成或替换声音。")
    p = (prompt or "").rstrip()
    return (p + "\n\n" + note) if p else note
