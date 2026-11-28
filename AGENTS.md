# AGENTS.md · 接手 updream_comfyUI 的 Agent 操作说明

更新：2026-11-28

## 你是来做什么的

用户把这个文件夹（例如 `F:\bailocat\software\updream\updream_comfyUI`）交给你时，
你需要：

1. 看懂它是什么，并用 3~5 句话向用户说明；
2. 向用户索要 RunningHub API Key（只有云端端口需要）；
3. 把本目录的 `mcp_server.py` 配成 MCP 服务；
4. 之后每次运行，通过 MCP 自动启动/复用代理端口，再调用工具完成任务。

不要修改 `workflows.json` 里的工作流 ID，除非用户明确要求。

---

## 一、这个文件夹是什么

UPdream 的本地 HTTP 中转服务。UPdream 只认 HTTP，代理把请求翻译给三种后端：
本机 ComfyUI（免费、串行）、RunningHub 云端（计费、可并发）、本机 updream CLI。

同一份 `proxy_runninghub.py` 通过 `--port` 启动多个端口，每个端口绑定一条工作流。
端口不写死在代码里，全部由 `workflows.json` 的 `ports` 决定，可在 8010 控制台增删改。

### 当前默认端口（以 workflows.json / 8010 端口管理为准）

| 端口 | 名称 | 后端 | 类型 | 协议 |
|---|---|---|---|---|
| 8000 | [云端] MinimaxH3 标准 25步 | RunningHub | 视频 | Seedance 兼容，异步 |
| 8022 | [云端] MinimaxH3 Pika H3 Flex 6步 | RunningHub | 视频 | Seedance 兼容，异步 |
| 8002 | [云端] GPT-Image-2 低价版 | RunningHub | 图片 | OpenAI Images，同步 |
| 8004 | [本地] 本地 ComfyUI - p-h3-image | ComfyUI | 图片 | OpenAI Images，同步 |
| 8012 | [本地] Qwen Image 2.1 Turbo 无审查 | ComfyUI | 图片 | OpenAI Images，同步 |
| 8014 | [本地] Qwen Edit 2511 无审查（仅编辑） | ComfyUI | 图片 | OpenAI Images，同步 |
| 8016 | [本地] FLUX.3 Klein 无审查 | ComfyUI | 图片 | OpenAI Images，同步 |
| 8020 | [本地] Illustrious XL 无审查 | ComfyUI | 图片 | OpenAI Images，同步 |
| 8006 | [本地] MinimaxH3 Pika H3 6步 | ComfyUI | 视频 | Seedance 兼容，异步 |
| 8008 | [本地] MinimaxH3 10Eros ref2va 无审查 | ComfyUI | 视频 | Seedance 兼容，异步 |

- 视频：提交拿 id → 轮询 → 成功拿 URL；云端可选自动超分。
- 图片：同步返回 URL。
- 云端视频端口支持长视频：prompt 以「长视频：」/「长视频:」开头，或在端口页开启
  强制长视频；命中后 LLM 拆段 → 逐段优化/生成/超分 → ffmpeg 拼接，仍按原异步协议回传。
  本地视频端口不支持长视频。
- `updream_wan3.0` 模式走本机 updream CLI 的 wan-3.0（可忽略分辨率，固定 480P + 强制超分）；
  `magi2` 模式走 RunningHub 的 Magi-2 参考生视频标准 API（固定 1080p、原生音效）。
- 提示词优化按端口配置，模板与开关在 8010「端口管理 → 提示词优化模板」；
  优化失败自动回退原文，不影响出图/出片。
- 本地出片需要 ComfyUI 8188 已启动（`start_all.bat` 会一起拉起）；
  MCP 只启动代理端口，不启动 ComfyUI。
- 详细接口、配置键、耗时和限制见同目录 `agent使用帮助.md`；给用户看的简版见
  `Updream使用帮助.txt`；整体架构图见 `架构图.html`。

---

## 二、第一次接手时的标准动作

### 1. 先说明

用类似下面的话告诉用户：

> 这个文件夹是 UPdream 的本地中转服务：云端端口走 RunningHub（按次计费、可并发），
> 本地端口走本机 ComfyUI（免费、串行）。视频异步、图片同步。
> 8010 是统一控制台，可以在这里管端口、工作流、模板和日志。

### 2. 索要 Key

只有云端端口需要真实 RunningHub Key；只跑本地可以不给。

> 请提供 RunningHub API Key。它会填进 UPdream 客户端的云端渠道，
> 并放在 MCP 配置的环境变量里；不要写进 workflows.json、AGENTS.md、脚本或日志。
> 如果暂时只做本地测试，Key 可以随便填一个非空值（如 local）。

### 3. 在 UPdream 客户端里建渠道

你是 UPdream 客户端自带的 Agent，这一步由你在客户端里直接操作，
不要让用户自己找入口。字段见第三节，建完在生成页选中对应渠道。

### 4. 配置 MCP

把 `mcp_config.example.json` 的内容合并进所用 Agent 的 MCP 配置，
把 `<项目根>` 换成实际路径：

```json
{
  "mcpServers": {
    "updream-comfyui": {
      "command": "<项目根>\\ComfyUI_windows_portable\\python_embeded\\python.exe",
      "args": ["<项目根>\\mcp_server.py"],
      "env": {
        "RUNNINGHUB_API_KEY": "<用户提供的 Key>"
      }
    }
  }
}
```

重启 Agent 后，MCP 进程会常驻；第一次调用工具时会自动启动缺失的代理端口。

### 5. 验证

依次调用：

1. `updream_info` —— 确认项目说明；
2. `updream_status` —— 应看到端口与 ComfyUI 都有响应；
3. 若 `comfyui.available` 为 false，提醒用户双击 `start_all.bat`；
4. 云端要做一次小额测试时，先说明会计费，再调用 `submit_video`。

---

## 三、在 UPdream 客户端里建渠道

你是 UPdream 客户端自带的 Agent，这一步不要推给用户，直接在客户端的
“API / 模型渠道 / 自定义服务商”入口新建，字段照下表填。

| 配置名称 | 协议类型 | 生成类型 | API 地址 | 模型 | Endpoint ID | api-key |
|---|---|---|---|---|---|---|
| 云端视频 | Seedance(火山方舟) | video | http://127.0.0.1:8000 | Seedance 2.5 | sed2 | 用户的 RunningHub Key |
| 云端图片 | OpenAI Images API | image | http://127.0.0.1:8002 | GPT Image 2 | 留空 | 用户的 RunningHub Key |
| 本地视频 | Seedance(火山方舟) | video | http://127.0.0.1:8006 | Seedance 2.5 | sed2 | 任意非空（可直接用同一个 Key） |
| 本地图片 | OpenAI Images API | image | http://127.0.0.1:8004 | GPT Image 2 | 留空 | 任意非空（可直接用同一个 Key） |

其余图片端口 8012/8014/8016/8020、视频端口 8008/8022 按同样规则另建渠道，地址换端口。

操作要点：

1. 名称必须带“云端/本地”，避免用户选错计费渠道。
2. API 地址只填到端口，不要带 `/v1`、`/contents/generations/tasks` 等路径；客户端会自己拼。
3. 模型名照表填；模型名不参与代理路由，但客户端可能会校验。
4. Endpoint ID：视频填 `sed2`；图片留空。
5. api-key：四条都填用户给的 RunningHub Key（本地不校验，填同一个最省事）。
6. 保存后逐条做“测试连接”。本地两条要求 ComfyUI 已启动；云端两条会真实计费，
   测试前先征得用户同意。
7. 在生成页把视频/图片渠道切到对应项；只建渠道不选中，生成时不会生效。

验收标准：

- 客户端里能看到渠道，状态正常；
- 本地图片能出一张 1MP 测试图（免费）；
- 云端渠道不强制测试，除非用户明确同意扣费。

---

## 四、MCP 工具

| 工具 | 作用 |
|---|---|
| `updream_info` | 项目说明（首次调用） |
| `updream_status` | 启停检查 + 当前模式/超分/云端 Key 是否存在 |
| `start_services` / `stop_services` | 手动启动/停止代理端口 |
| `set_video_mode` | 切换视频模式（含 updream_wan3.0） |
| `set_upscale` | 切换云端超分 off/rtx/seedvr2/relayvsr |
| `submit_video` | 提交视频任务，返回 task id；命中长视频条件时自动拆分 |
| `get_video_task` | 查询一次任务 |
| `wait_video` | 轮询到成功/失败/超时 |
| `generate_image` | 文生图或图片编辑 |

MCP 默认只管理需要的基础端口（云端/本地各一组）；其余端口用 8010 控制台或
`start_all.bat` 启动。工具参数里的 `cloud: true/false` 分别路由到云端/本地视频或图片端口。

### 常用调用示例

本地试片（免费）：

```json
{"prompt": "图1的人物缓缓回头，特写", "images": ["http://127.0.0.1:8006/comfy/view?filename=a.png&type=input"], "ratio": "16:9", "duration": 5, "resolution": "480p", "cloud": false}
```

云端批量（计费）：

```json
{"prompt": "...", "images": ["https://..."], "ratio": "16:9", "duration": 5, "resolution": "720p", "cloud": true}
```

云端超分：

```json
{"mode": "rtx", "sr": true, "interp": true}
```

图片：

```json
{"prompt": "雨夜霓虹街头", "size": "1024x1024", "resolution": "2k", "cloud": false}
```

### 长视频（云端视频端口）

- 触发：prompt 以「长视频：」/「长视频:」开头，或在端口页开启强制长视频；
  命中后忽略 UPdream 传来的 duration。
- 默认：总时长上限 90 秒、最多 50 段、并发参数 10、单段 4~8 秒、每段先超分再拼接；
  一段可包含 2~3 个连贯镜头，避免切得太碎。排队/生成最长等待 120 分钟。
- 拆段规则：`prompt_rules_longvideo.md`；ASSETS / SEGMENT / DURATION / PROMPT / END
  的输出格式由程序写死。
- 资产绑定：保留原文 `[参考图N]`，优化阶段追加资产约束，提交前再确定性补齐引用。
- 排查：`%TEMP%\updream_longvideo\<taskId>\state.json` 与 `prompts\seg_NN.txt`。
- 本地视频端口不支持长视频；带前缀会按普通单段处理。

### Updream Wan3.0（云端视频模式）

- 模式名 `updream_wan3.0`；工作流 id `updream_wan3`，后端 `updream_cli`。
- 普通任务 1 段直出（taskId 以 `w3` 开头）；「长视频：」任务逐段交给 CLI 生成。
- `settings.updream_wan3.ignore_resolution` 控制分辨率：
  - `false`（默认）：按 UPdream 的 resolution/megapixels 映射 480P/720P/1080P，超分用全局方案；
  - `true`：忽略传入分辨率，固定 480P，生成后强制 RunningHub RTX 超分。
- 所有任务共用一个固定画布「Updream Wan3.0 任务池」；首次按名称查找、没有才创建，
  并把 id 写回 `settings.updream_wan3.project`。
- 表演/运镜规则已并入通用模板 `prompt_rules_video.md`，所有视频模式共用；
  规则随任务热加载，改文件即生效。
- 接口：`POST /api/updream-wan3 {"ignore_resolution": true|false}`；状态在 `/api/status` 的
  `updream_wan3` 字段。

### Magi-2（云端视频模式）

- 模式名 `magi2`；工作流 id `runninghub_magi2`，`endpoint_type: "magi2"`。
- 走 RunningHub 标准模型 API：`/openapi/v2/sand-ai/magi-2/reference-to-video`，
  查询沿用 `/openapi/v2/query`。
- 参数：prompt 必填；参考图 ≤10 张、视频 ≤5 段、音频 ≤5 段（至少提供一类）；
  duration 4~30 秒；画幅 21:9/16:9/4:3/1:1/3:4/9:16；固定 1080p；`generateAudio=true`。
- 单段走普通任务；长视频每段调用同一 API，固定 1080p，不做超分；
  排队已满时最多等 120 分钟。
- 排查：`%TEMP%\updream_longvideo\<taskId>\raw\seg_NN.mp4`、`prompts\seg_NN.txt`。

### Updream CLI + Wan3.0（独立脚本）

- `updream_long_video.py`：不经过代理端口，直接用本机 updream CLI 调 `wan-3.0`，
  本地拆段、优化、RunningHub 超分、ffmpeg 拼接、`asset upload` + `node create` 回传。
- 先 `--dry-run` 看分段与文案，确认后加 `--yes`；每段扣 Updream 积分，超分另计。
- 前置：`updream auth login` 已完成；RunningHub Key 在 `RUNNINGHUB_API_KEY`
  或 `~/.runninghub/keys.json#consumer`。

---

## 五、必须遵守的规则

1. **不要重启 MCP/代理** while `wait_video` 正在轮询。云端“生成→超分”的衔接状态在代理内存里，重启会丢超分阶段。
2. **模式是全局的**：`set_video_mode` 影响同类视频端口；任务完成后切回用户原来的模式。
3. **云端计费**：`cloud: true` 会扣 RunningHub 余额。批量提交前先向用户确认。
4. **图片/音频必须是 http(s) URL**，不能是本地路径；multipart 上传除外（MCP 工具不支持 multipart）。
5. 视频至少 1 张参考图，最多 9 张；音频最多 3 条；不用的槽位不要传。
6. TaoMate 模式不管选 480p 还是 720p，成片都是 720P。
7. 本地端口共用一套 ComfyUI，不要并发提交多个本地视频/图片任务。
8. 云端返回的 URL 是 RunningHub 临时地址，要留存就尽快下载。
9. 不要把 Key 写进任何文件；只放在 MCP 的 `env` 里。
10. 长视频只在云端视频端口生效；任务进行中不要重启代理，否则逐段生成/超分/拼接的状态会丢。
11. 规则模板：8010 端口页模板下拉选中的就是当前生效规则；编辑保存后直接更新并生效。

---

## 六、常见问题

| 现象 | 处理 |
|---|---|
| `updream_status` 某端口无响应 | 调用 `start_services` 或运行 `start_all.bat`；仍失败看 `data\logs\port-<端口>.log` |
| `comfyui.available=false` | 让用户运行 `start_all.bat`，等 30~60 秒 |
| 云端报缺少 RUNNINGHUB_API_KEY | 向用户索要，写入 MCP env 后重启 Agent |
| `WORKFLOW_NOT_EXISTS` / 无权限 | 工作流默认公开；仍失败时按 `agent使用帮助.md` 8.3 的兜底导入 |
| 本地提示「必须至少提供 1 张参考图」 | 该端口是参考生视频工作流，先给图再提交 |
| 云端缺模型 | 让用户上传对应模型（TaoMate 约 658 MB） |
| 余额/并发不足 | 提醒用户充值或降低并发 |
| 只想本地跑 | 所有工具传 `cloud: false`，不需要 RunningHub Key |

---

## 七、项目内其他文件

| 文件 | 用途 |
|---|---|
| `mcp_server.py` | MCP stdio 服务（本说明的入口） |
| `mcp_config.example.json` | MCP 配置模板 |
| `agent使用帮助.md` | 完整接口/配置/耗时/限制 |
| `Updream使用帮助.txt` | 给用户看的最简说明 |
| `架构图.html` | 当前整体架构图（端口、后端、长视频链路、数据落点） |
| `workflows.json` | 所有配置：工作流 ID、节点映射、端口、底座、模板、长视频参数 |
| `proxy_runninghub.py` | 全部代理逻辑（多端口共用一份代码，靠 `--port` 区分） |
| `admin_server.py` / `updream_admin/` | 8010 统一控制台：配置 API、页面与诊断 |
| `updream_core/` | 配置 schema/迁移、工作流仓库、运行时决策、导入解析、CLI 模型、模型迁移 |
| `start_all.bat` / `start_all.py` | 一键启动 ComfyUI + 全部已启用端口（推荐） |
| `start_updream_console.bat` | 只启动 8010 控制台 |
| `smoke_test.py` | 接口冒烟测试（`python smoke_test.py --writes`） |
| `long_video.py` | 长视频拆段、逐段生成、超分、ffmpeg 拼接 |
| `updream_wan3.py` | Updream CLI wan-3.0 后端 |
| `updream_long_video.py` | 独立长视频脚本：Updream CLI Wan3.0 + RunningHub 超分 + 回传 |
| `repair/rtx_upscale/` | RTX 超分/插帧工作流与修复 |
| `prompt_rules_video.md` | 视频提示词优化规则（模板库当前生效内容） |
| `prompt_rules_image.md` | 图片提示词优化规则 |
| `prompt_rules_longvideo.md` | 长视频拆段规则（端口页可编辑） |
| `ui_texts.json` / `ui_labels.json` | WebUI 文案与下拉标签 |
| `cleanup_before_share.bat` / `.ps1` | 分发前清理 Key/日志/缓存 |

## 2026-11-28 变更摘要

- 新增 `updream_core/workflow_sync.py`：ComfyUI UI 工作流 → API 格式、增量扫描、失败清单
  （`data\workflow_need_api`）、手动 API 导入目录（`data\workflow_inbox`）。
- 新增 `updream_core/updream_client.py`：读取/写入 Updream `api_configs`、探测与重启客户端。
  相关接口：`/updream/status|detect|import|reset`、`/settings/updream`。
- 新增 `updream_core/setup_wizard.py`（初始化接口 `/setup/apply`，页面入口已移除）：环境校验、LLM、RTX 部署、
  工作流导入、建端口、同步 Updream。初始化只增不删，重复执行安全。
- 新增 `make_portable.ps1`：生成不含 ComfyUI 的便携包（已验证 `F:\manju\updream\UpComfyUI`）。
- 启动器改名 `UpComfyUI.exe`（嵌入网页 favicon）；旧 `UPdream.exe` 已移除。
- 端口管理新增「导入到 updream」（只补缺失）与「清空并重建 API」（删除全部后重写并重启客户端）。
- 错误信息统一为中文可操作提示，不回显 api_key/token；`probe_port`、`llm/models` 已收敛原始异常。
- 文档同步更新：`Updream使用帮助.txt`、`agent使用帮助.md` 新增初始化/同步/异常/便携包章节。
- 「运行状态」卡片重排：顶排 ComfyUI（含目录/models）、LLM（含 RunningHub Key）、updream
  （CLI/客户端/API 条数）；底排右侧新增「Updream 路径」卡，可自动探测并保存 CLI 与客户端路径
  （写入 `settings.updream_cli_path` 与 `settings.updream_wan3.cli`；`/updream/detect` 支持 `{cli:true}`）。
- 路径默认值保持可移植：ComfyUI 目录在项目内时保存/展示相对路径（默认 `ComfyUI_windows_portable`）；
  CLI 路径默认留空由脚本自动匹配，客户端路径留空则自动探测，不把本机绝对路径写入默认配置。
- 「初始化向导」/「自动化运行」界面已删除：首次配置直接使用运行状态页的 ComfyUI、
  运行环境 LLM、Updream 路径卡片；`/api/v2/setup/apply` 保留给脚本/Agent 调用。
- 新增「长视频」页与任务队列：`updream_core/longvideo_queue.py` 将任务提交到所选视频端口的
  `/contents/generations/tasks`，后台轮询状态并持久化到 `data/longvideo_tasks.json`；
  接口 `/api/v2/longvideo/tasks`（GET/POST）、`.../tasks/<id>/cancel`、`.../tasks/clear`。
  环境配置导航收进「01 环境配置」分组并去掉「生成资源」小标题。