RTX 超分 / 补帧 修复包
======================

用途
  当 ComfyUI 中缺少 RTX 超分/补帧所需的自定义节点、nvvfx 依赖或工作流时，
  可用本目录中的脚本一键补齐。

目录结构
  custom_nodes\ComfyUI_Nvidia_VFX_Nodes\   RTX 节点包（ComfyUI_Nvidia_VFX_Nodes）
  workflows\upscale_rtx_*.json              3 份 RTX 工作流
  install_rtx.ps1                            PowerShell 修复脚本
  install_rtx.bat                            双击运行入口

使用方法
  1) 双击 install_rtx.bat（默认按本目录位置推导项目根）；
  2) 若 ComfyUI 不在默认位置，可在 PowerShell 中执行：
     powershell -ExecutionPolicy Bypass -File install_rtx.ps1 -ComfyDir "D:\path\ComfyUI_windows_portable"
  3) 修复完成后重启 ComfyUI。

脚本会做三件事
  - 节点包不存在时复制到 ComfyUI\custom_nodes\
  - 检测 python_embeded 是否能 import nvvfx，缺失时安装节点的 requirements.txt
  - 把缺失的 RTX 工作流复制到 ComfyUI\user\default\workflows\

也可以在 Updream 控制台「工作流库 → 其他类别 → RTX 超分 / 补帧 → 修复」中执行同样的检查。
