"""RTX 超分/补帧本地修复：检查节点、nvvfx 依赖与 RTX 工作流，并维护 ComfyUI 外的修复包。"""

import os
import shutil
import subprocess

from . import paths

NODE_NAME = "ComfyUI_Nvidia_VFX_Nodes"
RTX_WORKFLOWS = (
    "upscale_rtx_sr.json",
    "upscale_rtx_interp.json",
    "upscale_rtx_sr_interp.json",
)
PACKAGE_DIR = os.path.join(paths.BASE_DIR, "repair", "rtx_upscale")
SOURCE_WORKFLOW_DIR = os.path.join(paths.BASE_DIR, "cloud_export", "upscale")

INSTALL_PS1 = r"""param([string]$ComfyDir = "")
$ErrorActionPreference = "Stop"
$package = $PSScriptRoot
if (-not $ComfyDir) {
    # repair\rtx_upscale -> project root
    $projectRoot = Split-Path (Split-Path $package -Parent) -Parent
    $ComfyDir = Join-Path $projectRoot "ComfyUI_windows_portable"
}
$comfyRoot = Join-Path $ComfyDir "ComfyUI"
if (-not (Test-Path $comfyRoot)) { throw "ComfyUI folder not found: $comfyRoot" }
$python = Join-Path $ComfyDir "python_embeded\python.exe"

$nodeSrc = Join-Path $package "custom_nodes\ComfyUI_Nvidia_VFX_Nodes"
$nodeDst = Join-Path $comfyRoot "custom_nodes\ComfyUI_Nvidia_VFX_Nodes"
if (-not (Test-Path $nodeDst)) {
    Copy-Item $nodeSrc $nodeDst -Recurse -Force
    Write-Host "[OK] node package deployed: $nodeDst"
} else {
    Write-Host "[SKIP] node package exists: $nodeDst"
}

& $python -c "import nvvfx"
if ($LASTEXITCODE -ne 0) {
    $req = Join-Path $nodeDst "requirements.txt"
    Write-Host "[..] installing dependencies: $req"
    & $python -m pip install -r $req
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
} else {
    Write-Host "[SKIP] nvvfx is importable"
}

$wfDst = Join-Path $comfyRoot "user\default\workflows"
New-Item -ItemType Directory -Force -Path $wfDst | Out-Null
Get-ChildItem (Join-Path $package "workflows\*.json") | ForEach-Object {
    $target = Join-Path $wfDst $_.Name
    if (-not (Test-Path $target)) {
        Copy-Item $_.FullName $target -Force
        Write-Host "[OK] workflow deployed: $($_.Name)"
    } else {
        Write-Host "[SKIP] workflow exists: $($_.Name)"
    }
}
Write-Host "RTX repair finished."
"""

INSTALL_BAT = r"""@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_rtx.ps1" %*
pause
"""

README = """RTX 超分 / 补帧 修复包
======================

用途
  当 ComfyUI 中缺少 RTX 超分/补帧所需的自定义节点、nvvfx 依赖或工作流时，
  可用本目录中的脚本一键补齐。

目录结构
  custom_nodes\\ComfyUI_Nvidia_VFX_Nodes\\   RTX 节点包（ComfyUI_Nvidia_VFX_Nodes）
  workflows\\upscale_rtx_*.json              3 份 RTX 工作流
  install_rtx.ps1                            PowerShell 修复脚本
  install_rtx.bat                            双击运行入口

使用方法
  1) 双击 install_rtx.bat（默认按本目录位置推导项目根）；
  2) 若 ComfyUI 不在默认位置，可在 PowerShell 中执行：
     powershell -ExecutionPolicy Bypass -File install_rtx.ps1 -ComfyDir "D:\\path\\ComfyUI_windows_portable"
  3) 修复完成后重启 ComfyUI。

脚本会做三件事
  - 节点包不存在时复制到 ComfyUI\\custom_nodes\\
  - 检测 python_embeded 是否能 import nvvfx，缺失时安装节点的 requirements.txt
  - 把缺失的 RTX 工作流复制到 ComfyUI\\user\\default\\workflows\\

也可以在 Updream 控制台「工作流库 → 其他类别 → RTX 超分 / 补帧 → 修复」中执行同样的检查。
"""


def _comfy_paths(data):
    comfy = ((data or {}).get("base") or {}).get("comfyui") or {}
    portable = paths.resolve(comfy.get("dir") or "ComfyUI_windows_portable")
    root = os.path.join(portable, "ComfyUI")
    return {
        "portable": portable,
        "root": root,
        "python": os.path.join(portable, "python_embeded", "python.exe"),
        "custom_nodes": os.path.join(root, "custom_nodes"),
        "workflows": os.path.join(root, "user", "default", "workflows"),
    }


def _package_node_dir():
    return os.path.join(PACKAGE_DIR, "custom_nodes", NODE_NAME)


def _package_workflow_dir():
    return os.path.join(PACKAGE_DIR, "workflows")


def _write_text(path, content, newline="\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline=newline) as f:
        f.write(content)


def ensure_package(data):
    """确保 repair/rtx_upscale 修复包齐全，返回 (ok, detail)。"""
    comfy = _comfy_paths(data)
    installed_node = os.path.join(comfy["custom_nodes"], NODE_NAME)
    package_node = _package_node_dir()

    if not os.path.isdir(package_node) and os.path.isdir(installed_node):
        shutil.copytree(installed_node, package_node,
                        ignore=shutil.ignore_patterns("__pycache__", ".git"))
    if not os.path.isdir(package_node):
        return False, "修复包缺少节点目录，且本地 ComfyUI 未安装 %s" % NODE_NAME

    package_wf = _package_workflow_dir()
    os.makedirs(package_wf, exist_ok=True)
    missing_src = []
    for name in RTX_WORKFLOWS:
        target = os.path.join(package_wf, name)
        if os.path.exists(target):
            continue
        source = os.path.join(SOURCE_WORKFLOW_DIR, name)
        if os.path.exists(source):
            shutil.copy2(source, target)
        else:
            missing_src.append(name)
    if missing_src:
        return False, "修复包缺少工作流文件，且 cloud_export\\upscale 中找不到：%s" % "、".join(missing_src)

    _write_text(os.path.join(PACKAGE_DIR, "install_rtx.ps1"), INSTALL_PS1)
    _write_text(os.path.join(PACKAGE_DIR, "install_rtx.bat"), INSTALL_BAT, newline="\r\n")
    _write_text(os.path.join(PACKAGE_DIR, "README.txt"), README)
    return True, PACKAGE_DIR


def _run(cmd, timeout):
    creationflags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=timeout, creationflags=creationflags)
        out = proc.stdout.decode("utf-8", "replace").strip()
        return proc.returncode, out
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, str(exc)


def _step(key, label, status, detail):
    return {"key": key, "label": label, "status": status, "detail": detail}


def repair(data):
    steps = []
    comfy = _comfy_paths(data)
    root = comfy["root"]
    package = PACKAGE_DIR

    if not os.path.isdir(root):
        steps.append(_step("comfyui", "ComfyUI 目录", "error",
                           "未找到 ComfyUI：%s（可在设置页检查底座目录）" % comfy["portable"]))
        return {"ok": False, "steps": steps, "package": package, "comfyui": root}
    steps.append(_step("comfyui", "ComfyUI 目录", "ok", root))

    ok, detail = ensure_package(data)
    if not ok:
        steps.append(_step("package", "修复包", "error", detail))
        return {"ok": False, "steps": steps, "package": package, "comfyui": root}
    steps.append(_step("package", "修复包", "ok", detail))

    node_target = os.path.join(comfy["custom_nodes"], NODE_NAME)
    node_source = _package_node_dir()
    if os.path.exists(os.path.join(node_target, "__init__.py")):
        steps.append(_step("node", "RTX 节点", "ok", "已安装：%s" % node_target))
    elif os.path.isdir(node_source):
        try:
            shutil.copytree(node_source, node_target,
                            ignore=shutil.ignore_patterns("__pycache__", ".git"))
            steps.append(_step("node", "RTX 节点", "deployed", "已从修复包部署：%s" % node_target))
        except OSError as exc:
            steps.append(_step("node", "RTX 节点", "error", "部署失败：%s" % exc))
    else:
        steps.append(_step("node", "RTX 节点", "error", "修复包缺少节点目录：%s" % node_source))

    python = comfy["python"]
    code, out = _run([python, "-c", "import nvvfx"], 60)
    if code == 0:
        steps.append(_step("nvvfx", "nvvfx 依赖", "ok", "已安装（python_embeded 可导入）"))
    else:
        req = os.path.join(node_target, "requirements.txt")
        if not os.path.exists(req):
            req = os.path.join(node_source, "requirements.txt")
        if not os.path.exists(req):
            steps.append(_step("nvvfx", "nvvfx 依赖", "error",
                               "未安装且找不到 requirements.txt：%s" % out[-200:]))
        else:
            code2, out2 = _run([python, "-m", "pip", "install", "-r", req], 300)
            code3, _ = _run([python, "-c", "import nvvfx"], 60)
            if code2 == 0 and code3 == 0:
                steps.append(_step("nvvfx", "nvvfx 依赖", "installed", "已安装 nvidia-vfx"))
            else:
                steps.append(_step("nvvfx", "nvvfx 依赖", "error",
                                   "安装失败：%s" % (out2[-300:] or "pip 返回码 %s" % code2)))

    wf_target_dir = comfy["workflows"]
    os.makedirs(wf_target_dir, exist_ok=True)
    deployed = []
    kept = []
    failed = []
    for name in RTX_WORKFLOWS:
        target = os.path.join(wf_target_dir, name)
        if os.path.exists(target):
            kept.append(name)
            continue
        source = os.path.join(_package_workflow_dir(), name)
        try:
            shutil.copy2(source, target)
            deployed.append(name)
        except OSError as exc:
            failed.append("%s（%s）" % (name, exc))
    if failed:
        steps.append(_step("workflows", "RTX 工作流", "error",
                           "复制失败：%s" % "；".join(failed)))
    elif deployed:
        steps.append(_step("workflows", "RTX 工作流", "deployed",
                           "已部署 %d 份：%s；已存在 %d 份" % (
                               len(deployed), "、".join(deployed), len(kept))))
    else:
        steps.append(_step("workflows", "RTX 工作流", "ok",
                           "已全部存在：%s" % "、".join(kept)))

    ok = all(step["status"] != "error" for step in steps)
    return {"ok": ok, "steps": steps, "package": package, "comfyui": root}
