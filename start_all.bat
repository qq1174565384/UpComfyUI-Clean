@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

echo ==================================================
echo   UPdream 一键启动：ComfyUI + 全部已启用端口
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

REM 便携版 Python 默认不把当前目录加入 sys.path，start_all.py 内部已自行处理
"%PY%" start_all.py %*
if errorlevel 1 pause

echo.
echo 完成。服务已在后台运行，可关闭本窗口。
echo 说明：8010 控制台请用 start_updream_console.bat 单独启动。
pause >nul
