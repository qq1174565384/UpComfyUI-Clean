# AGENTS.md · 接手 updream_comfyUI 的 Agent 操作说明

更新：2026-12-02

## 你是来做什么的

用户把这个项目文件夹（例如 `<项目根>`）交给你时，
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
端口不写死在代码里，全部由 `workflows.json` 的 `ports` 决定，可在 8010 控制台的
「02 端口管理」增删改、拖动排序、启停。

### 当前端口（以 8010「端口管理」为准）

> 下表只反映当前一份配置，增删改后以页面为准，文档不把数量或端口号当常量。
> 端口名称、后端与绑定工作流以「端口管理」的实时显示为准；配置里的显示名可能保留
> 历史前缀（例如 8000 显示「[本地]」、8030 显示本地 UltraFast），不要按名称判断计费。
> 旧端口 8006 / 8016 / 8020 / 8022 已不在当前配置；8014 当前存在（本地视频）。

| 端口 | 名称 | 后端 | 类型 | 协议 |
|---|---|---|---|---|
| 8000 | MinimaxH3 标准 25 步 | RunningHub | 视频 | Seedance 兼容，异步 |
| 8002 | GPT-Image-2 低价版 | RunningHub | 图片 | OpenAI Images，同步 |
| 8004 | p-h3-image 文生图 | ComfyUI | 图片 | OpenAI Images，同步 |
| 8034 | p-h3-image 图片编辑 | ComfyUI | 图片 | OpenAI Images，同步 |
| 8012 | Qwen Image 2.1 Turbo 无审查 | ComfyUI | 图片 | OpenAI Images，同步 |
| 8014 | 本地 H3 UltraFast v80 | ComfyUI | 视频 | Seedance 兼容，异步 |
| 8032 | H3 极速 4 步 v11 | ComfyUI | 视频 | Seedance 兼容，异步 |
| 8036 | H3 LongForge v7.9 长片 | ComfyUI | 视频 | Seedance 兼容，异步 |
| 8038 | H3 UltraFast v11 4步 | ComfyUI | 视频 | Seedance 兼容，异步 |
| 8030 | Wan 3.0（CLI） | Updream CLI | 视频 | Seedance 兼容，异步 |
| 8024 | Wan 3.0（CLI） | Updream CLI | 视频 | Seedance 兼容，异步 |
| 8008 | Seedance 2.5 草稿（CLI） | Updream CLI | 视频 | Seedance 兼容，异步 |

- 视频：提交拿 id → 轮询 → 成功拿 URL；云端可选自动超分。
- 图片：同步返回 URL。
- 8004 与 8034 使用单变体工作流：8004 只做文生图，请求带参考图会返回 400；
  8034 只做图片编辑，无参考图会返回 400，输出尺寸跟随参考图（约 2K）。
- 8032/8014/8036/8038 是本地视频；8030/8024/8008 走本机 updream CLI（Wan 3.0 / Seedance 草稿）。
- 8036 长片用 `comfyui_local_h3_longforge`（LongForge v7.9，场景队列/FL2VA/REF2VA）；
  8038 用 `comfyui_local_h3_ultrafast_v11`（UltraFast 4/6/8 步，参考图 + RTX 超分）。
  两者分别在「07 长片工作台」「08 H3 极速设置」维护专属参数，保存后写入端口 `workflow_settings`。
  8038 默认模型字段可选手动切换；作者模型 `h3ErosMax_beta4` 未下载完成前先用
  `10Eros_Max_h3_ref2va_beta2_pruned_int8_convrot.safetensors` 兜底。
- 旧设计里的 8006（本地 Pika H3）、8016（FLUX.3）、8020（Illustrious）、
  8022（云端 Pika）、8028（Multishot）、旧 8036（导演版）均不在当前配置，说明仅作历史存档；
  当前 8036 已改为 LongForge 长片端口。

### 8010 控制台导航（左侧 9 项）

| 入口 | 用途 |
|---|---|
| 01 运行状态 | ComfyUI / LLM / updream 三列紧凑卡，上状态下配置；端口监听表；工作流扫描告警条；启动/停止底座；Updream CLI 与客户端路径自动探测。 |
| 02 端口管理 | 紧凑列表、行内编辑；拖动排序手柄 + 在线状态点；操作列「链路 / API / 删除」；右上角「新增端口 / 导入到 UPdream / 同步到 UPdream」。 |
| 03 参数链路 | 单页核心配置：运行位置六链路带 + 参数卡片 + 提示词模板 / 三个工作流库 / 超分插帧面板 + 后处理卡片。 |
| 04 算力共享 | 公益性 P2P 算力共享：节点状态、加入/退出共享网络与贡献设置。 |
| 05 控制台 | ComfyUI、各业务端口与汇总日志；行数、自动刷新、复制。 |
| 06 诊断 | 健康总览、配置问题、端口健康表、原始诊断 JSON、AI 诊断助手。 |
| 07 备份迁移 | 导出/导入生成资源 bundle。 |
| 08 长片工作台 | LongForge 场景队列、每段提示词/参考图/音频、采样与导出；保存后由 8036 执行。 |
| 09 H3 极速设置 | UltraFast v11 模型、步数、Sigma、参考图、RTX 预览；保存后由 8038 执行。 |
| 10 帮助 | 页面说明、首次配置流程、错误码。 |

已删除的导航项：模型管理、提示词管理、设置、执行流程、长视频任务页。
旧地址 `#/updream-models`、`#/pipelines`、`#/mapping/<port>`、`#/flow`、
`#/prompts-*`、`#/settings`、`#/ports-upscale`、`#/workflows`、`#/rh-workflows`、
`#/cli` 都会重定向到 `#/chain`（部分会直接切到对应面板）。

### 参数链路（03）要点

- 单页：顶部选端口，下面每个参数项一张卡，三段
  ① UPdream 参数 → ② 处理节点 → ③ ComfyUI 字段 / CLI 参数，带连线。
- 「运行位置」六链路带置顶吸附：01 客户端 → 02 参数处理 → 03 提示词优化 →
  04 生成 → 05 超分/插帧 → 06 回传。站点本身就是导航：
  02 回参数链路、03 切提示词模板、04 切工作流库（ComfyUI / RunningHub / CLI 三库）、
  05 切超分/插帧参数；01 / 06 不可点。没有额外标签栏。
- 切到通用面板（03/04/05）时不显示端口选择行；参数处理（02）页顶部是一条合并工具条
  （端口选择、媒体/后端、模型、参数处理开关、筛选、已同步/保存）。
- 参数卡片默认只显示本端口用得上的参数项；支持筛选（本端口相关 / 全部参数项 /
  未接模型参数 / 有处理动作 / 只看问题 / 预留参数项）、保存、必填 / 已接 / 已映射标记、
  问题条（点问题直接定位）。
- prompt 行末尾有只读「LLM 优化」节点，点开切到提示词模板面板。
- 页面底部「后处理 · 超分 / 插帧」折叠卡：选方案 + 查看全局参数 + 「调参数」。
- 模型级映射与同模型端口共用；处理规则按端口保存，共享流水线保存时自动分叉。
- 运行时为「正式执行」：构建后端参数前先跑参数处理（提示词去空白、比例默认、
  时长钳制、参考图上限、可选转换方式），失败回退原值；顶部可单独关某端口的处理。

### 其他当前行为

- 自动工作流扫描默认关闭：启动/刷新控制台不再自动导入 ComfyUI 工作流或自动建端口；
  只有进入「生成 → ComfyUI 工作流库」点击「探测新增工作流」时才会导入并按需建端口。
  配置键为 `settings.auto_scan_on_start`，设为 `true` 才恢复启动自动扫描。
- 图片端口支持「生成数量」（OpenAI `n` / `count` / `num_images`，1–10，默认串行执行；
  云端按张计费，可用 `settings.image_max_count` 调上限）；视频端口按协议固定 1 条。
- 端口管理支持拖动表头分隔线调整列宽（双击恢复默认），宽度保存在浏览器 localStorage
  `updream.portCols.v1`，不需要重启服务。
- 云端视频端口可选 `updream_wan3.0` 模式（本机 updream CLI 的 wan-3.0，可忽略分辨率，
  固定 480P + 强制超分）或 `magi2` 模式（RunningHub Magi-2 标准 API，固定 1080p、原生音效）。
- 提示词优化按端口配置（开关 + 模板），模板在参数链路 03 站点维护；引擎可为
  RunningHub 云端 LLM、LM Studio、ComfyUI 本地 LLM。失败自动回退原文，不影响出图/出片。
- LLM Key 支持用户级 `~/.runninghub/keys.json` 的 `enterprise`（LLM）与 `consumer`（业务）；
  不要把任何真实 Key 写进仓库文件。
- 长视频入口已从导航移除，相关页面/后端代码/配置仅存档，不要引导用户使用；
  普通视频按单段生成。
- 本地出片需要 ComfyUI 8188 已启动（`start_all.bat` 会一起拉起）；
  MCP 只启动代理端口，不启动 ComfyUI。
- 详细接口、配置键、耗时和限制见同目录 `agent使用帮助.md`；给用户看的简版见
  `Updream使用帮助.txt`；整体架构图见 `架构图.html`。

---

## 二、第一次接手时的标准动作

### 1. 先说明

用类似下面的话告诉用户：

> 这个文件夹是 UPdream 的本地中转服务：云端端口走 RunningHub（按次计费、可并发），
> 本地端口走本机 ComfyUI（免费、串行），部分端口走本机 updream CLI。视频异步、图片同步。
> 8010 是统一控制台，可以在这里管端口、参数链路、工作流库、模板和日志。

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
| 本地视频 | Seedance(火山方舟) | video | http://127.0.0.1:8014 或当前本地视频端口 | Seedance 2.5 | sed2 | 任意非空（可直接用同一个 Key） |
| 本地图片 | OpenAI Images API | image | http://127.0.0.1:8004 | GPT Image 2 | 留空 | 任意非空（可直接用同一个 Key） |

本地图片 8012（Qwen Image 2.1）、本地视频 8032、CLI 视频 8024 / 8030 / 8008
按同样规则另建渠道；实际端口与绑定工作流以 8010 控制台的「端口管理」为准。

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
| `submit_video` | 提交视频任务，返回 task id（长视频入口已下线，按单段提交） |
| `get_video_task` | 查询一次任务 |
| `wait_video` | 轮询到成功/失败/超时 |
| `generate_image` | 文生图或图片编辑；支持生成数量 |

MCP 默认只管理需要的基础端口（云端/本地各一组）；其余端口用 8010 控制台或
`start_all.bat` 启动。工具参数里的 `cloud: true/false` 分别路由到云端/本地视频或图片端口。

### 常用调用示例

本地试片（免费）：

```json
{"prompt": "图1的人物缓缓回头，特写", "images": ["http://127.0.0.1:8014/comfy/view?filename=a.png&type=input"], "ratio": "16:9", "duration": 5, "resolution": "480p", "cloud": false}
```

云端批量（计费）：

```json
{"prompt": "...", "images": ["https://..."], "ratio": "16:9", "duration": 5, "resolution": "720p", "cloud": true}
```

云端超分：

```json
{"mode": "rtx", "sr": true, "interp": true}
```

图片（生成数量 1–10，云端按张计费）：

```json
{"prompt": "雨夜霓虹街头", "size": "1024x1024", "resolution": "2k", "n": 2, "cloud": false}
```

### 长视频（已下线，仅存档）

> 当前版本长视频入口已从左侧导航移除，相关页面、后端代码与配置仅作技术存档。
> 恢复前不要向用户承诺或引导使用长视频；普通视频按单段处理。

- 触发：prompt 以「长视频：」/「长视频:」开头，或在旧端口页开启强制长视频；
  命中后忽略 UPdream 传来的 duration。
- 默认：总时长上限 90 秒、最多 50 段、并发参数 10、单段 4~8 秒、每段先超分再拼接；
  一段可包含 2~3 个连贯镜头，避免切得太碎。排队/生成最长等待 120 分钟。
- 拆段规则：`prompt_rules_longvideo.md`；ASSETS / SEGMENT / DURATION / PROMPT / END
  的输出格式由程序写死。
- 资产绑定：保留原文 `[参考图N]`，优化阶段追加资产约束，提交前再确定性补齐引用。
- 排查：`%TEMP%\updream_longvideo\<taskId>\state.json` 与 `prompts\seg_NN.txt`。
- 旧设计里本地视频端口不支持长视频；带前缀会按普通单段处理。以上内容仅存档。

### Updream Wan3.0（云端视频模式）

- 模式名 `updream_wan3.0`；工作流 id `updream_wan3`，后端 `updream_cli`。
- 普通任务 1 段直出（taskId 以 `w3` 开头）；旧长视频任务逐段交给 CLI 生成（仅存档）。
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
- 单段走普通任务；旧长视频每段调用同一 API（仅存档）；
  排队已满时最多等 120 分钟。
- 排查：`%TEMP%\updream_longvideo\<taskId>\raw\seg_NN.mp4`、`prompts\seg_NN.txt`。

### Updream CLI + Wan3.0（独立脚本）

- `updream_long_video.py`：不经过代理端口，直接用本机 updream CLI 调 `wan-3.0`，
  本地拆段、优化、RunningHub 超分、ffmpeg 拼接、`asset upload` + `node create` 回传。
- 该脚本服务于已下线的长视频场景，仅作技术存档；恢复前不要引导使用。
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
6. 本地端口共用一套 ComfyUI，不要并发提交多个本地视频/图片任务。
7. 云端返回的 URL 是 RunningHub 临时地址，要留存就尽快下载。
8. 不要把 Key 写进任何文件；只放在 MCP 的 `env` 或用户级 `~/.runninghub/keys.json`。
9. 长视频已下线，按单段处理；任务进行中不要重启代理，否则「生成→超分」的衔接状态会丢。
10. 参数链路保存后按页面提示重启对应端口生效；不要在用户任务进行中重启。
11. 规则模板：参数链路 03 站点维护提示词模板，选中即用于该端口；编辑保存后生效。

---

## 六、常见问题

| 现象 | 处理 |
|---|---|
| `updream_status` 某端口无响应 | 调用 `start_services` 或运行 `start_all.bat`；仍失败看 `data\logs\port-<端口>.log` |
| `comfyui.available=false` | 让用户运行 `start_all.bat`，等 30~60 秒 |
| 云端报缺少 RUNNINGHUB_API_KEY | 向用户索要，写入 MCP env 后重启 Agent |
| `WORKFLOW_NOT_EXISTS` / 无权限 | 工作流默认公开；仍失败时按 `agent使用帮助.md` 8.3 的兜底导入 |
| 本地提示「必须至少提供 1 张参考图」 | 该端口是参考生视频工作流，先给图再提交 |
| 余额/并发不足 | 提醒用户充值或降低并发 |
| 只想本地跑 | 所有工具传 `cloud: false`，不需要 RunningHub Key |
| 提示词优化没生效 | 到参数链路 02 确认该端口开关；03 站点确认模板与 LLM 端点 |
| LLM 测试连接失败 | 现在会发真实对话请求；检查 Key、地址、模型，不只是 `/models` |

---

## 七、项目内其他文件

| 文件 | 用途 |
|---|---|
| `mcp_server.py` | MCP stdio 服务（本说明的入口） |
| `mcp_config.example.json` | MCP 配置模板 |
| `agent使用帮助.md` | 完整接口/配置/耗时/限制 |
| `Updream使用帮助.txt` | 给用户看的最简说明 |
| `架构图.html` | 当前整体架构图（端口、后端、数据落点；长视频链路为已下线存档） |
| `workflows.json` | 所有配置：工作流 ID、节点映射、端口、底座、模板、长视频参数（存档） |
| `proxy_runninghub.py` | 全部代理逻辑（多端口共用一份代码，靠 `--port` 区分） |
| `admin_server.py` / `updream_admin/` | 8010 统一控制台：配置 API、页面与诊断 |
| `updream_core/` | 配置 schema/迁移、工作流仓库、运行时决策、导入解析、CLI 模型、参数链路、流水线 |
| `data/pipelines.json` | 参数处理流水线与端口绑定（参数链路保存时写入） |
| `data/interface_standards.json` | UPdream 标准中间层槽位（提示词/图片/视频/音频/其它 + outputs） |
| `start_all.bat` / `start_all.py` | 一键启动 ComfyUI + 全部已启用端口（推荐） |
| `start_updream_console.bat` | 只启动 8010 控制台 |
| `smoke_test.py` | 接口冒烟测试（`python smoke_test.py --writes`） |
| `make_portable.ps1` | 生成便携包；`-Clean` 生成不含个人配置的干净发行包（重置 workflows.json、清日志/备份/缓存/个人模板/生成工作流与密钥） |
| `cleanup_before_share.bat` / `.ps1` | 分发前清理 Key/日志/缓存 |
| `repair/rtx_upscale/` | RTX 超分/插帧工作流与修复 |
| `prompt_rules_video.md` | 视频提示词优化规则（模板库当前生效内容） |
| `prompt_rules_image.md` | 图片提示词优化规则 |
| `prompt_rules_longvideo.md` | 长视频拆段规则（已下线，代码保留） |
| `ui_texts.json` / `ui_labels.json` | WebUI 文案与下拉标签 |
| `tools/param_slot_smoke.py` | 参数槽位离线审计：不提交生成、不扣费，报告写到 `data/param_slot_smoke_report.*` |
| `tools/connect_param_processing.py` | 给端口批量接参数处理（建流水线、绑定、开启正式执行） |
| `tools/verify_param_processing.py` | 校验每个端口参数处理结果与后端参数构建 |
| `tools/pipeline_equiv_check.py` | 流水线接口等价性校验（纯函数，不联网） |
| `tools/` | 其他审计/检查脚本：`port_param_audit.py`、`standards_v1_audit.py`、`port_template_nodes.py`、`stage_check.py` 等 |

### 2026-12-02 界面与链路现状摘要

- 左侧导航固定 10 项：运行状态 / 端口管理 / 参数链路 / 算力共享 / 控制台 / 诊断 / 备份迁移 / 长片工作台 / H3 极速设置 / 帮助。
  模型管理、提示词管理、设置、执行流程、长视频任务页入口已删除，并入参数链路。
- 参数链路为单页：六链路带置顶吸附、站点即导航、参数卡片三段式、后处理折叠卡。
- 端口管理：紧凑列表、行内编辑、拖动排序、状态点、「链路 / API / 删除」、
  表头列宽拖动（`updream.portCols.v1`）、新增 / 导入到 UPdream / 同步到 UPdream。
- 控制台汇总 ComfyUI + 各业务端口 + 汇总日志（当前 12 个端口时共 14 个日志源）；
  200/500/1000/2000 行、2.5 秒自动刷新、复制。
- 诊断：健康总览、端口健康、配置问题、原始 JSON、AI 助手（可带最近日志，重启/停止二次确认）；
  LLM「测试连接」会发真实对话请求。
- 备份迁移：导出/导入工作流+注册表、CLI 平台与模型、端口、提示词模板、标准中间层、
  UPdream 模型模板；导入先校验/预览，`overwrite=false` 时幂等跳过。
- 新增离线工具：`param_slot_smoke.py`、`connect_param_processing.py`、
  `verify_param_processing.py`、`pipeline_equiv_check.py` 等。
- 长视频入口下线，代码与配置仅存档。

## 2026-11-28 变更摘要（历史存档）

- 新增 `updream_core/workflow_sync.py`：ComfyUI UI 工作流 → API 格式、增量扫描、失败清单
  （`data\workflow_need_api`）、手动 API 导入目录（`data\workflow_inbox`）。
- 新增 `updream_core/updream_client.py`：读取/写入 Updream `api_configs`、探测与重启客户端。
  相关接口：`/updream/status|detect|import|reset`、`/settings/updream`。
- 新增 `updream_core/setup_wizard.py`（初始化接口 `/setup/apply`，页面入口已移除）：环境校验、LLM、RTX 部署、
  工作流导入、建端口、同步 Updream。初始化只增不删，重复执行安全。
- 新增 `make_portable.ps1`：生成不含 ComfyUI 的便携包（`-Clean` 生成干净发行包）。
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
  该页面与入口后来下线，接口与队列代码保留。
