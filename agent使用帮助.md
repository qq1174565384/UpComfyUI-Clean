# UPdream ComfyUI 中转（本地 + 云端）· Agent 使用说明

更新日期：2026-11-28
适用范围：由 `workflows.json` 的 `ports` 决定，默认 10 个端口：
云端视频 8000 / 8022，云端图片 8002，本地视频 8006 / 8008，
本地图片 8004 / 8012 / 8014 / 8016 / 8020。
云端按次计费，Key 由请求头传入，代理不落盘；云端任务可以并发，本地任务串行。
本机地址均指 http://127.0.0.1。

## 项目速览（先读）

一句话：这是一个本机 HTTP 代理，把 UPdream 的视频/图片请求翻译给本地 ComfyUI、
RunningHub 云端或本机 updream CLI，让同一个 UPdream 既能本地免费试片，也能云端并发批量出片。

```text
UPdream
  ├─ 8000 / 8022 云端视频 ─┐→ RunningHub OpenAPI（计费、可并发）
  ├─ 8002        云端图片 ─┘
  ├─ 8006 / 8008 本地视频 ─┐
  ├─ 8004/8012/8014/8016/8020 本地图片 ─┤→ proxy_runninghub.py → 本机 ComfyUI 8188（免费、串行）
  └─ updream_wan3 模式 ────┘→ 本机 updream CLI（wan-3.0）

云端视频端口额外有长视频分支：命中「长视频：」前缀或强制开关
  → LLM 拆段 → 逐段优化/生成/超分 → ffmpeg 拼接 → 按原异步协议回传

云端视频可选 updream_wan3.0 模式：改走本机 updream CLI 的 wan-3.0
  → 单段直出 / 长视频逐段生成 → 可选忽略 UPdream 分辨率（480P + 强制超分）

8010 统一控制台（推荐入口）：http://127.0.0.1:8010/
  → 管理底座、端口与工作流、模板、CLI 模型、备份迁移、日志与诊断
  → 只读写配置与做测试，不直接派发业务任务
```

## 统一控制台 8010（先看这里）

启动：`start_all.bat`（一键拉起 ComfyUI + 全部端口），或 `start_updream_console.bat`
只开控制台；也可 `python admin_server.py --port 8010`。
8010 与所有业务端口共用 `workflows.json`，所有写入走文件锁 + 原子替换。

| 页面 | 用途 |
|---|---|
| 01 运行状态 | 控制台/ComfyUI/端口在线情况，一键重启、打开各端口首页 |
| 02 生成资源（可折叠） | 汇总 ComfyUI 工作流库 / RunningHub 工作流库 / CLI 库；每个库页面右侧直接导入对应配置 |
| ComfyUI 工作流库 | 只显示本地工作流：重命名、导出 JSON；右侧导入 ComfyUI 工作流，可勾选旧模型迁移 |
| RunningHub 工作流库 | 只显示云端工作流：云端工作流 ID、endpoint 类型与 Key 状态；右侧导入 RunningHub 工作流 |
| CLI 库 | 按平台展示 CLI 模型；右侧填写 CLI 命令、Key 与 `--help` 文本自动探测登记，每行可导出命令配置 |
| 03 端口管理 | 端口增删改与排序；每个端口内联编辑后端（本地/云端/CLI）、工作流、长视频、提示词优化模板、超分、插帧。原「提示词模板」「设置」页已并入此处 |
| 04 备份迁移 | 分类勾选导出/导入，可选同 ID 覆盖或跳过 |
| 05 帮助 | 运行流程与调试错误码 |
| 06 诊断 | 端口监听与占用 PID、重启端口/ComfyUI、配置校验 |
| 07 控制台 | ComfyUI 与各端口的实时日志 |

运行规则（重启业务端口后生效）：

- 端口存在时，端口默认绑定优先于启动参数 `--workflow-id`；端口不存在时完全回退旧逻辑。
- 本地与云端都勾选：提交前探测 ComfyUI `/queue`，空闲且可达走本地；本地忙/不可达走云端；
  云端缺 workflow_id 或 Key 时回到本地排队。只在提交前回退，提交后失败不跨后端重试。
- 云端 Key 优先级：请求头 `Authorization` > 8010 底座配置 > 环境变量 > `~/.runninghub/keys.json`。
- 长视频在选工作流之前判断，端口页可设关键词（默认 `长视频：`）或强制；拆段模板在端口页维护。
- 导入的工作流按来源进入 ComfyUI 或 RunningHub 工作流库；RunningHub 导入需填云端工作流 ID。
- 诊断页的「重启 / 清理占用」由 8010 直接管理业务端口进程；会中断正在跑的任务，操作前有确认。

---

| 端口 | 后端 | 能力 | 协议 | 计费 | 并发 |
|---|---|---|---|---|---|
| 8000 / 8022 | RunningHub | 参考生视频（最多 9 图 + 3 音频） | Seedance 兼容，异步 | 按次 | 可并发 |
| 8002 | RunningHub | GPT-Image-2 文生图 / 编辑 | OpenAI Images，同步 | 按次 | 可并发 |
| 8006 / 8008 | 本机 ComfyUI | H3 / 10Eros 参考生视频 | Seedance 兼容，异步 | 免费 | 串行 |
| 8004 / 8012 / 8014 / 8016 / 8020 | 本机 ComfyUI | p-h3-image / Qwen 2.1 / Qwen Edit 2511 / FLUX.3 Klein / Illustrious XL | OpenAI Images，同步 | 免费 | 串行 |

任务流程：

- 视频：POST 提交 → 返回 id → GET 轮询 → succeeded 拿 URL（云端可选自动超分）
- 图片：POST 同步等待 → 直接返回 URL

| 关键文件 | 作用 |
|---|---|
| proxy_runninghub.py | 全部代理逻辑（多端口共用一份代码，靠 --port 区分） |
| workflows.json | 所有配置：工作流 ID、节点映射、端口、底座、模板、长视频参数 |
| admin_server.py / updream_admin/ | 8010 统一控制台：配置 API、页面与诊断 |
| updream_core/ | 配置 schema/迁移、工作流仓库、运行时决策、导入解析、CLI 模型、模型迁移、ComfyUI/LLM 客户端 |
| start_all.py / start_all.bat | 一键启动 ComfyUI + 全部已启用端口 |
| long_video.py | 长视频拆段、逐段生成、超分、ffmpeg 拼接 |
| prompt_rules_video.md | 视频提示词优化规则（模板库当前生效内容） |
| prompt_rules_image.md | 图片提示词优化规则（8002 / 8004 共用，模板库当前生效内容） |
| prompt_rules_longvideo.md | 长视频拆段规则（WebUI 可编辑） |
| 架构图.html | 当前整体架构图（端口、后端、长视频链路、数据落点） |
| workflows\ | 本地 ComfyUI 的 API 格式工作流；导入向导发布的工作流也放这里 |
| cloud_export\ui_delivery\ | 10 份可导入 RunningHub 的 UI 格式工作流 |
| start_all.bat / start_all.py | 一键启动 ComfyUI + 全部已启用端口（推荐） |
| start_updream_console.bat | 启动 8010 统一控制台 |
| Updream使用帮助.txt | 给人看的最简使用说明 |

本地 ComfyUI 提交时，代理会把对应 UI 工作流回填本次实际参数（提示词/参考图/音频/比例/种子），
写入 `ComfyUI\user\default\workflows\Updream\<task_id>.json`，可直接在 ComfyUI 的 Workflows 侧栏打开查看节点。

三条不变量：

1. 请求头里的 RunningHub Key 优先；8010 底座配置的 Key 会写入 workflows.json（页面脱敏展示），只作兜底；也支持环境变量与 `~/.runninghub/keys.json`。
2. 本地 8006/8004 共用一套 ComfyUI，同时只能跑一个任务；云端 8000/8002 不受本地显存限制。
3. 视频模式和云端超分由 8000/8006 共用；本地图片模式只影响 8004。改完会影响其他任务，用完记得切回。

---

## 0. 前置条件与健康检查

启动：双击 start_all.bat，等 ComfyUI（8188）就绪，约 30~60 秒；只想开控制台用 start_updream_console.bat。

| 检查项 | 请求 | 正常结果 |
|---|---|---|
| 代理在线（云端视频） | GET http://127.0.0.1:8000/api/status | backend=runninghub，含 cloud_deploy |
| 代理在线（云端图片） | GET http://127.0.0.1:8002/api/status | 同上 |
| 代理在线（本地视频） | GET http://127.0.0.1:8006/api/status | active_workflow / backend=comfyui |
| 代理在线（本地图片） | GET http://127.0.0.1:8004/api/status | 同上 |
| ComfyUI 在线 | GET http://127.0.0.1:8006/api/comfyui | available=true |
| ComfyUI 原生 | GET http://127.0.0.1:8188/system_stats | HTTP 200 |

鉴权：本地 8004/8006 带 `Authorization: Bearer local`（任意非空即可）；云端 8000/8002 必须带真实的 RunningHub Key。
费用：本地端口不计费；云端按次扣 RunningHub 余额。
提示词优化引擎在 8006 网页选择，云端 RunningHub LLM 会联网并消耗企业 Key；
也可选本地 Qwen3-VL（ComfyUI）或本地 LM Studio（OpenAI 兼容接口，默认 127.0.0.1:1234）；
引擎全局共用；视频模板由 8000 / 8006 共用，图片开关与规则由 8002 / 8004 共用。
注意：本地 8006/8004 共用一套 ComfyUI，视频和图片共用显存，同一时间只会跑一个任务，其余排队；云端 8000/8002 不受本地显存限制。

---

## 1. 调用约定

| 端口 | 协议 | 调用方式 | Key |
|---|---|---|---|
| 8000 / 8006 | Seedance（火山方舟）兼容 | 异步：提交拿 id，再轮询 | 8000 真实 RunningHub Key；8006 任意 |
| 8002 / 8004 | OpenAI Images API | 同步：一次请求等到结果 | 8002 真实 RunningHub Key；8004 任意 |

8002/8004 自动判断：请求里带图片 → 图片编辑；只有提示词 → 文生图。
模型名不参与代理路由；但 UPdream 客户端可能校验，建议照客户端配置示例填（视频 Seedance 2.5，图片 GPT Image 2）。

全局设置（改完会影响所有任务，用完记得切回）：

| 设置 | 配置键 | 可选值 | 切换接口 |
|---|---|---|---|
| 视频模式（8000/8006 共用） | settings.output_policy.video_mode | standard / ultrafast4v80 / pika_ref2va / pika_ref2va_user_mp / pika_taomate / h3_exp_01_encoder、h3_exp_02_10eros_fl2va、h3_exp_03_10eros_ref2va、h3_exp_04_eros_lora（仅 8006）/ updream_wan3.0、magi2（仅 8000） | POST /api/video-mode（旧 /api/local-mode 等价） |
| 本地图片模式 | settings.local_image_mode | standard / fast / qwen / qwen2511 / flux3 / illustrious（仅 8004） | POST 8004 /api/local-image-mode |
| 云端超分 | settings.output_policy.upscale | off / rtx / seedvr2 / relayvsr | POST 8000 /api/local-upscale |

提示词优化在网页里配置，Agent 调接口时不需要传；模式切换用上表的接口：

- 提示词模板：8006 视频可选「默认中文」「默认英文」或自定义模板，选择即应用；英文模板台词仍保留原文。
- 图片提示词优化：8002 / 8004 图片页共用独立开关与规则 `prompt_rules_image.md`（默认关闭）；开启后两端口走同一引擎，失败自动回退原文。

---

## 2. 本地视频 8006

### 2.1 提交任务

POST http://127.0.0.1:8006/api/v3/contents/generations/tasks
（代理只校验路径以 /contents/generations/tasks 结尾，前缀可不同）

请求头：Authorization: Bearer local，Content-Type: application/json

请求体：

```json
{
  "model": "seedance-2.5",
  "content": [
    {"type": "text", "text": "图1的女孩在雨夜街头奔跑，霓虹反光，手持镜头跟随"},
    {"type": "image_url", "image_url": {"url": "http://127.0.0.1:8004/comfy/view?filename=xxx.png&type=output"}},
    {"type": "image_url", "image_url": {"url": "http://127.0.0.1:8006/comfy/view?filename=coat.png&type=input"}},
    {"type": "audio_url", "audio_url": {"url": "http://127.0.0.1:8006/comfy/view?filename=voice.wav&type=input"}}
  ],
  "ratio": "16:9",
  "duration": 5,
  "resolution": "720p"
}
```

字段说明：

| 字段 | 说明 |
|---|---|
| model | 不校验，随便填 |
| content[].type=text | 提示词，取最后一个 text |
| content[].type=image_url | 参考图，必须是 http(s):// 可访问的 URL；顺序即 <Picture 1..9> |
| content[].type=audio_url | 参考音频，同上必须是 http(s):// URL，最多 3 条，顺序即 <Audio 1..3> |
| content[].type=video_url | 本地不支持，会被忽略 |
| ratio / aspect_ratio | 1:1、4:3、3:2、16:9、9:16、3:4、2:3、21:9；默认 16:9，未知值按 16:9 |
| duration | 秒，默认 5，按 5~15 夹取；帧数 24fps 自动对齐 17n+5，实际时长可能略长（5s→124 帧≈5.17s，10s→243 帧≈10.13s） |
| megapixels | 可选，直接指定百万像素，优先级高于 resolution |
| resolution | 可选，480p≈0.5MP，720p≈1.0MP；不传默认 1.0MP；上限 4.0MP |

硬约束：

- 至少 1 张参考图，否则 400；最多 9 张，多传被截断
- 参考音频最多 3 条
- 不传的槽位留空即可，不要传 "None"
- 参考图不需要自己压缩：工作流会按生成分辨率等比缩小（只缩不放），上传 4K 图不会明显变慢

返回：

```json
{"id": "9f0c...", "status": "running"}
```

### 2.2 轮询结果

GET http://127.0.0.1:8006/api/v3/contents/generations/tasks/{id}
（同一请求头；间隔建议 3~5 秒）

| status | 含义 | 处理 |
|---|---|---|
| running | 排队或生成中 | 继续轮询 |
| succeeded | 完成 | 取 content.video_url，GET 下载 mp4 |
| failed | 失败 | 读 error.message（常见：ComfyUI 退出、节点报错） |

服务端排队/生成最长等待 120 分钟，不会主动掐任务；客户端超时建议留 ≥120 分钟。

典型耗时（本机 16 GB，仅参考）：UltraFast 5 步 v80 明显快于标准 25 步；分辨率、时长、参考图张数都会影响。

### 2.3 提示词写法

- 默认开启「提示词优化」：写自然语言分镜即可（"图1的人物走进图2的房间，镜头缓慢推近"），代理会扩写成官方 H3 格式并补上 <Picture i> 标签。
- 提示词模板在 8006 网页选择：「默认中文」「默认英文」或自定义模板，选择即应用；英文模板输出英文分镜正文，台词仍保留原语言。Agent 不需要传语言参数。
- 优化引擎也在 8006 网页选择，云端 RunningHub LLM / 本地 Qwen3-VL（ComfyUI，可读参考图）/ 本地 LM Studio 由 8000 和 8006 共用；云端引擎下可选模型 DeepSeek V4.1 Flash（默认）/ Doubao Seed 2.1 Pro；网页可编辑、新增模板并恢复默认。
- LM Studio 默认连 `http://127.0.0.1:1234/v1`，模型名留空会自动取第一个非 embedding 模型；需要读参考图时在 LM Studio 加载视觉模型。默认带 `reasoning_effort=none`，避免本地推理模型把上下文耗在思考上。
- 如果关掉优化，就必须自己按官方格式写，并用 <Picture 1>、<Audio 1> 指代参考素材，否则模型可能不认参考图。
- 每个镜头建议单独一次任务；不要在一条提示词里塞多个场景。

### 2.4 切换出片模式（全局持久化）

POST http://127.0.0.1:8006/api/local-mode
（8000 上等价的接口是 /api/video-mode，两者写同一个设置）

```json
{"mode": "ultrafast4v80"}
```

8006 可选 5 种常规模式 + 4 种 H3 无审查实验模式；8000 为 5 种常规模式 + 2 种云端模式：
standard / ultrafast4v80 / pika_ref2va / pika_ref2va_user_mp / pika_taomate；
实验模式 h3_exp_01_encoder / h3_exp_02_10eros_fl2va / h3_exp_03_10eros_ref2va / h3_exp_04_eros_lora（仅 8006）。
standard = 25 步 + EasyCache；ultrafast4v80 = 社区 5 步极速模板；实验模式见 8.2.1。
切换写入 settings.output_policy.video_mode，下一个任务生效，重启后保留。
这是全局设置，改完记得切回，避免影响其他任务。

### 2.5 常见错误

| 返回 | 原因 | 处理 |
|---|---|---|
| 503 本地 ComfyUI 不可用 | 60 秒内连不上 8188 | 等启动完成，或看 ComfyUI 页签日志 |
| 400 该工作流为参考生视频，必须至少提供 1 张参考图 | 没传图 | 补图 |
| 500 本地工作流模板读取失败 / 提交到 ComfyUI 失败 | 模板或节点校验问题 | 看代理窗格与 ComfyUI 日志 |
| 401 | 没带 Authorization | 补 Bearer local |
| failed 无法连接 ComfyUI | ComfyUI 中途退出 | 重启 start_all.bat |

### 2.6 云端视频 8000（并发，按次计费）

协议与 8006 完全一致，只是后端换成 RunningHub：

- 提交：POST http://127.0.0.1:8000/contents/generations/tasks
- 轮询：GET http://127.0.0.1:8000/contents/generations/tasks/{id}
- 请求头：Authorization: Bearer <RunningHub 个人 Key>（必须是真实 Key，本地端口才可任意填）
- 请求体字段与 2.1 相同：content + ratio + duration + resolution/megapixels

云端模式（写入 settings.output_policy.video_mode，8000/8006 共用）：

| 模式 | 说明 |
|---|---|
| standard | H3 标准 25 步，输出 1080P 收尾缩放 |
| ultrafast4v80 | UltraFast v80 5 步 |
| pika_ref2va | Pika H3 Flex 参考生视频 6 步 |
| pika_ref2va_user_mp | Pika 手动 MP 6 步（默认） |
| pika_taomate | Pika 一采 + TaoMate3 二采，固定输出 720P |

切换：POST http://127.0.0.1:8000/api/video-mode，body {"mode":"pika_ref2va_user_mp"}。
这是全局设置，云端和本地共用，改完记得切回。

云端超分（生成完成后自动追加）：

POST http://127.0.0.1:8000/api/local-upscale
```json
{"mode": "rtx", "params": {"sr": true, "interp": true}}
```

mode 可选 off / rtx / seedvr2 / relayvsr；rtx 再按 sr / interp 拆成
rtx_sr / rtx_interp / rtx_sr_interp 三份工作流。超分失败会回退原片。

并发说明：
- 云端每个请求独立提交到 RunningHub，可同时跑多个，上限取决于账号并发额度；
- 本地 8006 共用一套 ComfyUI，会排队；
- 云端任务的“生成→超分”状态在代理内存里，任务期间不要重启代理。

常见云端错误：

| 返回 | 原因 | 处理 |
|---|---|---|
| 400 云端工作流 ID 未配置 | workflows.json 里还是占位符 | 填真实 workflow_id |
| NODE_INFO_MISMATCH / WORKFLOW_NOT_EXISTS | ID 不对、工作流未公开或账号无权限 | 核对 ID，或导入 ui_delivery 后回填 |
| 401 / 需要 RunningHub API Key | 没带 Key 或 Key 无效 | 填真实 RunningHub Key |
| 余额或并发不足 | 账号欠费 / 并发超限 | 充值或降低并发 |
| 缺模型 | 工作流引用的模型在 RunningHub 不存在 | 上传模型或换模式 |

冒烟测试耗时（480p/5s，云 4090D vs 本地 4070TiS）：
标准 230s vs 226s；UltraFast 83s vs 127s；ref2va 94s vs 64s；
user_mp 106s vs 85s；TaoMate 88s vs 64s。完整表与结论见本文 8.4。

### 2.7 长视频模式（仅 8000）

触发条件（满足其一）：

- prompt 以「长视频：」或「长视频:」开头；
- 8000 首页勾选“所有任务强制走长视频”。

命中后忽略 UPdream 传来的 duration，但协议不变：仍然是 POST 提交拿 id、GET 轮询。
8006 不支持长视频，带前缀会按普通单段处理。

处理流程：

1. LLM 按 `prompt_rules_longvideo.md` 拆段，输出固定格式
   （`ASSETS:` + `SEGMENT n` / `DURATION` / `PROMPT` / `END`）。
2. 每段走云端提示词优化（`prompt_rules_video.md` + 长视频资产约束），
   保留原文 `[参考图N]`，禁止虚构人物外形。
3. 每段提交 RunningHub 并轮询；提交串行化，遇到 421 队列上限自动退避重试，
   排队/生成最长等待 120 分钟；wan-3.0 段遇到云端排队已满同样最多等 120 分钟。
4. 每段按当前超分方案处理（RTX / SeedVR2 / RelayVSR），失败保留原片继续。
5. ffmpeg 同规格时按原始画面直接拼接，不裁剪、不拉伸、不裁时长，仅补静音轨；
   某段超分失败导致规格不一致时，自动缩放到首段规格补边后拼接。成片挂到
   `/files/longvideo/<taskId>.mp4`，仍按原任务协议回传。

默认参数（`settings.long_video`）：

| 键 | 默认 | 说明 |
|---|---|---|
| `max_total_seconds` | 90 | 拆段总时长上限，超过直接拒绝 |
| `max_segments` | 50 | 最大分段数，超过截断并告警 |
| `concurrency` | 10 | 并发参数；实际受账号队列限制，提交会排队 |
| `segment_min` / `segment_max` | 4 / 8 | 单段时长范围（秒）；一段可包含 2~3 个连贯镜头 |
| `segment_default` | 4 | 模型没写 DURATION 时的兜底 |
| `upscale_timing` | `per_segment` | 每段先超分再拼接；也支持 `after_concat` / `off` |
| `retries` | 2 | 单段失败重试次数 |
| `keep_hours` | 24 | 中间文件保留时长 |

规则与资产：

- 拆解规则文件 `prompt_rules_longvideo.md`，可在 8000 首页“长视频模式”卡编辑；
  固定输出格式由程序写死，不受规则文件影响。
- 原文 `[参考图N]` 会保留；优化阶段追加资产约束，提交前再确定性补资产对照头
  和首次出现的引用标记。
- 每段最终提交文案：`%TEMP%\updream_longvideo\<taskId>\prompts\seg_NN.txt`；
  任务状态：同目录 `state.json`。

限制：

- 8006 不支持长视频；本地测试请去掉前缀。
- 并发 10 是参数上限，RunningHub 账号队列更小时会自动排队，不是卡死。
- 任务进行中不要重启代理，否则逐段生成、超分与拼接状态会丢。

### 2.8 提示词模板与规则

- WebUI“视频提示词优化”里的模板下拉只列真实模板；选中的模板就是当前生效规则，选择即应用。
- 编辑后点“保存”会同时更新该模板和当前生效规则；不再有“只改当前规则、不写模板”的入口。
- 拆段规则是独立文件 `prompt_rules_longvideo.md`，不跟视频优化模板混用。
- 表演时序统一用 `[起-止s]: 动作` 时间段，不再用 0s / 1s / 5s 这类孤立时间点。

### 2.9 Updream CLI + Wan3.0 独立长视频

适用于：不经过 8000/8006，直接用本机 updream CLI 调 Updream 的 `wan-3.0`，
再在本地做拆段、提示词优化、RunningHub 超分、ffmpeg 拼接和画布回传。

前置：

- 安装并登录 updream CLI（0.2.0），`updream auth status` 能看到当前用户。
- `updream model get wan-3.0` 确认账号可用；当前参数为 2~30 秒、
  480P/720P/1080P、参考图上限 10 张。
- RunningHub 超分 Key：环境变量 `RUNNINGHUB_API_KEY`，或
  `~/.runninghub/keys.json` 里的 `consumer`。
- 脚本：`updream_long_video.py`。

先 dry-run（只拆段 + 优化，不生成、不扣视频积分）：

```powershell
$py = "ComfyUI_windows_portable\python_embeded\python.exe"  # 相对程序目录
& $py updream_long_video.py -p "你的长视频剧本" --max-total 90 --dry-run
```

确认分段和优化文案后，加 `--yes` 生成（每段扣 Updream 积分，超分另计 RunningHub 费用）：

```powershell
& $py updream_long_video.py -p "你的长视频剧本" `
  --images "F:\ref1.png" --images "F:\ref2.png" `
  --model wan-3.0 --resolution 720P --ratio 16:9 `
  --concurrency 2 --max-total 90 --yes
```

常用参数：

- `--images`：可重复；本地图会先 `asset upload`，也可直接传 http(s) URL。
- `--project <id>`：复用已有 Updream 项目；不填则自动新建。
- `--segments-json`：跳过拆段，直接用现成 segments JSON。
- `--no-enhance` / `--no-upscale`：跳过优化 / 超分，便于分段排查。
- `--dry-run`：零视频费用，只看拆段和最终文案。

产物：

- 成片：`%TEMP%\updream_cli_longvideo\<id>\final.mp4`（或 `--output`）。
- 每段文案：同目录 `prompts\seg_NN.txt`。
- 状态与幂等键：同目录 `state.json`；运行日志：`run.log`。
- 成功后会输出 `project_id`、`asset_url`、`node_id`；成片已上传素材并创建画布视频节点。

注意：

- Wan3.0 对 5 秒请求实际返回约 6.2 秒；脚本不裁剪时长、不裁剪/拉伸画面，
  成片会保留模型原始时长。拆段总时长上限按请求时长计算，实际成片可能略长。
- CLI 官方不支持超分，所以超分固定走 RunningHub；`--no-upscale` 可跳过。

### 2.10 8000 的 Updream Wan3.0 模式（updream_wan3.0）

8000 首页“云端视频模式”下拉新增 `Updream Wan3.0`（variant `updream_wan3.0`，
仅 8000 可选，8006 不显示也不接受）。选中后该端口的所有视频任务改走本机 updream CLI
的 `wan-3.0`，不再提交 RunningHub 工作流；UPdream 侧提交/轮询协议完全不变。

单段与长视频自动分流：

- 普通提示词：不拆段，1 段直接生成；后台仍复用长视频任务结构（taskId 以 `w3` 开头）。
- 以「长视频：」开头或勾选“所有任务强制走长视频”：照常 LLM 拆段、逐段优化，
  但每一段都交给 updream CLI 生成，再超分、拼接、回传。

分辨率开关（8000 模式卡里勾选，写入 `settings.updream_wan3.ignore_resolution`）：

- 不勾选（默认）：按 UPdream 传来的 `resolution` / `megapixels` 映射到
  480P / 720P / 1080P（≤0.55MP→480P，≤0.95MP→720P，其余 1080P）。
  超分沿用全局超分方案（`settings.output_policy.upscale`）。
- 勾选“忽略 UPdream 分辨率”：忽略传入参数，固定 480P 生成；生成完成后强制走
  RunningHub RTX 超分（即使全局超分是 off）。RunningHub Key 优先用请求里的，
  没有则读 `~/.runninghub/keys.json#consumer` 或 `RUNNINGHUB_API_KEY`。

排队策略：云端提示“视频任务排队已满”时不直接失败，按 30s→120s 退避重试，
最多等 120 分钟；单次 CLI 等待也放宽到 120 分钟。

参数约束：wan-3.0 单段时长 2~30 秒，画幅 adaptive / 21:9 / 16:9 / 4:3 / 1:1 / 3:4 / 9:16，
参考图最多 10 张；视频/音频参考当前不转发给 CLI。模型实际返回时长可能略长于请求
（5 秒约 6.2 秒），代理不裁剪，成片保留模型原始时长。

配置与排查：

- `settings.updream_wan3`：`ignore_resolution` / `model`（默认 wan-3.0）/ `cli`（留空用
  `%USERPROFILE%\bin\updream.exe`）/ `project`（共享画布 ID）。
- 所有 wan-3.0 任务统一写入画布「Updream Wan3.0 任务池」，首次自动创建并写回
  `project`，之后复用，不再每个任务新建；画布名不含密钥或任务号。
- 表演 / 运镜规则已并入通用模板 `prompt_rules_video.md`，所有视频模式（含 wan3）共用；
  直接改这个文件即可，下一次任务生效。
- 切换接口：`POST /api/updream-wan3 {"ignore_resolution": true|false}`。
- 每段原片：`%TEMP%\updream_longvideo\<taskId>\raw\seg_NN.mp4`；
  提交文案：同目录 `prompts\seg_NN.txt`；成片：`results\<taskId>.mp4`。
- CLI 未登录或找不到时提交会直接报错，先在终端执行 `updream auth status`。
- CLI 0.2.0 的 Windows 包官方标注未实跑，本机已验证可用；
  `cli.json` 权限告警可忽略，或自行收紧文件 ACL。
- 每段生成都会扣 Updream 积分，首次建议 1~2 段；并发不要一上来就拉满。

### 2.11 8000 的 Magi-2 模式（magi2）

8000 首页“云端视频模式”下拉新增 `Magi-2 参考生视频`（variant `magi2`，
工作流 id `runninghub_magi2`，仅 8000；8006 不可选）。

- 后端：RunningHub 标准模型 API
  `POST /openapi/v2/sand-ai/magi-2/reference-to-video`；查询沿用 `/openapi/v2/query`，
  结果取 `results[].url`。
- 参数：`prompt` 必填（1~15000 字）；`imageUrls` ≤10、`videoUrls` ≤5、`audioUrls` ≤5，
  至少提供一类；`duration` 4~30 秒（小于 4 会抬到 4）；画幅 21:9 / 16:9 / 4:3 / 1:1 / 3:4 / 9:16；
  分辨率固定 1080p；`generateAudio=true`（费用含在时长里）。
- 参考媒体直接透传：公网 URL 或 Base64 data URI，不额外上传。
- 单段：普通任务，返回 taskId 后由客户端轮询；不做超分。
- 长视频：每段调用同一 API，固定 1080p，不做超分；排队已满按 15~45 秒退避，最多等 120 分钟。
- 提示词优化沿用统一模板 `prompt_rules_video.md`。

---

## 3. 本地图片 8004

### 3.1 文生图（只有提示词）

POST http://127.0.0.1:8004/v1/images/generations

```json
{
  "model": "gpt-image-2",
  "prompt": "雨夜霓虹街头，赛博朋克女孩背影，电影感，35mm",
  "size": "1024x1024",
  "resolution": "2k",
  "n": 1
}
```

| 参数 | 说明 |
|---|---|
| prompt | 必填 |
| size | 只用于决定画幅，如 1024x1024 / 1536x1024 / 1024x1536；自动吸附到 1:1、4:3、3:2、16:9、3:4、2:3、9:16、21:9 |
| quality | low=1MP，medium=4MP，high=8MP |
| resolution | 1k/1mp=1MP，2k/4mp=4MP，4k/8mp=8MP；与 quality 二选一，resolution 优先 |
| n | 只出 1 张，传其它值无效 |
| model | 不校验 |

不传分辨率时默认 4MP；上限 8MP；16 GB 显存建议不超过 4MP。
无审查模式（qwen / qwen2511 / flux3 / illustrious）默认 1MP、上限 4MP；提示词按原文送模型（中英文都可以）。
提示词会被优化成英文（材质、光线、构图描述更准）；中文需求直接传，不用自己翻译。
启用图片页的「图片提示词优化」时，代理会先用 LLM 改写再送工作流（默认关闭）；否则由工作流内置扩写处理（fast / qwen / qwen2511 / flux3 / illustrious 不扩写）。

返回（同步，直接给结果）：

```json
{
  "created": 1730000000,
  "data": [{"url": "http://127.0.0.1:8004/comfy/view?filename=p_h3_image_t2i_00009_.png&type=output"}]
}
```

- 同步接口，最长等 900 秒（可用环境变量 RH_IMAGE_TIMEOUT 调整），客户端超时要大于这个值。
- 热态 1MP/4MP 通常 20~40 秒；首次请求要加载模型，可能 1~2 分钟；8MP 更久。
- 返回的 URL 由代理转发 ComfyUI 的 output 文件，代理关掉就失效，需要留存请下载到本地。

### 3.2 图片编辑（带图片）

POST http://127.0.0.1:8004/v1/images/edits （multipart，任意带 filename 或 image/* 的字段都会当图片，按出现顺序）

```bash
curl.exe -X POST http://127.0.0.1:8004/v1/images/edits ^
  -H "Authorization: Bearer local" ^
  -F "prompt=把图1的背景换成雪山，人物服装保持图2" ^
  -F "image=@F:/pics/base.png" ^
  -F "image=@F:/pics/ref_coat.png"
```

也支持 JSON 传图片 URL：

```json
{
  "prompt": "把图1的背景换成雪山，人物服装保持图2",
  "image": [
    "http://127.0.0.1:8004/comfy/view?filename=base.png&type=output",
    "http://127.0.0.1:8006/comfy/view?filename=ref_coat.png&type=input"
  ],
  "size": "1024x1024"
}
```

规则：

- 第 1 张 = 被编辑图（内容主体），第 2~8 张 = 参考图（人物 / 服装 / 道具 / 风格）
- 输出比例跟随第 1 张图，内部固定按 4MP 生成，quality/resolution 不改变编辑分辨率
- 最多 8 张，多传截断
- 优化后的提示词是英文，会写成“保留图1 的某某、把某某改成某某”的描述；图1/图2 的指代仍然有效（来自工作流内置扩写或图片提示词优化）
- 同步返回，结构同文生图

本地文件怎么喂给代理：代理只认 http(s) URL（不支持 file:// 或本地路径）。把文件放进
ComfyUI_windows_portable\ComfyUI\input\（音频/图片）或 output\，再用
http://127.0.0.1:8006/comfy/view?filename=文件名&type=input|output 引用即可；
multipart 的 -F image=@本地文件 不受此限制，会直接读本地文件。

### 3.3 切换出图模式（全局持久化）

POST http://127.0.0.1:8004/api/local-image-mode

```json
{"mode": "fast"}
```

standard = 8 步 + 提示词扩写；fast = 6 步蒸馏，文生图关闭扩写、图片编辑保留扩写。
qwen = Qwen Image 2.1 Turbo 无审查（ChatR Labs INT8 + 8 步 Turbo LoRA，CFG1），支持文生图与图片编辑：无参考图走 2.1 Turbo 文生图，带参考图自动切换编辑工作流（最多 9 张）；不扩写提示词，默认 1MP、上限 4MP。
qwen2511 = Qwen-Image-Edit-2511 Q4 GGUF + NSFW LoRA + 4 步 Lightning；只做图片编辑（最多 3 张参考图），不带参考图返回 400；1MP。
flux3 = FLUX.3 Klein 蒸馏版 INT8 + 4B 文本编码器；文生图 15 步，带参考图自动切换编辑（最多 9 张）；1~4MP。
illustrious = Illustrious XL v0.1（SDXL，无审查）；文生图 28 步，带参考图走 0.55 降噪重绘（不是指令编辑，只保留大致构图）；1~4MP。
（原方案 D 的 Pony V6 XL 在 HF 镜像下载过慢，改用同为 SDXL 无审查的 Illustrious XL；如需 Pony 可后续单独替换 checkpoint。）
写入 workflows.json 的 settings.local_image_mode，下一个任务生效。
实测（热态 4MP）：fast 25s / standard 27s，差异不大；fast 的主要收益是首次请求不加载 6.3 GB 扩写模型、显存更低。草稿用 fast，定稿用 standard。
Qwen 模式实测：1MP 约 8s、4MP 约 23s（热态）；首次请求要加载约 6.8 GB 主模型 + 8.7 GB 文本编码器，约 20~40s。
qwen2511 / flux3 / illustrious 实测（1MP，经 8004，含模型首次加载）：qwen2511 编辑 36s；flux3 文生图 33s、编辑 18s；illustrious 文生图 26s。切换模型后首次请求会重新加载权重，耗时会更高。
qwen2511 依赖 ComfyUI-GGUF 自定义节点和 `gguf` Python 包（已安装）；缺任一项时 GGUFLoaderKJ 的模型下拉为空，提交会失败。
模型文件（ComfyUI_windows_portable\ComfyUI\models）：
- diffusion_models\qwen-image-2.1-step90000-INT8-ConvRot-comfy.safetensors
- loras\chatrlabs-omni-turbo-8step-fp32.safetensors
- text_encoders\qwen3vl_8b_int8_convrot.safetensors
- vae\qwen_image_2.1_vae_bf16.safetensors
- diffusion_models\qwen-image-edit-2511-Q4_K_M.gguf（B：Qwen Edit 2511）
- loras\qwen-image-edit-plus-nsfw-lora.safetensors、Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors（B）
- text_encoders\qwen_2.5_vl_7b_fp8_scaled.safetensors、vae\qwen_image_vae.safetensors（B）
- diffusion_models\flux3-image-klein-int8-convrot.safetensors、text_encoders\qwen3vl_4b_int8_convrot.safetensors、vae\flux2-vae.safetensors（C）
- checkpoints\Illustrious-XL-v0.1.safetensors（D）

### 3.4 常见错误

| 返回 | 原因 |
|---|---|
| 400 缺少 prompt | 没传提示词 |
| 503 本地 ComfyUI 不可用 | 8188 未就绪 |
| 500 任务超时 (900s) | 图太大或显存不足，降分辨率重试 |
| 500 参考图下载失败 / 上传失败 | 图片路径或 URL 不可访问 |

### 3.5 云端图片 8002

协议与 8004 完全相同（/v1/images/generations、/v1/images/edits），区别只有后端：

- Key 必须是真实 RunningHub Key，按次计费；本地 8004 才可任意填；
- 模型固定走 RunningHub 的 GPT-Image-2 工作流，模型名同样不参与路由；
- 同步返回，耗时取决于云端队列，通常比本地慢；
- 参考图和编辑图会先上传到 RunningHub，再由云端工作流读取；
- 返回的 URL 是 RunningHub 的临时地址，需要留存请及时下载。

错误处理：401 检查 Key；余额/并发不足看 RunningHub 账号；缺模型参考 8.3 的兜底。

### 3.6 图片提示词优化（8002 / 8004 共用）

- 开关与配置：`settings.prompt_enhancer_image`（`enabled`，可选 `rules_file` / `max_images`）；两个图片端口共用，改一次两边生效，默认关闭。
- 规则文件：`prompt_rules_image.md`；模板库与历史在 `rules_history/image/`，内置模板「默认图片」来自 `prompt_templates/image/默认图片.md`。
- 引擎沿用全局 `settings.prompt_enhancer_engine`（runninghub / comfyui / lmstudio）；在任意页面切换引擎都会同时影响图片与视频。
- 注入位置：画幅/分辨率确定后、提交工作流前；只把 http(s) URL 参考图送多模态，multipart 二进制只参与出图。
- 失败不阻断：优化失败、超时或返回空内容时自动回退原文并照常出图；优化结果按 scope=image 进提示词缓存，可在页面清空。
- WebUI：8002 / 8004 图片页显示「图片提示词优化」卡，可开关、编辑规则、选模板、恢复默认；视频页文案不变。
- Qwen 模式同样走该优化（纯文生图）；Qwen 工作流本身不做二次扩写。

---

## 4. Agent 决策建议

| 场景 | 建议 |
|---|---|
| 分镜草稿 / 快速试错 | 8006 视频 ultrafast4v80 + 480p + 4~5s；8004 图片 fast + 1MP |
| 正式出片（本地） | 8006 视频 standard + 720p；8004 图片 standard + 4MP |
| 正片/局部重绘 | 8004 图片 standard（带参考图编辑） |
| 无审查 / 二次元写实 | 8004 图片 qwen（文生图 / 图片编辑，默认 1MP、上限 4MP，原文提示词） |
| 批量出片 / 交付 | 8000 + pika_ref2va_user_mp，480p/720p 多任务并发提交 |
| 云端质量优先 | 8000 + standard（1080P 收尾）或 pika_taomate（固定 720P） |
| 云端超分 | rtx 快；seedvr2 质量好但慢；relayvsr 折中；失败自动回退原片 |
| 成本控制 | 先在 8006 试提示词，定稿再上 8000；云端单条约 0.14~0.38 元 |
| 人物一致性 | 参考图控制在 3~4 张；每张 1MP 约 +2.7% 采样 token，9 张全满约 +24% |
| 大图参考 | 直接传原图，工作流会自动缩到生成面积（只缩不放），不用自己压 |
| 需要转场/多镜头 | 拆成多次任务，视频之间用同一套参考图保持一致性 |
| 排队冲突 | 本地只有一个 ComfyUI，视频和图片不要并发提交；云端不受此限 |

---

## 5. 接口速查

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | 8000 /contents/generations/tasks | 提交云端视频任务（需真实 RunningHub Key） |
| GET | 8000 /contents/generations/tasks/{id} | 查询云端视频任务 |
| POST | 8000 /api/video-mode | 切换视频模式（8006 含 4 种 H3 实验模式；8000 含 updream_wan3.0 / magi2；设置共用） |
| POST | 8000 /api/updream-wan3 | Wan3.0 是否忽略 UPdream 分辨率（480P + 强制超分） |
| POST | 8000 /api/local-upscale | 切换云端超分 off/rtx/seedvr2/relayvsr |
| GET | 8000 /api/status | 云端视频状态（含 cloud_deploy） |
| POST | 8002 /v1/images/generations | 云端文生图（需真实 RunningHub Key） |
| POST | 8002 /v1/images/edits | 云端图片编辑 |
| GET | 8002 /api/status | 云端图片状态 |
| POST | 8006 /api/v3/contents/generations/tasks | 提交本地视频任务 |
| GET | 8006 /api/v3/contents/generations/tasks/{id} | 查询本地视频任务 |
| POST | 8006 /api/local-mode | 切换视频模式（旧接口，等价 /api/video-mode） |
| GET | 8006 /api/status | 查看当前工作流与 ComfyUI 地址 |
| GET | 8006 /api/comfyui | ComfyUI 是否可用 |
| POST | 8004 /v1/images/generations | 本地文生图（同步） |
| POST | 8004 /v1/images/edits | 本地图片编辑（同步，multipart 或 JSON URL） |
| POST | 8004 /api/local-image-mode | 切换本地图片模式 standard/fast/qwen/qwen2511/flux3/illustrious |
| GET | 8004 /v1/models | 模型名列表（固定返回 gpt-image-2 系列） |
| GET | 8004 /api/status | 查看当前工作流与 ComfyUI 地址 |
| GET | 8004 /api/comfyui | ComfyUI 是否可用 |

---

## 6. 配置与文件位置

| 内容 | 位置 |
|---|---|
| 主配置 | `<项目根>\workflows.json`（整包可搬移，不含绝对路径） |
| 视频模式（8000/8006 共用） | settings.output_policy.video_mode（旧键 settings.local_h3_variant 会同步保留） |
| 本地图片模式 | settings.local_image_mode（standard / fast / qwen / qwen2511 / flux3 / illustrious） |
| 云端超分 | settings.output_policy.upscale + settings.cloud_upscale.workflow_ids |
| 工作流 ID | workflows[].workflow_id（云端 5 个 + 超分 5 个） |
| ComfyUI 地址 / 等待时间 | settings.comfyui_url / settings.comfyui_wait |
| 提示词优化 | settings.prompt_enhancer_engine（runninghub / comfyui 共用）+ settings.prompt_enhancer_local（enabled / rules_file / qwen3vl_model） |
| 图片提示词优化（8002/8004 共用） | settings.prompt_enhancer_image（enabled / rules_file）+ 共用 settings.prompt_enhancer_engine；规则 prompt_rules_image.md |
| 长视频参数 | settings.long_video（enabled / force_all / max_total_seconds / max_segments / segment_min / segment_max / segment_default / concurrency / upscale_timing） |
| Updream Wan3.0 | settings.updream_wan3（ignore_resolution / model / cli / project）；工作流 id `updream_wan3` |
| 长视频拆解规则 | prompt_rules_longvideo.md（WebUI 可编辑；固定输出格式写死在 long_video.py） |
| 长视频状态 / 分段 | %TEMP%\updream_longvideo\<taskId>（state.json / prompts / 分段 / 成片） |
| WebUI 文案与标签 | ui_texts.json / ui_labels.json |
| 架构图 | 架构图.html |
| 端口 | workflows.json 的 ports（默认 8000/8002/8004/8006/8008/8012/8014/8016/8020/8022） |
| 出片目录 | ComfyUI_windows_portable\ComfyUI\output |
| 运行日志 | %TEMP%\runninghub_proxy.log |
| 人工配置说明 | Updream使用帮助.txt |
| Agent 说明 | agent使用帮助.md |

---

## 7. 两条最短可用命令

视频（提交 + 轮询）：

```bash
curl.exe -X POST http://127.0.0.1:8006/api/v3/contents/generations/tasks ^
  -H "Authorization: Bearer local" -H "Content-Type: application/json" ^
  -d "{\"content\":[{\"type\":\"text\",\"text\":\"图1的人物缓缓回头，特写\"},{\"type\":\"image_url\",\"image_url\":{\"url\":\"http://127.0.0.1:8006/comfy/view?filename=a.png&type=input\"}}],\"ratio\":\"16:9\",\"duration\":5,\"resolution\":\"480p\"}"

curl.exe -H "Authorization: Bearer local" http://127.0.0.1:8006/api/v3/contents/generations/tasks/你的id
```

图片（文生图）：

```bash
curl.exe -X POST http://127.0.0.1:8004/v1/images/generations ^
  -H "Authorization: Bearer local" -H "Content-Type: application/json" ^
  -d "{\"prompt\":\"雨夜霓虹街头，赛博朋克女孩背影\",\"size\":\"1024x1024\",\"resolution\":\"1k\"}"
```

---

## 8. 云端 8000 方案（原理 / 部署 / 耗时 / 限制）

### 8.1 请求链路与并发

UPdream → 本地代理 → 两种后端：

- 8006：本机 ComfyUI 8188，排队串行，不花钱；
- 8000：RunningHub OpenAPI，按次计费，可并发。

云端每个请求独立提交，拿到 taskId 后由 UPdream 轮询；并发上限取决于 RunningHub 账号额度，不是代理。8000 在本机只做上传和轮询，几乎不占显存，可以和 8006 的本地任务同时跑。代理不保存 Key，Key 来自请求头 Authorization: Bearer。

长视频也走 8000，但每段提交会串行化，并对 421 队列上限自动退避重试；
实际吞吐受 RunningHub 账号队列限制，`concurrency=10` 只是参数上限。

### 8.2 视频模式与超分

模式写在 settings.output_policy.video_mode，8000/8006 共用：

| variant | 说明 |
|---|---|
| standard | H3 标准 25 步，输出固定 1080P 收尾缩放 |
| ultrafast4v80 | UltraFast v80 5 步 |
| pika_ref2va | Pika H3 Flex 参考生视频 6 步 |
| pika_ref2va_user_mp | Pika 手动 MP 6 步（默认） |
| pika_taomate | Pika 一采 + TaoMate3 二采，固定输出 720P |
| updream_wan3.0 | 仅 8000：本机 updream CLI 调 wan-3.0；可选忽略分辨率（480P + 强制 RTX 超分） |
| magi2 | 仅 8000：RunningHub 标准模型 API Magi-2；1080p、原生音效、4~30 秒 |
| h3_exp_01_encoder | 仅 8006：标准 fl2va 底模 + abliterated GGUF 编码器；25 步 |
| h3_exp_02_10eros_fl2va | 仅 8006：10Eros fl2va int8 + abliterated 编码器；25 步 |
| h3_exp_03_10eros_ref2va | 仅 8006：10Eros ref2va int8 + abliterated 编码器；25 步 |
| h3_exp_04_eros_lora | 仅 8006：标准 fl2va + 现有 Eros turbo LoRA 0.5；euler 10 步 |

代理在 cloud_h3 组里按 variant 精确匹配，所以模式名必须和 workflows.json 一致。
`updream_wan3.0` 的后端是 `updream_cli`，单段与长视频都走 CLI；8006 会回退到本地 standard。
`magi2` 走 RunningHub 标准模型 API（`endpoint_type: "magi2"`），固定 1080p、原生音效，
长视频每段调用同一 API 且不做超分；8006 同样不可选。

超分写在 settings.output_policy.upscale：

| 方案 | 说明 |
|---|---|
| rtx_sr | RTX 2x 超分 |
| rtx_interp | RTX 2x 补帧 |
| rtx_sr_interp | RTX 超分+补帧 |
| seedvr2 | SeedVR2 2x |
| relayvsr | RelayVSR 2x |

RTX 按 sr/interp 开关拆成前三份工作流；超分失败会回退原片，不影响主任务返回。

长视频使用同一套超分设置，默认每段先超分再拼接；单段超分失败会保留原片参与拼接，
不会中断整条长视频。

工作流 API 允许只下发实际用到的节点：没传的 LoadImage/LoadAudio 保持 None 会被自动跳过，所以 5 个视频模式直接用 workflow_id 调用，不需要发布 AI 应用。

#### 8.2.1 H3 无审查实验模式（仅 8006）

| variant | 底模 / 编码器 | 工作流文件 | 冒烟结果（0.3MP / 2s / 1 参考图） |
|---|---|---|---|
| h3_exp_01_encoder | 标准 fl2va int8 + abliterated GGUF 11.78GB | workflow_h3_exp_01_encoder_api.json | 成功，256s（模型冷加载） |
| h3_exp_02_10eros_fl2va | 10Eros fl2va beta2 int8 18.81GB + abliterated | workflow_h3_exp_02_10eros_fl2va_api.json | 成功，264s |
| h3_exp_03_10eros_ref2va | 10Eros ref2va beta2 int8 19.53GB + abliterated | workflow_h3_exp_03_10eros_ref2va_api.json | 成功，174s |
| h3_exp_04_eros_lora | 标准 fl2va + Eros turbo LoRA 0.5 + abliterated | workflow_h3_exp_04_eros_lora_api.json | 成功，165s |

- 新增模式只加到 8006 下拉，8000 云端下拉不含实验模式；原 5 个模式及工作流均未改动。
- 编码器加载用 `CLIPLoaderGGUF`、类型 `minimax`；缺 ComfyUI-GGUF 节点或 gguf 包时该下拉为空。
- 冒烟测试使用中性提示词与同一张参考图，仅验证链路与画面正常；NSFW 效果需自行用实际提示词对比。
- 实验工作流默认 25 步（实验04 为 euler 10 步），输出仍按 8006 的收尾缩放规则处理。

### 8.3 部署

10 个工作流已在 RunningHub 公开，workflows.json 已填好 ID，对方可以直接用，不需要重新导入或回填。

唯一必做：在 UPdream 的云端视频/图片配置里填自己的 RunningHub Key；本地 8004/8006 的 Key 任意非空。

首次自检：

- http://127.0.0.1:8006/api/status → backend=comfyui
- http://127.0.0.1:8006/api/comfyui → available=true

兜底：个别账号策略可能不允许调用他人公开工作流。遇到 WORKFLOW_NOT_EXISTS 或无权限时，把 cloud_export/ui_delivery 里的 10 份 UI JSON 导入对方账号，再把新的 /workflow/{ID} 回填 workflows.json；TaoMate 若提示缺模型，上传 minimax_h3_latent_upscaler_3d_conv_v1_bf16（约 658 MB）。

### 8.4 冒烟耗时（2026-11-26）

条件：视频 480p / 5 秒 / 16:9 / 1 张参考图；超分用同一段 720p / 5 秒源片；云端 4090D 取 taskCostTime，本地 4070 Ti SUPER 取提交到完成。

视频：

| 模式 | 云端 4090D | 本地 4070TiS | 本地/云端 |
|---|---|---|---|
| H3 标准 25 步 | 230s | 226.0s | 0.98x |
| UltraFast v80 5 步 | 83s | 127.4s | 1.54x |
| Pika ref2va 6 步 | 94s | 63.9s | 0.68x |
| Pika user_mp 6 步 | 106s | 84.5s | 0.80x |
| Pika TaoMate 双遍 | 88s | 63.9s | 0.73x |

超分：

| 方案 | 云端 4090D | 本地 4070TiS | 本地/云端 |
|---|---|---|---|
| RTX 超分 2x | 13s | 13.5s | 1.04x |
| RTX 补帧 2x | 21s | 6.2s | 0.30x |
| RTX 超分+补帧 | 24s | 18.2s | 0.76x |
| SeedVR2 3B 2x | 214s | 246.8s | 1.15x |
| RelayVSR 2x | 35s | 33.3s | 0.95x |

结论：重任务云端略快或持平；短任务本地更快（省掉实例启动和排队）；批量出片用云端并发，试片用本地。云端单任务约 0.14–0.38 元。

### 8.5 参数与已知限制

1. 时长单位：standard 在节点 230.length，单位是帧（24fps，5 秒 = 124 帧）；ref2va/ultrafast/user_mp/taomate 单位是秒，mapping 必须写 duration_unit: seconds。
2. standard 的提示词和时长都在节点 230（MiniMaxH3ReferenceToVideo），不是旧图的 250/200；报 NODE_INFO_MISMATCH(nodeId=250) 就是 mapping 没改。
3. 空图槽/空音频槽会被跳过；pika 前两个图槽 149/150 默认是本地文件名，workflows.json 配了 min_image_slots: 2，只传 1 张图时自动补第 2 槽。
4. TaoMate 二采固定 720P，即使提交 480p。
5. RunningHub 的 RTX 节点只有 quality / resize_type / resize_type.scale，没有 strength / image_encoding；代理已不下发。
6. 代理重启会丢失“生成→超分”的内存状态，任务期间不要重启（生成结果本身仍在 RH）。
7. 启动脚本会强制释放 8000/8002/8004/8006/8188，端口被其他软件占用时会被一并关掉。
8. SeedVR2 默认按 3B 图导出；选 7B 时代理会覆盖 unet_name，RH 没有该文件就切回 3B。
9. standard 工作流末尾有固定的 1920x1080 收尾缩放，所以 480p 生成也会输出 1080P。

### 8.6 迁移、换 ComfyUI 目录与分发前清理

迁移（整包搬走）：

- 项目内代码与配置全部用相对路径，复制到任意位置都能用；只有两处需要手动处理：
  1. `mcp_config.json` 里的项目绝对路径要改成新路径（该文件同时含 MCP Key，不要外发）；
  2. 端口号被占用时，在 8010「端口管理」改端口，或改启动脚本。
- 迁移后启动 `start_all.bat`，确认「运行状态」三卡正常，再跑 `python smoke_test.py`。

换 ComfyUI 目录：

- 在「运行状态 → ComfyUI」把目录改成新位置，支持相对路径（按项目根解析）和绝对路径。
- 地址/端口要与新 ComfyUI 实际监听一致；保存后到「诊断」确认 exists 与 models_dir 为 true。
- 模型迁移提供旧/新目录即可扫描，兼容 `...\ComfyUI_windows_portable`（自动找其下 `ComfyUI\models`）与直接指向 `ComfyUI` 目录两种写法。
- 改完要重启本地端口（8004/8012/8014/8016/8020/8006/8008）才生效。

分发前清理：

必须删除：`.rh_api_key`、`proxy_runninghub.log`、`prompt_cache.json`、`logs\`、`data\logs\`、`mcp_config.json`、`data\migration_manifest.json`、`__pycache__\`、`tools\__pycache__\`、`workflows.json.lock`、`smoke_report.json`。

建议删除：`backup_custom_nodes\`、`cloud_export/imported_ids.json`、`data\config_backups\`、`data\template_backups\`。

可忽略：代码横幅里的作者名、`python_embeded\Scripts\cli.py` 的 shebang 旧路径。

直接运行 `cleanup_before_share.bat` 即可，已覆盖以上条目。

## 2026-11-28 新增能力（初始化 / Updream 同步 / 便携包）

### 初始化接口（/setup/apply，页面入口已移除）

界面上的「自动化运行」已删除；接口保留给脚本/Agent 调用。

`POST /api/v2/setup/apply` 的请求体：

```json
{
  "comfy_dir": "D:\\ComfyUI_windows_portable",
  "comfy_url": "http://127.0.0.1:8188",
  "updream_path": "D:\\Updream\\updream_web.exe",
  "llm": {"base_url": "https://.../v1", "model": "...", "api_key": "..."},
  "auto_import": true,
  "auto_bind": true,
  "sync_updream": true,
  "launch_updream": false
}
```

行为约定：

- `updream_path` 为空时保留已保存路径，不会把设置清空；`llm.api_key` 为空时保留旧 Key。
- RTX 修复只部署缺失节点与工作流；工作流扫描只导入新增或内容变化的文件。
- 已绑定端口直接复用，不重建、不覆盖；`launch_updream=false` 时不会启动客户端。
- 实测重复执行前后 ports/workflows 完全一致，仅写入 `setup_done` 等运行标记。
- 返回 `steps[]`（ok/error/warning/skipped）、`scan`（scanned/imported/skipped/failed）、`status`。

### Updream API 配置

- `GET /api/v2/updream/status`：exe、configured_path、data_db、config_count、cli（configured/path/exists）。
- `POST /api/v2/updream/detect`：按「运行中进程 → 已保存路径 → 常见目录」探测 exe；传 `{"cli": true}` 则探测 updream CLI。
- `POST /api/v2/settings/updream`：`{"path": "...", "cli": "..."}` 分别保存客户端与 CLI 路径；CLI 同时写入 `settings.updream_wan3.cli`。
- `POST /api/v2/updream/import`：只新增缺失项（同 `base_url + generation_type` 跳过），成功后自动重启客户端。
- `POST /api/v2/updream/reset`：删除 `api_configs` 全部记录后按端口重建，Key 按 provider 沿用旧值；成功后自动重启客户端。
- 映射：视频 `provider=seedance, model=sed2, endpoint_id=sed2`；图片 `provider=openai, model=gpt-image-2, endpoint_id=NULL`。
- 写入 `%APPDATA%\updream\data.db`；客户端运行时可写，但列表需重启后刷新（接口已自动做）。

### 错误与敏感信息约定

- 返回给前端的错误只包含可操作信息，不回显 `api_key`、`Authorization`、token。
- 典型文案：
  - 端口探测非数字：`端口号必须是 1-65535 的数字`；连不上：`无法连接端口 8000（连接被拒绝或服务未启动）`。
  - LLM：`无法连接 LLM（地址），请检查地址与网络` / `LLM 返回 HTTP 401，请检查地址、模型与 Key`。
  - 导入 UI 工作流：`E_NOT_WORKFLOW` + 手动导出 API 的提示。
  - Updream 未初始化：`未找到 Updream 数据文件（路径），请先安装或启动一次 Updream 客户端`。

### 无 ComfyUI 便携包

`powershell -ExecutionPolicy Bypass -File .\make_portable.ps1 -Dest D:\UpComfyUI`

- 排除 `ComfyUI_windows_portable`、日志、缓存、临时备份。
- 已验证在 `F:\manju\updream\UpComfyUI` 独立运行：页面、工作流库、端口状态、备份迁移、
  Updream 同步均正常；ComfyUI 目录缺失时返回明确错误。
- 同机测试第二份时用 `python admin_server.py --port 8011`，不要启动同一批业务端口。
- 分发前仍需 `cleanup_before_share.bat`；`workflows.json` 可能含 LLM/端口 Key。
