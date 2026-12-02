# UpComfyUI Clean 发布流程

适用仓库：`qq1174565384/UpComfyUI-Clean`
下载页：`docs/`（GitHub Pages，`main` / `/docs`）

## 1. 构建 clean 包

```powershell
cd F:\bailocat\software\updream\updream_comfyUI

powershell -NoProfile -ExecutionPolicy Bypass -File .\make_portable.ps1 `
  -Clean -Dest "F:\manju\updream\UpComfyUI\UpComfyUI_Clean_v0.1.9"
```

把版本号替换成本次发布版本，例如 `v0.1.9`。

## 2. 发布前校验

```powershell
$d = "F:\manju\updream\UpComfyUI\UpComfyUI_Clean_v0.1.9"

# 应为 0 端口 / 0 工作流
$c = Get-Content "$d\workflows.json" -Raw | ConvertFrom-Json
"workflows=$($c.workflows.Count) ports=$($c.ports.Count)"

# data 只应保留内置契约
Get-ChildItem "$d\data" -Recurse -File | Select-Object FullName

# 确认没有个人数据 / 密钥 / 临时文件
foreach ($p in '.rh_api_key','mcp_config.json','prompt_cache.json',
  'p2p_registry','p2p_registry_deno','tools\cloudflared.exe','封面优化',
  'rules_history','backups') {
  if (Test-Path (Join-Path $d $p)) { "FOUND: $p" }
}
```

再确认：

- `UpComfyUI.exe` 是本次重新编译的版本
- `workflows/` 只有内置提示词工作流
- 没有日志、`__pycache__`、锁文件、测试截图

## 3. 同步 clean 仓库

```powershell
$src = "F:\manju\updream\UpComfyUI\UpComfyUI_Clean_v0.1.9"
$dst = "F:\manju\updream\UpComfyUI\UpComfyUI-Clean"

robocopy $src $dst /MIR /NFL /NDL /NJH /NJS /R:2 /W:2 `
  /XD "$dst\.git" "$src\runtime" "$dst\dist"

Copy-Item "${src}.zip" "$dst\dist\UpComfyUI_Clean_v0.1.9.zip" -Force
Remove-Item "$dst\dist\UpComfyUI_Clean_v0.1.8.zip" -Force -ErrorAction SilentlyContinue

cd $dst
git status --short
git add -A
git commit -m "chore: 发布 UpComfyUI Clean v0.1.9"
git push origin main
```

## 4. 生成压缩包与校验值

```powershell
$src = "F:\manju\updream\UpComfyUI\UpComfyUI_Clean_v0.1.9"
$zip = "${src}.zip"
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory(
  $src, $zip,
  [System.IO.Compression.CompressionLevel]::Optimal, $true)

Get-Item $zip | Select-Object Length, LastWriteTime
Get-FileHash $zip -Algorithm SHA256 | Format-List
```

## 5. 创建 GitHub Release

1. 打开仓库 **Releases → Draft a new release**
2. Tag：`v0.1.9`，Target：`main`
3. Title：`UpComfyUI Clean v0.1.9`
4. 上传 `UpComfyUI_Clean_v0.1.9.zip`
5. 填写更新说明并 Publish

更新说明模板：

```markdown
## 更新
- 共享算力：...
- 参考图：...
- 托盘：...

## 安装
- Windows 10/11 x64
- 解压后运行 `UpComfyUI.exe`
- 控制台：http://127.0.0.1:8010

## 校验
SHA256: `<粘贴 Get-FileHash 结果>`
```

## 6. 发布后验证

- `https://github.com/qq1174565384/UpComfyUI-Clean/releases/latest` 指向新版本
- `https://qq1174565384.github.io/UpComfyUI-Clean/` 能打开
- 页面上的下载按钮自动指向最新 ZIP（页面通过 GitHub API 读取 latest release）
- 下载后的 SHA256 与 Release 说明一致
- 解压后首次启动、控制台、共享算力开关正常

## 7. GitHub Pages 一次性设置

仓库 **Settings → Pages**：

- Source：`Deploy from a branch`
- Branch：`main`
- Folder：`/docs`
- Save

之后每次改 `docs/` 并 push 即可自动更新，通常 1 分钟内生效。

## 8. 回滚

- 保留上一个版本的 Release 和 ZIP，不要删除
- 新版本有问题时，优先发布修复补丁（如 v0.1.10）
- 页面始终读取 latest release；如果必须回退，可在 GitHub 上把旧版本重新设为 latest（或临时修改页面下载链接）

## 注意

- 不要把 ZIP 提交到 `docs/`；安装包统一放 Releases
- 页面是纯静态的，不要写入密钥、内网地址或用户路径
- GitHub API 未认证请求有频率限制，页面已做失败回退到 Releases 页面
