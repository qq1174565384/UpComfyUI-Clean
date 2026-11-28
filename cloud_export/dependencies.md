# 云端依赖清单（由本地工作流自动扫描生成）

## 自定义节点 / class_type

- `BasicGuider`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `BasicScheduler`  ← video_standard_h3.json, video_ultrafast4v80.json
- `CLIPLoader`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `ComfyMathExpression`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_ultrafast4v80.json
- `CreateVideo`  ← upscale_relayvsr.json, upscale_rtx_interp.json, upscale_rtx_sr.json, upscale_rtx_sr_interp.json, upscale_seedvr2.json, video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `EasyCache`  ← video_standard_h3.json
- `GetVideoComponents`  ← upscale_relayvsr.json, upscale_rtx_interp.json, upscale_rtx_sr.json, upscale_rtx_sr_interp.json, upscale_seedvr2.json
- `ImageScale`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_standard_h3.json, video_ultrafast4v80.json
- `ImageScaleBy`  ← upscale_seedvr2.json
- `KSampler`  ← upscale_relayvsr.json, upscale_seedvr2.json
- `KSamplerSelect`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `LoadAudio`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `LoadImage`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `LoadVideo`  ← upscale_relayvsr.json, upscale_rtx_interp.json, upscale_rtx_sr.json, upscale_rtx_sr_interp.json, upscale_seedvr2.json
- `LoraLoaderModelOnly`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json
- `ManualSigmas`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json
- `MiniMaxH3LearnedLatentUpscaleT8Advanced`  ← video_pika_taomate_720p.json
- `MiniMaxH3ReferenceToVideo`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `MiniMaxH3SigmaShift`  ← video_ultrafast4v80.json
- `ModelAttentionBackend`  ← video_ultrafast4v80.json
- `ModelPreviewOverrideKJ`  ← video_ultrafast4v80.json
- `PrimitiveFloat`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_ultrafast4v80.json
- `PrimitiveStringMultiline`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_ultrafast4v80.json
- `RTXVideoFrameGeneration`  ← upscale_rtx_interp.json, upscale_rtx_sr_interp.json
- `RTXVideoSuperResolution`  ← upscale_rtx_sr.json, upscale_rtx_sr_interp.json
- `RandomNoise`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `RelayVSRConditioning`  ← upscale_relayvsr.json
- `ResolutionSelector`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `SamplerCustomAdvanced`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `SaveVideo`  ← upscale_relayvsr.json, upscale_rtx_interp.json, upscale_rtx_sr.json, upscale_rtx_sr_interp.json, upscale_seedvr2.json, video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `SeedVR2Conditioning`  ← upscale_seedvr2.json
- `SeedVR2PostProcessing`  ← upscale_seedvr2.json
- `SeedVR2Preprocess`  ← upscale_seedvr2.json
- `SeedVR2TemporalChunk`  ← upscale_seedvr2.json
- `SeedVR2TemporalMerge`  ← upscale_seedvr2.json
- `SpectrumApplyMiniMaxH3`  ← video_ultrafast4v80.json
- `UNETLoader`  ← upscale_relayvsr.json, upscale_seedvr2.json, video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `VAEDecode`  ← upscale_seedvr2.json, video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `VAEDecodeAudio`  ← video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `VAEEncode`  ← upscale_seedvr2.json
- `VAELoader`  ← upscale_relayvsr.json, upscale_seedvr2.json, video_pika_ref2va.json, video_pika_taomate_720p.json, video_pika_user_mp.json, video_standard_h3.json, video_ultrafast4v80.json
- `VSRDecode`  ← upscale_relayvsr.json

## 模型文件（按 ComfyUI models 子目录归类）

### models/diffusion_models
- `DasiwaMinimaxH3_dasiwaHybrid4turboV1.safetensors`
- `minimax_h3_fl2va_pruned_int8_convrot.safetensors`
- `minimax_h3_ref2va_pruned_int8_convrot.safetensors`
- `relayvsr_x2_lightx2v_int8_convrot.safetensors`
- `seedvr2_3b_int8_convrot.safetensors`

### models/loras
- `minimax_h3_taomate_fl2va_3step_avg_rank_19_bf16.safetensors`
- `pika_h3_flex_ref2va_v1_bf16.safetensors`

### models/text_encoders
- `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`

### models/upscale_models
- `minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors`

### models/vae
- `minimax_h3_audio_vae_fp32.safetensors`
- `minimax_h3_video_vae_fp16.safetensors`
- `minimax_h3_video_vae_int8_convrot.safetensors`
- `relayvsr_flash_vae_x2_fp32.safetensors`
- `seedvr2_ema_vae_fp16.safetensors`

## RunningHub 侧注意

- 以上 class_type 必须已在云端环境可用；缺失的节点/模型需要先在 RunningHub 安装或改用平台等价节点。
- RTXVideoSuperResolution / RTXVideoFrameGeneration 依赖 RTX VFX 节点与显卡支持；SeedVR2 / RelayVSR 依赖对应自定义节点与权重。
- 视频生成工作流的 9 图 + 3 音频槽位在本地是“未使用即删除节点”；云端工作流 API 不能删节点，因此建议把导出的工作流建成 AI App（可选输入），或按最少参考图数量各存一份固定图。
