# UpComfyUI Clean

UPdream 的本地 HTTP 中转控制台：把 UPdream 客户端发来的生成请求，分发给本机 ComfyUI、RunningHub 云端与本机 updream CLI。免费与计费后端可以按端口自由切换，视频与图片协议统一。

[![Release](https://img.shields.io/github/v/release/qq1174565384/UpComfyUI-Clean?label=release)](https://github.com/qq1174565384/UpComfyUI-Clean/releases/latest)
[![Docs](https://img.shields.io/badge/docs-GitHub%20Pages-8a2be2)](https://qq1174565384.github.io/UpComfyUI-Clean/)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-0078d4)](#系统要求)

## 这是什么

UPdream 客户端只认 HTTP。UpComfyUI 在本机运行一个 8010 控制台，把每次生成请求翻译成不同后端能听懂的语言：

- **本机 ComfyUI**：免费、串行执行，适合批量出图与不赶时间的任务。
- **RunningHub 云端**：按次计费、可并发，适合追求速度或并发的任务。
- **本机 updream CLI**：直接调用客户端能力，例如 Wan 3.0 与 Seedance 草稿。

同一份中转代码通过 `--port` 启动多个端口，每个端口绑定一条工作流和一种协议。端口不写死在代码里，全部由 `workflows.json` 的 `ports` 决定，可在控制台「02 端口管理」增删改、排序和启停。

## 主要能力

- **端口管理**：一行一个端口，行内修改后端、工作流、名称与启停，一次同步到 UPdream 客户端。
- **参数链路**：UPdream 参数 → 处理节点 → ComfyUI 字段，三段带连线；比例、时长、参考图上限按端口保存。
- **提示词优化**：按端口开启 LLM 优化，支持 RunningHub 云端 LLM、LM Studio 与 ComfyUI 本地 LLM，失败自动回退原文。
- **工作流库**：ComfyUI / RunningHub / CLI 三个库，导入或扫描后绑定端口。
- **超分与插帧**：RTX 超分、补帧或「超分 + 插帧」组合，按端口保存。
- **算力共享**：公益性 P2P 算力共享，可加入/退出并查看节点状态。
- **诊断与备份**：健康总览、端口健康表、原始诊断 JSON；一键导出/导入配置 bundle。
- **MCP Server**：Agent 通过 MCP 自动启动或复用端口，再调用出图、出片工具。

## 快速开始

1. 从 [Releases](https://github.com/qq1174565384/UpComfyUI-Clean/releases/latest) 下载 `UpComfyUI_Clean_v0.1.9.zip`。
2. 解压到任意非中文路径，保留完整目录结构。
3. 双击 `UpComfyUI.exe`，等待控制台、ComfyUI 与已启用端口就绪。
4. 浏览器打开 <http://127.0.0.1:8010/>，进入「01 运行状态」：
   - 填写 ComfyUI 地址与安装目录，测试连接；
   - 配置运行环境 LLM 与 RunningHub Key（仅云端端口需要）；
   - 按需填写 UPdream 客户端与 CLI 路径。
5. 进入「02 端口管理」，新增或编辑端口并绑定工作流，然后「同步到 UPdream」。
6. 进入「03 参数链路」，确认参数映射并保存。

启动方式：

```text
UpComfyUI.exe               推荐：一键拉起全部服务
start_all.bat               启动控制台 + ComfyUI + 全部端口
start_updream_console.bat   只启动 8010 控制台
托盘菜单「重新启动」         停止全部服务后重新拉起
```

## 端口与协议

视频端口兼容 Seedance 异步协议：提交任务拿 id → 轮询状态 → 成功后取结果 URL。
图片端口兼容 OpenAI Images 同步协议：请求后直接返回 URL，一次可生成 1–10 张。

下表是 v0.1.9 发布时的参考配置；clean 包默认不带业务端口，实际以控制台「02 端口管理」为准。

| 端口 | 名称 | 后端 | 类型 |
|---|---|---|---|
| 8000 | 云端 MinimaxH3 UltraFast v80 5步 | RunningHub | 视频 |
| 8002 | GPT-Image-2 低价版 | RunningHub | 图片 |
| 8008 | Seedance 2.5 草稿 | updream CLI | 视频 |
| 8012 | Qwen Image 2.1 Turbo 无审查 | ComfyUI | 图片 |
| 8014 | 本地 MinimaxH3 UltraFast v80 5步 | ComfyUI | 视频 |
| 8016 | 云端 MinimaxH3 标准 25步 | RunningHub | 视频 |
| 8020 | 本地 MinimaxH3 标准 25步 | ComfyUI | 视频 |
| 8030 | Wan 3.0 | updream CLI | 视频 |
| 8034 | p-h3-image 图片编辑 | ComfyUI | 图片 |

> 8034 只做图片编辑，必须携带参考图；图片端口一次最多 10 张，视频端口固定 1 条。

## 控制台导航

| 入口 | 用途 |
|---|---|
| 01 运行状态 | ComfyUI / LLM / UPdream 三列状态卡，端口监听表，启动与停止 |
| 02 端口管理 | 端口增删改、排序、启停、导入与同步 |
| 03 参数链路 | 参数映射、提示词模板、三个工作流库、超分插帧与后处理 |
| 04 算力共享 | P2P 算力共享网络：节点状态、加入或退出、贡献设置 |
| 05 控制台 | ComfyUI 与各业务端口日志 |
| 06 诊断 | 健康总览、配置问题、端口健康表、AI 诊断助手 |
| 07 备份迁移 | 导出 / 导入生成资源 bundle |
| 08 帮助 | 页面说明、首次配置流程与错误码 |

## MCP 与 Agent

发布包内提供 `mcp_server.py`。把它配成 MCP 服务后，Agent 会在第一次调用工具时自动启动缺失的代理端口，再调用出图、出片能力。

```json
{
  "mcpServers": {
    "updream-comfyui": {
      "command": "<项目根>\\ComfyUI_windows_portable\\python_embeded\\python.exe",
      "args": ["<项目根>\\mcp_server.py"],
      "env": {
        "RUNNINGHUB_API_KEY": "<你的 Key>"
      }
    }
  }
}
```

把 `<项目根>` 换成实际解压路径后重启 Agent。验证顺序：

1. `updream_info` —— 确认项目说明；
2. `updream_status` —— 应看到端口与 ComfyUI 都有响应；
3. 若 `comfyui.available` 为 false，双击 `start_all.bat`；
4. 云端小额测试前先确认会计费，再调用 `submit_video`。

> 真实 API Key 只放在环境变量或 `~/.runninghub/keys.json`，不要写进 `workflows.json`、脚本或日志。

## 文档与下载

- 介绍页：<https://qq1174565384.github.io/UpComfyUI-Clean/>
- 使用文档：<https://qq1174565384.github.io/UpComfyUI-Clean/docs.html>
- 下载中心：<https://qq1174565384.github.io/UpComfyUI-Clean/downloads.html>
- 发布包：<https://github.com/qq1174565384/UpComfyUI-Clean/releases/latest>
- 包内文档：`AGENTS.md`（Agent 操作说明）、`agent使用帮助.md`（完整接口）、`Updream使用帮助.txt`（简版）、`架构图.html`

## 系统要求

- Windows 10 / 11（64 位）
- 发布包自带便携 Python 运行时，无需单独安装 Python
- 本地生成需要 ComfyUI 在 `127.0.0.1:8188` 运行
- 云端生成需要 RunningHub API Key；模型与 ComfyUI 本体不包含在发布包内

## 目录结构

| 路径 | 说明 |
|---|---|
| `proxy_runninghub.py` | 中转核心，多端口共用同一份代码 |
| `admin_server.py`、`updream_admin/` | 8010 控制台后端与前端静态资源 |
| `updream_core/` | 端口进程、工作流导入、首次配置等核心逻辑 |
| `mcp_server.py` | MCP 服务入口 |
| `launcher.py`、`UpComfyUI.exe` | 启动器 |
| `workflows.json` | 端口与工作流绑定配置 |
| `docs/` | GitHub Pages 介绍、文档与下载页 |
| `make_portable.ps1` | 构建 clean 便携包 |
| `RELEASE.md` | 发布流程与校验清单 |
| `AGENTS.md` | 交给 Agent 的项目操作说明 |

## 构建与发布

构建 clean 包：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\make_portable.ps1 `
  -Clean -Dest "F:\path\to\UpComfyUI_Clean_v0.1.9"
```

发布流程、校验清单与 GitHub Pages 设置见 [RELEASE.md](RELEASE.md)。当前版本 v0.1.9 发布包 SHA-256：

```text
0F2C40E712051147D3D8B6DB85270F7C792DF7A5DE35BE31F6115233346352F6
```

## 注意

- clean 包不包含个人配置、日志、密钥与模型文件。
- 端口名称里的「[本地]」「[云端]」前缀可能是历史显示名，计费与否请以后端列和端口管理的实时显示为准。
- 端口数量与名称会随配置变化，文档不把端口号当常量；以「02 端口管理」为准。
