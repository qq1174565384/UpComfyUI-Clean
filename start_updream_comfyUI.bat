@echo off
chcp 65001 >nul
setlocal EnableExtensions
for %%I in ("%~dp0.") do set "SCRIPT_DIR=%%~fsI"
if "%SCRIPT_DIR:~-1%"=="." set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"
cd /d "%SCRIPT_DIR%"

echo ==================================================
echo   UpComfyUI 启动：ComfyUI + 全部已启用端口
echo   兼容入口，实际调用 start_all.py（与新架构一致）
echo ==================================================

echo.
echo [1/3] 关闭旧的代理 / ComfyUI 进程 ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'cmd.exe' -and ($_.CommandLine -like '*proxy_runninghub.py*' -or $_.CommandLine -like '*run_nvidia_gpu.bat*') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1

echo [2/3] 解析 Python ...
set "PY=runtime\python\python.exe"
if not exist "%PY%" set "PY=ComfyUI_windows_portable\python_embeded\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] 未找到 Python，请确认 ComfyUI_windows_portable\python_embeded 存在
    pause
    exit /b 1
)

echo [3/3] 启动 ComfyUI 与全部已启用端口 ...
REM 端口列表来自 workflows.json，start_all.py 内部已处理好 sys.path
"%PY%" start_all.py
if errorlevel 1 pause

echo.
echo 完成。服务已在后台运行；日志在 data\logs，可关闭本窗口。
echo 8010 控制台请用 start_updream_console.bat 单独启动。
pause >nul