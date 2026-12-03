# UpComfyUI Clean v0.1.9

## 2026-12-03 重建（仍为 v0.1.9）

- 控制台新增一键更新：右上角检测 GitHub 新版本，确认后增量更新代码并自动重启，保留 `workflows.json`、端口、工作流与 `data` 配置
- 左上角软件图标旁显示当前版本号（读取 `upcomfyui_version.json`）
- 修复端口管理表格端口列过窄、类型标签被模型下拉框遮挡的问题
- 重新出包：Clean 纯净版 19.56 MB；Full 整合包 3.89 GB（含 ComfyUI 运行时，**不含模型权重**，已有模型可直接复用）

## 更新

- 共享算力参考图：单张上限提升到 40MB，单任务最多 9 张、总量 240MB；下载失败不再静默，任务历史会显示具体原因
- 共享算力入口：多台机器择优提交，直连优先，失败自动改走 relay 中转；全部失败才回退本机生成
- 模拟节点会标记为 `sim` 并从真实任务中排除，避免误发给测试节点
- 固定 RTX 超分 + 插帧默认开启（720p / 48fps）
- 托盘菜单新增「开启共享算力 / 关闭共享算力」
- 新增 GitHub Pages 下载页与 clean 发布流程

## 安装

- Windows 10/11 x64
- 解压后运行 `UpComfyUI.exe`
- 控制台：http://127.0.0.1:8010
- 免安装，自带 Python 运行时；Clean 不含 ComfyUI，Full 含 ComfyUI 运行时但不含模型

## 校验

- Clean `UpComfyUI_Clean_v0.1.9.zip`（19.56 MB）
  SHA256: `A43A1874F37F7068DBDB4D416CEF8EAE43DC2398B98A50D36A1B97975EA770AF`
- Full `UpComfyUI_Full_v0.1.9_NoModels_20261203.zip`（3.89 GB，不含模型）
  SHA256: `EEFC06C8309E67C24727AFF0B599329DAD6CF610CA41F3934C7A485D68EDBD39`

