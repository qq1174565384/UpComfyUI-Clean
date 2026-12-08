# 工作流库目录

- `library/comfyui/`：ComfyUI API 工作流（端口默认工作流与其变体）
- `library/postprocess/`：端口超分/插帧后处理工作流
- 未绑定端口、未引用的历史工作流统一归档在 `backups/workflows_orphan/<时间>/`，不放在库目录里。
- 新增工作流请按后端放入对应目录，并在 `workflows.json` 里写相对路径。
