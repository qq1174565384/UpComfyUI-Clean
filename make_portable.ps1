# 生成可迁移的便携包：复制本项目（含自带 Python 运行时），排除 ComfyUI。
# 用法：
#   powershell -ExecutionPolicy Bypass -File .\make_portable.ps1
#   powershell -ExecutionPolicy Bypass -File .\make_portable.ps1 -Dest D:\UpComfyUI_portable
#   powershell -ExecutionPolicy Bypass -File .\make_portable.ps1 -Clean -Dest D:\UpComfyUI_v0.1.2
#
# -Clean 会生成不含个人配置的干净包：workflows.json 由 workflows.default.json 生成
# （内置当前端口参数、工作流与参数处理默认值，密钥/个人路径已清空），
# 并清掉日志、备份、缓存、临时文件、输出与个人密钥/扫描状态。

param(
    [string]$Dest = "",
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Dest) {
    $Dest = Join-Path (Split-Path -Parent $Root) "UpComfyUI_portable"
}

Write-Host "==============================" -ForegroundColor Cyan
Write-Host " UpComfyUI 便携包（自带 Python，不含 ComfyUI）" -ForegroundColor Cyan
Write-Host " 源: $Root" -ForegroundColor Cyan
Write-Host " 目标: $Dest" -ForegroundColor Cyan
if ($Clean) { Write-Host " 模式: 干净包（不带个人配置）" -ForegroundColor Cyan }
Write-Host "==============================" -ForegroundColor Cyan

# 目标目录正在运行时不覆盖，避免替换运行中的程序或清掉正在使用的配置
$running = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ExecutablePath -and $_.ExecutablePath.StartsWith($Dest, [System.StringComparison]::OrdinalIgnoreCase)
}
if ($running) {
    $ids = ($running | ForEach-Object { $_.ProcessId }) -join ", "
    throw "目标目录正在运行（PID: $ids），请先停止该实例再打包：$Dest"
}

if (-not (Test-Path (Join-Path $Root "UpComfyUI.exe"))) {
    throw "未找到 UpComfyUI.exe，请先运行 build_launcher.bat"
}
if (-not (Test-Path (Join-Path $Root "runtime\python\python.exe"))) {
    throw "未找到 runtime\python\python.exe，请先构建自带 Python 运行时"
}

$excludeDirs = @(
    ".git",
    "ComfyUI_windows_portable",
    "__pycache__",
    "backups",
    "data\logs",
    "data\config_backups",
    "data\template_backups",
    "data\temp",
    "data\cache",
    "data\outputs",
    "data\tmp",
    "data\workflow_need_api",
    "data\workflow_inbox",
    "rules_history",
    "p2p_registry",
    "p2p_registry_deno",
    "封面优化"
)
$excludeFiles = @("*.log", "*.pyc", "workflows.json.lock", ".rh_api_key", "prompt_cache.json",
    "workflows.v1.bak.json", "workflows.json.bak_*", "workflow_scan_state.json",
    "workflow_scan_state.json.bak_*",
    "smoke_report.json", "mcp_config.json", "comfyui_start.json",
    "*.bak", "*.bak_*", "standards_v1_inventory.json", "standards_v1_inventory.md",
    "PROGRESS.md", "ScreenShot_*.png", "param_slot_smoke_report.*", "_tmp_*.png",
    (Join-Path $Root "tools\cloudflared.exe"))

New-Item -ItemType Directory -Force -Path $Dest | Out-Null
$rcArgs = @($Root, $Dest, "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/R:2", "/W:2")
foreach ($dir in $excludeDirs) { $rcArgs += @("/XD", (Join-Path $Root $dir)) }
foreach ($file in $excludeFiles) { $rcArgs += @("/XF", $file) }

& robocopy @rcArgs
$code = $LASTEXITCODE
if ($code -ge 8) { throw "复制失败（robocopy 返回 $code）" }

$dataDir = Join-Path $Dest "data"
foreach ($sub in @("logs", "config_backups", "template_backups", "temp", "cache", "outputs",
        "templates", "workflow_need_api", "workflow_inbox")) {
    New-Item -ItemType Directory -Force -Path (Join-Path $dataDir $sub) | Out-Null
}

if ($Clean) {
    # data 仅保留内置契约与内置云端模板，其余运行数据全部清除
    $keepData = @("interface_standards.json", "mapping_templates.json", "templates\builtin_cloud.json")
    $stash = Join-Path $env:TEMP ("upcomfy_keep_" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $stash | Out-Null
    foreach ($rel in $keepData) {
        $src = Join-Path $dataDir $rel
        if (Test-Path -LiteralPath $src) {
            $dst = Join-Path $stash $rel
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
            Copy-Item -LiteralPath $src -Destination $dst -Force
        }
    }
    Get-ChildItem -LiteralPath $dataDir -Force -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force
    foreach ($rel in $keepData) {
        $src = Join-Path $stash $rel
        if (Test-Path -LiteralPath $src) {
            $dst = Join-Path $dataDir $rel
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
            Copy-Item -LiteralPath $src -Destination $dst -Force
        }
    }
    Remove-Item -LiteralPath $stash -Recurse -Force -ErrorAction SilentlyContinue
    # 运行目录首次启动会自动重建
    foreach ($sub in @("logs", "config_backups", "template_backups", "temp", "cache", "outputs",
            "workflow_need_api", "workflow_inbox")) {
        New-Item -ItemType Directory -Force -Path (Join-Path $dataDir $sub) | Out-Null
    }
    # 提示词规则历史属于个人运行数据
    $rulesHistory = Join-Path $Dest "rules_history"
    if (Test-Path $rulesHistory) { Remove-Item $rulesHistory -Recurse -Force }
    # 工作流仅保留内置提示词优化工作流与默认工作流库；用户库与社区副本都不进发行包
    $wfDir = Join-Path $Dest "workflows"
    if (Test-Path $wfDir) {
        Get-ChildItem -LiteralPath $wfDir -Force |
            Where-Object { $_.Name -ne "workflow_prompt_qwen3vl_api.json" -and $_.Name -ne "library" } |
            Remove-Item -Recurse -Force
    }
    # 作者账号的工作流 ID 不随包分发
    $importedIds = Join-Path $Dest "cloud_export\imported_ids.json"
    if (Test-Path $importedIds) { Remove-Item $importedIds -Force }
    # cloudflared 为可选外网隧道工具，不随发行包分发
    $cloudflared = Join-Path $Dest "tools\cloudflared.exe"
    if (Test-Path $cloudflared) { Remove-Item $cloudflared -Force }
    $py = Join-Path $Dest "runtime\python\python.exe"
    # 默认参数：优先用随包 workflows.default.json（已去除密钥与个人路径），缺失时退回空白配置
    $defaultCfg = Join-Path $Dest "workflows.default.json"
    if (Test-Path $defaultCfg) {
        $script = "import json; " +
            "src = r'$defaultCfg'; " +
            "d = json.load(open(src, encoding='utf-8')); " +
            "s = d.setdefault('settings', {}); " +
            "s.update({'portable_isolated': True, 'setup_done': False, 'auto_scan_on_start': False}); " +
            "s.setdefault('prompt_enhancer_cloud', {}).update({'api_key_env': '', 'keys_file': '', 'keys_name': ''}); " +
            "json.dump(d, open(r'$Dest\workflows.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=2)"
    } else {
        $script = "import json, sys; sys.path.insert(0, r'$Dest'); " +
            "from updream_core import schema; " +
            "d = schema.build_empty_config({'portable_isolated': True}); " +
            "d['settings'] = {'portable_isolated': True, 'setup_done': False, " +
            "'auto_scan_on_start': False, 'prompt_enhancer_cloud': " +
            "{'api_key_env': '', 'keys_file': '', 'keys_name': ''}}; " +
            "json.dump(d, open(r'$Dest\workflows.json', 'w', encoding='utf-8'), " +
            "ensure_ascii=False, indent=2)"
    }
    & $py -c $script
    if ($LASTEXITCODE -ne 0) { throw "生成 workflows.json 失败" }
    # 默认参数链路（端口 → 流水线绑定）随包提供
    $pipeDefault = Join-Path $Dest "pipelines.default.json"
    if (Test-Path $pipeDefault) {
        Copy-Item -LiteralPath $pipeDefault -Destination (Join-Path $dataDir "pipelines.json") -Force
    }
}

Write-Host ""
Write-Host "[OK] 便携包已生成：$Dest" -ForegroundColor Green
Write-Host "下一步：" -ForegroundColor White
Write-Host "  1. 把整个目录复制到目标设备（路径可含中文/空格）；"
Write-Host "  2. 双击 UpComfyUI.exe，无需安装 Python；"
Write-Host "  3. 首次打开在「运行状态」配置 ComfyUI、RunningHub Key 与 LLM；保存 Key 后会自动补齐云端工作流，本地工作流在「工作流」页扫描导入。"
