@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

echo ==================================================
echo   编译 UpComfyUI.exe 启动器（只需 Windows 自带 .NET）
echo ==================================================

set "CSC=C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" set "CSC=C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if not exist "%CSC%" (
    echo [ERROR] 未找到 .NET Framework 编译器 csc.exe
    echo 请确认系统已安装 .NET Framework 4.x
    pause
    exit /b 1
)

set "ICON=%~dp0updream_admin\static\favicon-portal.ico"
"%CSC%" /nologo /codepage:65001 /target:winexe /out:"UpComfyUI.exe" ^
    /win32icon:"%ICON%" ^
    /r:System.Windows.Forms.dll /r:System.Drawing.dll ^
    "launcher\UPdreamLauncher.cs"
if errorlevel 1 (
    echo.
    echo [ERROR] 编译失败
    pause
    exit /b 1
)

echo.
echo [OK] 已生成 UpComfyUI.exe
echo 双击它即可启动全部服务并打开 http://127.0.0.1:8010/
echo 建议：右键 UpComfyUI.exe - 发送到 - 桌面快捷方式
pause