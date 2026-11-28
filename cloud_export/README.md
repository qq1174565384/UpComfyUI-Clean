# 云端部署包（RunningHub）

本目录由本地 `proxy_runninghub.py` / `workflows.json` 导出，用于把 8006 本地的全部视频能力同步到 8000 云端：

- 5 种视频模式（standard / ultrafast4v80 / pika_ref2va / pika_ref2va_user_mp / pika_taomate）
- 手动 megapixels + 忽略 updream 分辨率
- 两阶段超分（生成完成 → 超分 → 返回超分片）：RTX（3 种开关组合）/ SeedVR2 / RelayVSR

## 目录

```
cloud_export/
├── video/                       # 5 份 ComfyUI API 格式工作流（节点号与本地一致）
│   ├── video_standard_h3.json
│   ├── video_ultrafast4v80.json
│   ├── video_pika_ref2va.json
│   ├── video_pika_user_mp.json
│   └── video_pika_taomate_720p.json
├── ui/                          # 已有的 UI 格式（导入 RunningHub 时优先用这些）
│   ├── video_pika_ref2va_ui.json
│   ├── video_ultrafast4v80_9img_ui.json
│   └── video_ultrafast4v80_lightning_ui.json
├── upscale/                    # 5 份独立超分工作流（工作流 API 用）
│   ├── upscale_rtx_sr.json         # 只超分
│   ├── upscale_rtx_interp.json     # 只补帧
│   ├── upscale_rtx_sr_interp.json  # 先超分后补帧
│   ├── upscale_seedvr2.json
│   └── upscale_relayvsr.json
├── mapping.json                # 每份工作流的节点/字段/参考槽位/超分覆盖字段
├── dependencies.md             # 扫描出的 class_type 与模型文件
└── README.md
```

> 视频 JSON 是 API 格式，节点号与 `mapping.json` 完全对应；RunningHub 控制台导入时若只接受 UI 格式，优先用 `ui/` 里的文件，标准版与 TaoMate 版可按 API 图在控制台重存后再导出 UI 格式。

## 一、部署视频工作流

1. 在 RunningHub 新建 5 个工作流并导入对应 JSON。
2. 建议建成 **AI App**（可选输入），因为它能优雅处理“参考图少于 9 张 / 音频少于 3 个”的情况；工作流 API 不能删除节点，未使用的 LoadImage 仍会参与推理。
3. AI App 至少暴露这些输入（节点号见 `mapping.json`）：
   - prompt（standard 230 / pika、taomate 138 / ultrafast 5708）
   - aspect_ratio + megapixels（standard 115 / pika、user_mp 115 / taomate 880+881 / ultrafast 5707）
   - duration（standard 230.length / pika、taomate 132 / ultrafast 5709）
   - seed（standard 129 / pika、taomate 129 / ultrafast 5474）
   - 参考图 9 槽、参考音频 3 槽
4. 把得到的 ID 填入 `workflows.json`：

| 模式 | 条目 id | 现在填的 ID |
| --- | --- | --- |
| standard | `runninghub_speed_h3_v2` | 已有 AI App `2105487268197781505`（其节点号是 250/225/200，与导出的标准图不同；保持现状即可） |
| ultrafast4v80 | `runninghub_h3_ultrafast4v80` | 已有 AI App `2124734550730428418`（图内已含 RTX 2×，已标 `skip_upscale`） |
| pika_ref2va | `runninghub_pika_h3_flex_ref2va` | 已有 AI App `2125271870407790594` |
| pika_ref2va_user_mp | `runninghub_pika_ref2va_user_mp` | 复用上面的 Pika App（手动 MP 走同一套节点） |
| pika_taomate | `runninghub_pika_taomate` | `REPLACE_WITH_RUNNINGHUB_TAOMATE_APP_ID` 待替换 |

## 二、部署超分工作流

1. 把 `upscale/*.json` 导入 RunningHub，建成 **工作流 API**（不需要 AI App；每次只换 LoadVideo 文件和参数）。
2. 把 5 个 ID 填入 `workflows.json` 的 `settings.cloud_upscale.workflow_ids`：

```json
"cloud_upscale": {
  "instance_type": "default",
  "endpoint_type": "workflow",
  "workflow_ids": {
    "rtx_sr": "",
    "rtx_interp": "",
    "rtx_sr_interp": "",
    "seedvr2": "",
    "relayvsr": ""
  }
}
```

3. 代理提交超分时只覆盖这些字段（与 `mapping.json` 的 `upscale.*.node_fields` 一致）：
   - LoadVideo：节点 `1` 的 `file`
   - RTX：节点 `3`（SR）/ `70`（补帧）的参数
   - SeedVR2：节点 `6`/`5` 的模型、`3` 预放大、`12` 切片、`11` 色彩对齐
   - RelayVSR：节点 `3`/`4` 的模型、`7` 的 detail

> 7B / 4× 变体需要额外权重：`seedvr2_7b_fp8_e4m3fn.safetensors`、`relayvsr_x4_int8_convrot.safetensors`、`relayvsr_flash_vae_x4_fp32.safetensors`，未安装时选到对应档位会失败。

## 三、设置如何关联

`workflows.json` 的 `settings.output_policy` 由 8000 / 8006 共用：

- `video_mode`：视频模式（两端一起切换）
- `user_megapixels` + `ignore_resolution`：手动 MP 与忽略 updream 分辨率
- `upscale` + `upscale_params`：超分方案与全部可调参数
- `default_duration` / `default_ratio`：请求未带时长/比例时的默认值

执行层配置各自独立：`comfyui_url/host/port/dir`（本地）、`runninghub_url`、各条目 `workflow_id/instance_type/endpoint_type`（云端）。

写设置时使用跨进程文件锁 + 读改写，两个端口同时保存不会互相覆盖。前提：8000 与 8006 必须共用同一份 `workflows.json`（同一台机器）；如果云端代理跑在另一台机器，需要自行同步该文件，锁不跨机器生效。

## 四、两阶段超分流程

```
UPdream → 8000 → RunningHub 生成任务(taskA)
                      ↓ 轮询 SUCCESS
              取 taskA 视频 URL → 下载并上传到 RunningHub 媒体库
                      ↓
              提交超分工作流(taskB, 只换 LoadVideo + 参数)
                      ↓ 轮询
              成功 → 返回超分片 URL；失败 → 回退返回 taskA 原片
```

状态保存在代理内存 `_cloud_jobs` 中（按原始 taskA 关联）。代理重启后不保留阶段二关联，但会安全地只返回原片；不会重复扣费。

## 五、已知限制 / 风险

1. **未使用参考槽位**：工作流 API 无法删节点。少于 9 图/3 音频时，未使用槽位仍会读默认文件或占位图。→ 优先用 AI App；或按常用参考图数量各存一份固定图。
2. **云端自有超分**：ultrafast4v80 图内已有 RTX 2×，已用 `skip_upscale` 避免二次超分；若你换成不带 RTX 的版本，请去掉该标记。
3. **节点/模型可用性**：`dependencies.md` 里的自定义节点与权重必须在 RunningHub 端存在；RTX VFX、SeedVR2、RelayVSR 尤其需要确认。
4. **耗时/超时**：超分（尤其 SeedVR2 7B、RelayVSR 4×、长视频切片）可能超过 updream 的轮询耐心；代理会持续返回 running，但客户端可能先超时。建议先跑短视频验证。
5. **额度**：一次请求最多消耗两次任务（生成 + 超分），并发时按 RunningHub 账户额度与队列限流计算；实例类型（default/plus/ultra）仍按条目单独配置。
6. **分辨率语义**：云端按 updream 的 480P/720P/1080P 选择 megapixels；`ignore_resolution` 只对 user megapixels 模式生效，和本地一致。
7. **手动 MP**：云端 AI App 必须把 megapixels 暴露成可覆盖输入；若控制台把该字段锁死，手动 MP 不会生效（日志里能看到实际提交值）。
8. **提示词缓存/seed**：8000 与 8006 共用缓存文件；命中缓存会复用同一 seed，清空后重新随机。
