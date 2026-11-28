@echo off
chcp 936 >nul
setlocal EnableExtensions
cd /d "%~dp0"

set "PSFILE=%~dp0cleanup_before_share.ps1"
if not exist "%PSFILE%" (
    echo [错误] 未找到 cleanup_before_share.ps1，请与 bat 放在同一目录。
    pause
    exit /b 1
)

echo.
echo ==================================================
echo  updream_comfyUI 分发前清理
echo  目录: %cd%
echo ==================================================
echo.
echo   1. 仅预览（不删除任何文件）
echo   2. 执行清理（保留 input/output 与旧节点备份）
echo   3. 执行清理 + 清空 ComfyUI input/output + 删除旧节点备份
echo   4. 退出
echo.
set /p SEL=请输入 1-4 后回车: 

if "%SEL%"=="1" goto preview
if "%SEL%"=="2" goto confirm
if "%SEL%"=="3" goto confirm_all
if "%SEL%"=="4" exit /b 0
echo 输入无效，退出。
pause
exit /b 1

:preview
powershell -NoProfile -ExecutionPolicy Bypass -File "%PSFILE%"
echo.
pause
exit /b 0

:confirm_all
set "EXTRA=-IncludeMedia -IncludeBackups"
goto confirm

:confirm
echo.
echo 提示：正在运行的代理/ComfyUI 可能占用日志文件，建议先关闭控制台、ComfyUI 和所有端口。
set /p OK=确认删除？输入 YES 继续: 
if /i not "%OK%"=="YES" (
    echo 已取消。
    pause
    exit /b 0
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%PSFILE%" -Apply %EXTRA%
echo.
pause
exit /b 0
