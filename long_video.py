# -*- coding: utf-8 -*-
"""长视频模式

UPdream 传来的提示词以「长视频：」开头（或在 WebUI 勾选「所有任务强制」）时：
  1. 忽略 UPdream 传入的时长；
  2. 用云端 LLM 把剧本拆成固定格式的分段（SEGMENT/DURATION/PROMPT/END，格式写死）；
  3. 每段复用现有云端提示词优化 + RunningHub 工作流生成 + 云端超分；
  4. ffmpeg 同规格时原始画面直拼；规格不一致时自动缩放补边后拼接，不裁时长。

只服务 8000 云端视频链路；现有单段视频逻辑不受影响。
"""

import glob
import json
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

_HERE = os.path.dirname(os.path.abspath(__file__))

LONG_VIDEO_RULES_FILE = "prompt_rules_longvideo.md"

# 默认配置；WebUI 只暴露 enabled / force_all，其余固定值只写在 workflows.json
LONG_VIDEO_DEFAULTS = {
    "enabled": False,
    "force_all": False,
    "max_total_seconds": 90,
    "max_segments": 50,
    "concurrency": 10,
    "upscale_timing": "per_segment",   # per_segment / after_concat / off
    "segment_min": 4,
    "segment_max": 8,
    "segment_default": 5,
    "retries": 2,
    "keep_hours": 24,
    "rules_file": LONG_VIDEO_RULES_FILE,
}

DEFAULT_RULES_TEXT = """# 长视频拆段规则

你负责把一部长视频剧本切分成多个可独立生成的短视频分段。分段不是平均切片，
而是按“连贯镜头组”切，并按内容密度给每段定时长。

## 一、拆段单位

1. 一个分段 = 一个连贯镜头组：同一场景、同一主体，可包含 2~3 个紧密衔接的镜头/节拍。
2. 只有场景切换、主体切换、时间跳变或情绪明显转折时才新开一段；
   同一场内连续的小动作、对话和反应不要拆碎。
3. 单段最短 4 秒，不要把 1~2 秒的动作或表情单独成段。
4. 对白和动作可以放在同一段里，但一段最多两句台词。

## 二、时长阶梯（按内容算，禁止平均分配）

- 定场 / 全景：4~5 秒
- 单句对白：max(4, 台词字数 ÷ 4.5 向上取整 + 1) 秒；两句对白 5~7 秒
- 关键动作：4~6 秒，可包含起手、发力、收势
- 情绪特写 / 停顿：4~5 秒
- 连续运镜 / 环绕 / 长调度：5~8 秒
- 任何分段不得短于 4 秒，也不得超过 8 秒

硬约束：
1. 禁止全片使用同一个时长，禁止连续三个分段出现相同 DURATION；
2. 不得为了凑满总时长上限而拉长镜头、加空镜或放慢动作；
3. 总时长由内容需要决定；90 秒只是硬顶，不是目标；
4. 台词必须按字数给足时间，宁可把台词拆到相邻两段，也不要压语速。

## 三、镜头调度

1. 每段写清镜头组内 2~3 个连续镜头：景别、机位、运镜方式、起幅与落幅。
2. 下一段的起幅必须承接上一段的落幅：站位、手位、视线、重心都要接上。
3. 对话段优先中景/中近景过肩；单人情绪优先近景/特写；定场优先全景/大全景。
4. 动作段优先固定机位或单一跟随；不要每段都推拉摇移。
5. 镜头组内每个镜头只允许一个运镜；没有动机就固定机位。

## 四、资产绑定（必须）

1. 原文里的 `[参考图N]` 标记必须原样保留在对应人物/道具名字后面，
   例如 `林小凡[参考图3]`、`玄铁大印[参考图2]`。
2. 禁止改写编号、删除标记、把两个角色合并到同一个编号；每段只保留本段出现的标记。
3. 人物/道具的外形（脸、发型、服装、体型、配饰）一律以参考图为准，
   不要在分段描述里另写外形细节，避免和参考图冲突。
4. 人物称呼必须与原文一致，不得改成“青年”“男子”“女子”等泛称。
5. 输出前先写一行 ASSETS 资产对照，只列出原文出现过的资产。

## 五、连贯性

1. 同一场景、同一光源方向、同一套服装贯穿全片，不得每段换环境。
2. 每段只描述本段发生的事，不重复上一段的动作，不预告下一段的动作。
3. 不要写“接着上一段”“继续”等依赖上下文的表述，每段必须能独立生成。
"""

# 固定输出格式（写死，不允许通过规则文件修改）
_SEGMENT_FORMAT = """
## 输出格式（必须严格遵守，不得输出任何额外内容）

在第一个 SEGMENT 之前，先输出一行资产对照（原文没有 [参考图N] 标记时省略此行）：
ASSETS: 参考图1=名称；参考图2=名称；参考图3=名称

SEGMENT 1
DURATION: 5
PROMPT: 第一段的完整视频生成提示词（可以多行，直到单独一行的 END 为止）
END

SEGMENT 2
DURATION: 4
PROMPT: 第二段的完整视频生成提示词
END

格式要求：
1. SEGMENT 后的编号从 1 开始严格递增，不能跳号、不能重复；
2. DURATION 必须是 {seg_min} 到 {seg_max} 之间的整数（秒），必须按内容密度逐段计算：
   单句对白按字数÷4.5 再加 1 秒收尾；单动作 4~6 秒；定场 4~5 秒；情绪特写 4~5 秒；
   连续运镜 5~8 秒；任何分段不得短于 {seg_min} 秒；禁止平均分配，禁止连续三段使用同一时长；
3. 每个分段是一个连贯镜头组，可包含 2~3 个紧密衔接的镜头/节拍；
   只有场景、主体或时间跳变时才新开一段；
4. 每个分段必须以单独一行的 END 结束；
5. 所有 DURATION 之和不得超过 {max_total} 秒，也不要求凑满；
6. 分段数量不得超过 {max_segments} 段；
7. PROMPT 必须原样保留原文的 [参考图N] 标记，并与名字绑定（如 林小凡[参考图3]）；
   不得改写编号、删除标记、或把不同角色合并到同一编号；
8. PROMPT 内容里不得出现单独一行的 END；
9. 除了 ASSETS 行和上述分段块，不要输出任何解释、前言、结语或 Markdown 代码围栏。
"""


# ============================ 配置 ============================

def _as_int(value, default, lo, hi):
    try:
        v = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def long_video_config(settings):
    """合并默认值并做范围校验；未写入的键用默认值"""
    raw = (settings or {}).get("long_video")
    cfg = dict(LONG_VIDEO_DEFAULTS)
    if isinstance(raw, dict):
        if "enabled" in raw:
            cfg["enabled"] = bool(raw.get("enabled"))
        if "force_all" in raw:
            cfg["force_all"] = bool(raw.get("force_all"))
        if "rules_file" in raw and str(raw.get("rules_file") or "").strip():
            cfg["rules_file"] = str(raw.get("rules_file")).strip()
        timing = str(raw.get("upscale_timing") or cfg["upscale_timing"]).strip().lower()
        if timing in ("per_segment", "after_concat", "off"):
            cfg["upscale_timing"] = timing
        cfg["max_total_seconds"] = _as_int(raw.get("max_total_seconds"),
                                           cfg["max_total_seconds"], 10, 600)
        cfg["max_segments"] = _as_int(raw.get("max_segments"),
                                      cfg["max_segments"], 1, 200)
        cfg["concurrency"] = _as_int(raw.get("concurrency"),
                                     cfg["concurrency"], 1, 20)
        cfg["segment_min"] = _as_int(raw.get("segment_min"),
                                     cfg["segment_min"], 4, 10)
        cfg["segment_max"] = _as_int(raw.get("segment_max"),
                                     cfg["segment_max"], cfg["segment_min"], 20)
        cfg["segment_default"] = _as_int(raw.get("segment_default"),
                                         cfg["segment_default"],
                                         cfg["segment_min"], cfg["segment_max"])
        cfg["retries"] = _as_int(raw.get("retries"), cfg["retries"], 1, 4)
        cfg["keep_hours"] = _as_int(raw.get("keep_hours"), cfg["keep_hours"], 1, 720)
    if cfg["segment_max"] < cfg["segment_min"]:
        cfg["segment_max"] = cfg["segment_min"]
    return cfg


def trigger_re(cfg=None):
    """触发前缀：端口可自定义关键词，默认「长视频：」。"""
    keyword = str((cfg or {}).get("keyword") or "长视频").strip()
    keyword = keyword.rstrip(":：").strip() or "长视频"
    return re.compile(r"^\s*%s\s*[:：]\s*" % re.escape(keyword))


def is_long_video_prompt(prompt, cfg):
    """命中长视频模式：开关打开，并且（强制所有任务 或 提示词带前缀）"""
    if not (cfg or {}).get("enabled"):
        return False
    if (cfg or {}).get("force_all"):
        return True
    return bool(trigger_re(cfg).match(prompt or ""))


def strip_trigger(prompt, cfg=None):
    """去掉开头的触发词（默认「长视频：」），保留正文"""
    return trigger_re(cfg).sub("", prompt or "", count=1).strip()


def rules_path(cfg):
    name = (cfg or {}).get("rules_file") or LONG_VIDEO_RULES_FILE
    return name if os.path.isabs(name) else os.path.join(_HERE, name)


def ensure_rules_file(cfg=None):
    """拆段规则文件不存在时写入默认内容，返回文件路径"""
    path = rules_path(cfg)
    if not os.path.exists(path):
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(DEFAULT_RULES_TEXT)
        except OSError:
            pass
    return path


def read_rules(cfg=None):
    path = ensure_rules_file(cfg)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read(), None
    except OSError as e:
        return "", "读取拆段规则失败: %s" % e


def write_rules(content, cfg=None):
    path = rules_path(cfg)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content or "")
    except OSError as e:
        return "写入拆段规则失败: %s" % e
    return None


# ============================ LLM 拆段 ============================

def _clean_text(text):
    text = (text or "").strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    return text


def _call_llm(cfg, system_prompt, user_text, api_key, logger=None):
    """调用云端 RunningHub LLM（OpenAI 兼容），返回 (文本, 错误)"""
    from prompt_enhancer import _resolve_llm_key

    llm_key, key_src = _resolve_llm_key(cfg, fallback=api_key)
    if not llm_key:
        return None, ("未配置 LLM 专用 Key：请在 settings.prompt_enhancer_cloud 填 api_key，"
                      "或设置环境变量 RUNNINGHUB_ENTERPRISE_KEY，"
                      "或在 ~/.runninghub/keys.json 写入 enterprise")
    base_url = (cfg.get("base_url") or "https://llm.runninghub.cn/v1").rstrip("/")
    model = str(cfg.get("model") or "").strip()
    if not model and "llm.runninghub.cn" not in base_url:
        from prompt_enhancer import _lmstudio_first_model
        model = _lmstudio_first_model(base_url, api_key=llm_key)
    if not model:
        model = "deepseek/deepseek-v4.1-flash"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
        "temperature": float(cfg.get("temperature", 0.7)),
        "max_tokens": int(cfg.get("max_tokens", 16000)),
        "stream": False,
    }
    headers = {"Authorization": "Bearer " + llm_key, "Content-Type": "application/json"}
    timeout = float(cfg.get("timeout", 180))
    try:
        resp = httpx.post(base_url + "/chat/completions", headers=headers,
                          json=payload, timeout=timeout)
    except Exception as e:
        return None, "拆段 LLM 请求失败: %s: %s" % (type(e).__name__, str(e)[:200])
    if resp.status_code >= 400:
        return None, "拆段 LLM 返回 HTTP %s: %s" % (resp.status_code, resp.text[:300])
    try:
        data = resp.json()
    except Exception:
        return None, "拆段 LLM 返回非 JSON: %s" % resp.text[:300]
    choices = data.get("choices") or []
    msg = (choices[0].get("message") or {}) if choices else {}
    text = _clean_text(msg.get("content"))
    if not text:
        return None, "拆段 LLM 返回空内容"
    if logger:
        logger("[LongVideo] 拆段 LLM Key 来源: %s (%s)"
               % (key_src, (llm_key[:4] + "****" + llm_key[-4:]) if len(llm_key) > 8 else "****"))
    return text, None


def _parse_assets(text):
    """解析 ASSETS: 参考图1=名称；参考图2=名称 资产对照行"""
    assets = {}
    m = re.search(r"(?im)^\s*ASSETS\s*[:：]\s*(.+)$", text or "")
    if not m:
        return assets
    for item in re.split(r"[；;\n]", m.group(1)):
        im = re.search(r"参考图\s*(\d+)\s*[=＝]\s*(.+)$", item.strip())
        if not im:
            continue
        idx = int(im.group(1))
        name = im.group(2).strip().strip("[]【】（）() ")
        if 1 <= idx <= 9 and 1 <= len(name) <= 24:
            assets[idx] = name
    return assets


def _parse_segments(text, cfg):
    """解析固定格式，返回 (segments, assets, warnings, 错误)"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    assets = _parse_assets(text)
    block_re = re.compile(
        r"^[ \t]*SEGMENT[ \t]*(\d+)[ \t]*[:：]?[ \t]*\n(.*?)^[ \t]*END[ \t]*$",
        re.M | re.S | re.I)
    segs = []
    for m in block_re.finditer(text):
        idx = int(m.group(1))
        block = m.group(2)
        dm = re.search(r"^[ \t]*DURATION[ \t]*[:：][ \t]*(\d+(?:\.\d+)?)",
                       block, re.M | re.I)
        pm = re.search(r"^[ \t]*PROMPT[ \t]*[:：][ \t]*(.*)$", block, re.M | re.S | re.I)
        prompt = (pm.group(1) if pm else "").strip()
        if not prompt:
            continue
        try:
            duration = int(round(float(dm.group(1)))) if dm else cfg["segment_default"]
        except (TypeError, ValueError):
            duration = cfg["segment_default"]
        duration = max(cfg["segment_min"], min(cfg["segment_max"], duration))
        segs.append({"index": idx, "duration": duration, "prompt": prompt})
    if not segs:
        return [], assets, [], "未能解析出任何 SEGMENT 分段"
    # 按编号排序并重新编号，防止模型跳号
    segs.sort(key=lambda s: s["index"])
    warnings = []
    if len(segs) > cfg["max_segments"]:
        warnings.append("分段数量 %d 超过上限，已截断为 %d 段"
                        % (len(segs), cfg["max_segments"]))
        segs = segs[:cfg["max_segments"]]
    total = sum(s["duration"] for s in segs)
    if total > cfg["max_total_seconds"]:
        return [], assets, warnings, ("拆段总时长 %d 秒超过上限 %d 秒"
                                      % (total, cfg["max_total_seconds"]))
    for i, s in enumerate(segs, 1):
        s["index"] = i
    return segs, assets, warnings, None


def split_prompt(prompt, cfg, llm_cfg, api_key, logger=None, logger_detail=None):
    """LLM 拆段：返回 (segments, assets, warnings, 错误)

    失败处理：解析失败带错误提示重试一次；仍失败则降级为单段。
    """
    rules, rerr = read_rules(cfg)
    if rerr:
        rules = DEFAULT_RULES_TEXT
    format_text = _SEGMENT_FORMAT.format(
        seg_min=cfg["segment_min"], seg_max=cfg["segment_max"],
        max_total=cfg["max_total_seconds"], max_segments=cfg["max_segments"])
    system_prompt = (rules or "").strip() + "\n" + format_text
    user_text = ("请把下面的长视频剧本拆成分段，严格按系统消息里的固定格式输出。\n"
                 "按内容密度给每段定时长，不要平均分配，也不要凑满上限。\n"
                 "原文里的 [参考图N] 标记必须原样保留，并先输出 ASSETS 资产对照行。\n"
                 "总时长上限 %d 秒。\n\n【剧本】\n%s"
                 % (cfg["max_total_seconds"], prompt))

    last_err = ""
    last_text = ""
    for attempt in range(1, 3):
        text, err = _call_llm(llm_cfg, system_prompt, user_text, api_key, logger=logger)
        if err:
            last_err = err
            if logger:
                logger("[LongVideo] 拆段第 %d 次失败: %s" % (attempt, err))
            continue
        last_text = text
        segs, assets, warnings, perr = _parse_segments(text, cfg)
        if perr:
            last_err = perr
            if logger:
                logger("[LongVideo] 拆段第 %d 次解析失败: %s" % (attempt, perr))
            # 带错误提示重试一次（附上模型上次输出的前 1500 字，便于纠正格式）
            user_text = ("请把下面的长视频剧本拆成分段，严格按系统消息里的固定格式输出。\n"
                         "按内容密度给每段定时长；原文 [参考图N] 标记必须保留，并先输出 ASSETS 行。\n"
                         "总时长上限 %d 秒。\n\n"
                         "【上一次输出不合格】%s。请严格使用 ASSETS 行 + "
                         "SEGMENT n / DURATION / PROMPT / END 格式，不要输出任何解释。"
                         "上一次输出开头：\n%s\n\n【剧本】\n%s"
                         % (cfg["max_total_seconds"], perr, (last_text or "")[:1500], prompt))
            continue
        return segs, assets, warnings, None

    if logger:
        logger("[LongVideo] 拆段失败，降级为单段：%s" % last_err)
    fallback_duration = max(cfg["segment_min"], min(cfg["segment_max"],
                                                   cfg["segment_default"]))
    return ([{"index": 1, "duration": fallback_duration, "prompt": prompt}],
            {}, ["拆段失败，已降级为单段生成：%s" % last_err], None)


# ============================ 资产绑定 ============================

LONG_VIDEO_ASSET_INSTRUCTION = """【长视频资产约束（最高优先级，覆盖系统规则中“素材职责不写进正文”的条款）】
1. 原文中的 [参考图N] 标记必须保留，并在每个镜头第一次出现该人物/道具时写成“名称[参考图N]”。
2. 有参考图的人物/道具，只写名称与标记，不要另写脸型、发型、服装、体型、配饰等外形细节；外形一律以参考图为准。
3. 不得改写编号、删除标记、合并角色，或把标记安到别的角色身上；人物称呼必须与原文一致。
4. 台词区一字不改，不要在台词里插入标记。
"""


def build_asset_legend(assets):
    """把 {3: '林小凡'} 变成可读的资产对照文本"""
    if not assets:
        return ""
    items = ["[参考图%d · %s]" % (i, assets[i]) for i in sorted(assets)]
    return "；".join(items)


def _tag_first_occurrence(block, name, idx):
    """在块内给第一次出现的名字补 [参考图N]，已带标记则跳过"""
    tag = "[参考图%d]" % idx
    pos = 0
    while True:
        p = block.find(name, pos)
        if p < 0:
            return block
        tail = block[p + len(name):p + len(name) + 16]
        if re.match(r"\s*[\[【]\s*参考图\s*\d+", tail):
            return block
        before = block[:p]
        # 名字本身已在方括号标记内（如资产对照），跳过
        if before.rfind("[") > before.rfind("]"):
            pos = p + len(name)
            continue
        return block[:p + len(name)] + tag + block[p + len(name):]


def apply_asset_binding(prompt, assets):
    """提交前确定性注入资产对照，并给正文首次出现的人物/道具补编号"""
    text = (prompt or "").strip()
    if not text or not assets:
        return text
    if not text.startswith("【资产对照"):
        header = ("【资产对照（必须严格遵守，编号与参考图顺序一一对应）】\n"
                  + build_asset_legend(assets)
                  + "\n人物与道具的外形、服装、配饰一律以对应参考图为准，禁止替换、合并或凭文字想象。\n")
        text = header + "\n" + text
    # 只在场景/站位/交接三块里补首次出现的标记，避免台词和表演区被污染
    blocks = text.split("\n\n")
    names = sorted(assets.items(), key=lambda kv: len(kv[1]), reverse=True)
    for bi, block in enumerate(blocks):
        head = block.lstrip()
        if not head.startswith(("【场景】", "【站位】", "【交接】")):
            continue
        for idx, name in names:
            if name and name in block:
                blocks[bi] = _tag_first_occurrence(block, name, idx)
                block = blocks[bi]
    return "\n\n".join(blocks)


# ============================ ffmpeg 拼接 ============================

def find_ffmpeg(settings=None):
    """定位 ffmpeg：配置 > PATH > imageio_ffmpeg 自带 > 便携包目录"""
    cands = []
    p = str((settings or {}).get("ffmpeg_path") or "").strip()
    if p:
        cands.append(p)
    w = shutil.which("ffmpeg")
    if w:
        cands.append(w)
    try:
        import imageio_ffmpeg
        cands.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    cands += glob.glob(os.path.join(
        _HERE, "ComfyUI_windows_portable", "python_embeded", "Lib",
        "site-packages", "imageio_ffmpeg", "binaries", "ffmpeg*.exe"))
    for c in cands:
        if c and os.path.isfile(c):
            return c, None
    return None, ("未找到 ffmpeg：请安装 ffmpeg 并加入 PATH，"
                  "或在 workflows.json 的 settings.ffmpeg_path 指定路径")


def probe_video(ffmpeg, path):
    """用 ffmpeg -i 读取宽高/帧率/是否带音轨"""
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-i", path],
                           capture_output=True, timeout=60)
    except Exception:
        return {}
    text = (r.stderr or b"").decode("utf-8", "ignore")
    info = {"has_audio": "Audio:" in text}
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", text, re.S)
    if m:
        info["width"] = int(m.group(1))
        info["height"] = int(m.group(2))
    f = re.search(r"(\d+(?:\.\d+)?)\s*fps", text)
    if f:
        try:
            info["fps"] = max(12.0, min(60.0, float(f.group(1))))
        except ValueError:
            pass
    d = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if d:
        try:
            info["duration"] = (int(d.group(1)) * 3600 + int(d.group(2)) * 60
                                + float(d.group(3)))
        except ValueError:
            pass
    return info


def _even(v):
    return v - (v % 2)


def concat_segments(paths, work_dir, out_path, log_info=None, ffmpeg_path=None):
    """同规格原始画面直拼；规格不一致时回退自动缩放兼容，不裁时长"""
    ffmpeg, err = find_ffmpeg({"ffmpeg_path": ffmpeg_path} if ffmpeg_path else None)
    if err:
        return err
    if not paths:
        return "没有可拼接的分段"

    # 先核对画面规格：一致时不缩放；不一致时走兼容缩放
    specs = []
    for i, src in enumerate(paths, 1):
        info = probe_video(ffmpeg, src)
        if not info:
            return "无法读取分段 %d 的画面信息" % i
        specs.append((info.get("width"), info.get("height"),
                      round(float(info.get("fps") or 0), 3)))
    base = specs[0]
    mismatch = any(s != base for s in specs[1:])

    norm_paths = []
    if mismatch:
        detail = ", ".join("%d:%sx%s@%s" % (i + 1, w, h, f)
                           for i, (w, h, f) in enumerate(specs))
        base_info = probe_video(ffmpeg, paths[0])
        width = _even(int(base_info.get("width") or 0))
        height = _even(int(base_info.get("height") or 0))
        if not width or not height:
            return "无法读取首个分段视频的宽高"
        fps = float(base_info.get("fps") or 24.0)
        if log_info:
            log_info("[LongVideo] 分段画面规格不一致：%s；回退到自动缩放拼接"
                     "（仅此兼容路径会缩放/补边，不裁时长）" % detail)
        # 兼容路径：缩放到首段规格，保持比例补边，不裁切、不拉伸
        for i, src in enumerate(paths, 1):
            info = probe_video(ffmpeg, src)
            norm = os.path.join(work_dir, "norm_%02d.mp4" % i)
            cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", src]
            if info.get("has_audio"):
                amap = ["-map", "0:a:0"]
            else:
                cmd += ["-f", "lavfi", "-i",
                        "anullsrc=channel_layout=stereo:sample_rate=48000"]
                amap = ["-map", "1:a:0"]
            vf = ("scale=%d:%d:force_original_aspect_ratio=decrease,"
                  "pad=%d:%d:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=%g"
                  % (width, height, width, height, fps))
            cmd += (["-map", "0:v:0"] + amap +
                    ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
                     "-crf", "18", "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"])
            # 以输入时长为上限，避免补静音或音频缓冲把分段拉长
            if info.get("duration"):
                cmd += ["-t", "%.3f" % info["duration"]]
            else:
                cmd += ["-shortest"]
            cmd += ["-movflags", "+faststart", norm]
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=900)
            except Exception as e:
                return "分段 %d 兼容缩放失败: %s" % (i, e)
            if r.returncode != 0:
                return ("分段 %d 兼容缩放失败: %s"
                        % (i, (r.stderr or b"").decode("utf-8", "ignore")[-400:]))
            norm_paths.append(norm)
    else:
        if log_info:
            log_info("[LongVideo] 原始画面规格: %sx%s @ %sfps，不裁剪不拉伸"
                     % (base[0], base[1], base[2]))
        # 同规格：只处理音轨，画面原样复制
        for i, src in enumerate(paths, 1):
            info = probe_video(ffmpeg, src)
            norm = os.path.join(work_dir, "norm_%02d.mp4" % i)
            if info.get("has_audio"):
                cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", src,
                       "-map", "0:v:0", "-map", "0:a:0",
                       "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                       "-ar", "48000", "-ac", "2", "-movflags", "+faststart", norm]
            else:
                # 只补静音轨，画面原样复制；-shortest 让静音轨跟随视频时长
                cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", src,
                       "-f", "lavfi", "-i",
                       "anullsrc=channel_layout=stereo:sample_rate=48000",
                       "-map", "0:v:0", "-map", "1:a:0",
                       "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                       "-ar", "48000", "-ac", "2", "-shortest",
                       "-movflags", "+faststart", norm]
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=900)
            except Exception as e:
                return "分段 %d 音频处理失败: %s" % (i, e)
            if r.returncode != 0:
                return ("分段 %d 音频处理失败: %s"
                        % (i, (r.stderr or b"").decode("utf-8", "ignore")[-400:]))
            norm_paths.append(norm)

    list_file = os.path.join(work_dir, "concat.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for p in norm_paths:
            f.write("file '%s'\n" % p.replace("\\", "/").replace("'", "'\\''"))
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
           "-f", "concat", "-safe", "0", "-i", list_file,
           "-c", "copy", "-movflags", "+faststart", out_path]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=900)
    except Exception as e:
        return "拼接失败: %s" % e
    if r.returncode != 0:
        return ("拼接失败: %s\n可手动执行: \"%s\" -f concat -safe 0 -i \"%s\" -c copy \"%s\""
                % ((r.stderr or b"").decode("utf-8", "ignore")[-400:],
                   ffmpeg, list_file, out_path))
    return None


# ============================ 任务编排 ============================

def cleanup_old(root_dir, keep_hours, keep_task_id=None):
    """清理超过保留时长的中间文件与成片"""
    if not os.path.isdir(root_dir):
        return
    deadline = time.time() - float(keep_hours or 24) * 3600
    try:
        names = os.listdir(root_dir)
    except OSError:
        return
    for name in names:
        if name == "results":
            continue
        if keep_task_id and name == keep_task_id:
            continue
        path = os.path.join(root_dir, name)
        try:
            if os.path.isdir(path) and os.path.getmtime(path) < deadline:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass
    results = os.path.join(root_dir, "results")
    if not os.path.isdir(results):
        return
    for name in os.listdir(results):
        if keep_task_id and name.startswith(keep_task_id):
            continue
        path = os.path.join(results, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < deadline:
                os.remove(path)
        except OSError:
            pass


def run_job(task_id, segments, cfg, work_dir, result_path,
            produce_segment, download_segment,
            log_info=None, log_debug=None, log_error=None,
            on_progress=None, ffmpeg_path=None):
    """并发执行分段 -> 下载 -> 拼接

    produce_segment(seg) -> (视频URL, 错误)
    download_segment(url, dest) -> 错误
    """
    os.makedirs(work_dir, exist_ok=True)
    total = len(segments)
    done = [0]
    results = {}
    failed = []
    lock = threading.Lock()
    retries = max(1, int(cfg.get("retries") or 2))

    def _report(stage=None):
        if on_progress:
            try:
                on_progress(done[0], total, stage)
            except Exception:
                pass

    def _one(seg):
        last_err = ""
        for attempt in range(1, retries + 1):
            if log_info:
                log_info("[LongVideo] %s | 段 %d/%d 第 %d/%d 次生成（%ds）"
                         % (task_id, seg["index"], total, attempt, retries,
                            seg["duration"]))
            try:
                url, err = produce_segment(seg)
            except Exception as e:
                url, err = None, "%s: %s" % (type(e).__name__, str(e)[:300])
            if url:
                dest = os.path.join(work_dir, "seg_%02d.mp4" % seg["index"])
                derr = download_segment(url, dest)
                if not derr:
                    with lock:
                        results[seg["index"]] = dest
                        done[0] += 1
                        _report("generating")
                    if log_info:
                        log_info("[LongVideo] %s | 段 %d/%d 完成"
                                 % (task_id, seg["index"], total))
                    return True
                last_err = "段 %d 下载失败: %s" % (seg["index"], derr)
            else:
                last_err = err or "未知错误"
            if log_error:
                log_error("[LongVideo] %s | 段 %d 第 %d 次失败: %s"
                          % (task_id, seg["index"], attempt, last_err))
            if attempt < retries:
                time.sleep(min(10, 3 * attempt))  # 队列/限流类错误留一点恢复时间
        with lock:
            failed.append((seg["index"], last_err))
        return False

    workers = max(1, min(int(cfg.get("concurrency") or 10), total))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(_one, segments))

    if failed:
        detail = "；".join("段 %d: %s" % (i, e) for i, e in sorted(failed))
        return {"ok": False, "error": "有 %d 个分段生成失败（%s）" % (len(failed), detail),
                "segments": results}

    paths = [results[i] for i in sorted(results)]
    _report("concat")
    if log_info:
        log_info("[LongVideo] %s | %d 段全部生成，开始拼接" % (task_id, len(paths)))
    os.makedirs(os.path.dirname(result_path), exist_ok=True)
    cerr = concat_segments(paths, work_dir, result_path,
                           log_info=log_info, ffmpeg_path=ffmpeg_path)
    if cerr:
        return {"ok": False, "error": cerr, "segments": results}
    return {"ok": True, "path": result_path, "segments": results}
