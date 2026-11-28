@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

echo ==================================================
echo   UpComfyUI Gateway Console  (port 8010)
echo ==================================================

set "PY=runtime\python\python.exe"
if not exist "%PY%" set "PY=ComfyUI_windows_portable\python_embeded\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] 未找到 Python，请确认 ComfyUI_windows_portable\python_embeded 存在
    pause
    exit /b 1
)

"%PY%" admin_server.py --port 8010 --open
if errorlevel 1 pause
