param([string]$ComfyDir = "")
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
