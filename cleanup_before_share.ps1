# 分发前清理脚本（默认只预览，不改任何文件）
# 用法：
#   powershell -ExecutionPolicy Bypass -File .\cleanup_before_share.ps1
#   powershell -ExecutionPolicy Bypass -File .\cleanup_before_share.ps1 -Apply
#   powershell -ExecutionPolicy Bypass -File .\cleanup_before_share.ps1 -Apply -IncludeMedia -IncludeBackups
#   powershell -ExecutionPolicy Bypass -File .\cleanup_before_share.ps1 -Apply -KeepApiKey

param(
    [switch]$Apply,
    [switch]$IncludeMedia,
    [switch]$IncludeBackups,
    [switch]$KeepApiKey
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Root) { $Root = (Get-Location).Path }
Set-Location -LiteralPath $Root

$script:removed = 0
$script:bytes = 0
$script:failed = @()

function Get-SizeMB($path) {
    try {
        if ((Get-Item -LiteralPath $path -Force).PSIsContainer) {
            $s = (Get-ChildItem -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue |
                  Measure-Object -Property Length -Sum).Sum
        } else {
            $s = (Get-Item -LiteralPath $path -Force).Length
        }
        if ($null -eq $s) { return 0 }
        return [math]::Round($s / 1MB, 2)
    } catch { return 0 }
}

function Invoke-Clean($path, $reason) {
    if (-not (Test-Path -LiteralPath $path)) { return }
    $mb = Get-SizeMB $path
    if ($Apply) {
        try {
            Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop
            $script:removed++
            $script:bytes += $mb
            Write-Host ("  [已删除] {0}  ({1} MB)  {2}" -f $path, $mb, $reason) -ForegroundColor Green
        } catch {
            $script:failed += $path
            Write-Host ("  [失败]   {0}  {1}" -f $path, $_.Exception.Message) -ForegroundColor Red
        }
    } else {
        $script:removed++
        $script:bytes += $mb
        Write-Host ("  [将删除] {0}  ({1} MB)  {2}" -f $path, $mb, $reason) -ForegroundColor Yellow
    }
}

Write-Host ""
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host " updream_comfyUI 分发前清理" -ForegroundColor Cyan
Write-Host (" 目录: {0}" -f $Root) -ForegroundColor Cyan
Write-Host (" 模式: {0}" -f $(if ($Apply) { "执行删除" } else { "仅预览（加 -Apply 才会删除）" })) -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host ""

Write-Host "[1/4] 密钥与运行日志" -ForegroundColor White
if (-not $KeepApiKey) {
    Invoke-Clean (Join-Path $Root ".rh_api_key") "真实 RunningHub Key"
} else {
    Write-Host "  [保留] .rh_api_key（-KeepApiKey）" -ForegroundColor DarkYellow
}
Invoke-Clean (Join-Path $Root "proxy_runninghub.log") "含本机用户名路径与任务历史"
Invoke-Clean (Join-Path $Root "logs") "历史控制台日志"
Invoke-Clean (Join-Path $Root "data\logs") "各端口与 ComfyUI 运行日志"
Invoke-Clean (Join-Path $Root "mcp_config.json") "含本机绝对路径与 MCP Key（模板 mcp_config.example.json 保留）"
Invoke-Clean (Join-Path $Root "data\migration_manifest.json") "模型迁移记录（含本机路径）"
Invoke-Clean (Join-Path $Root "data\workflow_scan_state.json") "工作流扫描记录（含本机路径）"
Invoke-Clean (Join-Path $Root "data\workflow_need_api") "待导出 API 的工作流副本（含本机工作流）"
Invoke-Clean (Join-Path $Root "data\workflow_inbox") "工作流收件目录（含本机工作流）"
Invoke-Clean (Join-Path $Root "rules_history") "提示词规则历史（个人）"
Invoke-Clean (Join-Path $Root "_shots") "开发截图"
Invoke-Clean (Join-Path $Root "backups") "手动/历史备份"

Write-Host ""
Write-Host "[2/4] 提示词缓存与临时文件" -ForegroundColor White
Invoke-Clean (Join-Path $Root "prompt_cache.json") "含真实提示词缓存"
Invoke-Clean (Join-Path $Root "workflows.json.lock") "空锁文件"
Invoke-Clean (Join-Path $Root "smoke_report.json") "冒烟测试产物"
Invoke-Clean (Join-Path $Root "__pycache__") "Python 编译缓存"
Invoke-Clean (Join-Path $Root "tools\__pycache__") "Python 编译缓存"
Invoke-Clean (Join-Path $Root "updream_admin\__pycache__") "Python 编译缓存"
Invoke-Clean (Join-Path $Root "updream_core\__pycache__") "Python 编译缓存"
Invoke-Clean (Join-Path $Root "data\config_backups") "历史配置备份（含本机配置）"
Invoke-Clean (Join-Path $Root "data\template_backups") "历史模板备份"
Invoke-Clean (Join-Path $Root "cloud_export\imported_ids.json") "作者账号的工作流 ID，对方不可用"

if ($IncludeBackups) {
    Write-Host ""
    Write-Host "[3/4] 可选：旧节点备份" -ForegroundColor White
    Invoke-Clean (Join-Path $Root "backup_custom_nodes") "旧自定义节点备份（-IncludeBackups）"
} else {
    Write-Host ""
    Write-Host "[3/4] 可选：旧节点备份（未启用，加 -IncludeBackups 可清理）" -ForegroundColor DarkGray
}

if ($IncludeMedia) {
    Write-Host ""
    Write-Host "[4/4] 可选：参考素材与成片" -ForegroundColor White
    $comfy = Join-Path $Root "ComfyUI_windows_portable\ComfyUI"
    foreach ($sub in @("input", "output")) {
        $p = Join-Path $comfy $sub
        if (Test-Path -LiteralPath $p) {
            Get-ChildItem -LiteralPath $p -Force -ErrorAction SilentlyContinue | ForEach-Object {
                Invoke-Clean $_.FullName ("{0} 目录内的素材/成片（-IncludeMedia）" -f $sub)
            }
        }
    }
    Write-Host "  注意：删除 output 后，UPdream 里引用这些成片的链接会失效。" -ForegroundColor DarkYellow
} else {
    Write-Host ""
    Write-Host "[4/4] 可选：参考素材与成片（未启用，加 -IncludeMedia 可清理）" -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "--------------------------------------------------" -ForegroundColor Cyan
Write-Host (" 汇总: {0} 项, 约 {1} MB" -f $script:removed, [math]::Round($script:bytes, 2)) -ForegroundColor Cyan
if ($script:failed.Count -gt 0) {
    Write-Host " 失败项（可能有进程占用，关闭代理/ComfyUI 后重试）：" -ForegroundColor Red
    $script:failed | ForEach-Object { Write-Host ("   - {0}" -f $_) -ForegroundColor Red }
}

Write-Host ""
Write-Host "剩余风险扫描（只读，不会打印密钥内容）：" -ForegroundColor White
$patterns = @(
    @{ Name = "sk- Key"; Regex = "sk-[A-Za-z0-9\-_]{10,}" },
    @{ Name = "Bearer 长串"; Regex = "Bearer\s+[A-Za-z0-9\-_.]{16,}" },
    @{ Name = "用户目录路径"; Regex = 'C:\\Users\\[^\\\s"'']+' }
)
$scanFiles = Get-ChildItem -LiteralPath $Root -File -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Extension -in @(".py", ".json", ".bat", ".md", ".txt", ".ps1", ".log", ".cmd") }
$hit = $false
foreach ($f in $scanFiles) {
    foreach ($p in $patterns) {
        if (Select-String -LiteralPath $f.FullName -Pattern $p.Regex -Quiet -ErrorAction SilentlyContinue) {
            Write-Host ("  [提醒] {0} 命中 {1}" -f $f.Name, $p.Name) -ForegroundColor DarkYellow
            $hit = $true
        }
    }
}
if (-not $hit) { Write-Host "  未发现明显密钥或用户路径残留" -ForegroundColor Green }

Write-Host ""
Write-Host "分发后对方还需要做：" -ForegroundColor White
Write-Host "  1. 在 UPdream 填对方自己的 RunningHub Key（工作流已公开，无需重新导入）" -ForegroundColor Gray
Write-Host "  2. 首次启动后访问 http://127.0.0.1:8010/ 查看运行状态，或 python smoke_test.py 自检" -ForegroundColor Gray
Write-Host "  若云端提示工作流不存在或无权限，再把公开工作流复制到对方账号并回填 ID。" -ForegroundColor DarkGray
Write-Host ""
if (-not $Apply) {
    Write-Host "当前是预览模式，未删除任何文件。确认无误后加 -Apply 执行。" -ForegroundColor Yellow
}
