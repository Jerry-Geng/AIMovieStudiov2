# V100 内置工作流兼容性验收（2026-12-06）

## 范围

- 主机：`ai-station` / Tesla V100 PCIe 32GB
- 应用分支：`local-workbench`
- 独立测试项目：`v100_workflow_audit_1796547965`
- 测试脚本：`V100 Workflow Audit`
- ComfyUI 实测端口：`8190`（临时实例，启动时显式清空代理环境）；生产端口 `8188` 未改动
- 模型存储：`/mnt/v100-ssd/ComfyUI-models`，未把模型权重写入 NFS
- 模型下载：本轮新增模型均使用直连和国内镜像，不使用代理
- 测试原则：图片、视频、音频均未打开、预览、播放或语义分析；QwenVL 生成的文本仅在前辈明确授权后用于确认推理成功，报告不记录文本内容。

## 完整链路验收

独立项目已经完成：Fountain 剧本导入 → 1 个场景 → 4 个场景草稿分镜 → 角色/场景素材生成 → 关键帧生成 → 图生视频 → 首尾帧视频 → 带音频视频 → 时间线拼接成片。

最终时间线渲染：

- 任务：`render_5066bf796cc6`
- 状态：`completed`
- 输出：`/assets/v100_workflow_audit_1796547965/renders/render_render_5066bf796cc6.mp4`
- 元数据：H.264，512×288，24fps，2.000s，65,032 bytes

## 已通过的本地工作流

| 工作流 | 任务/结果 | 验收摘要 |
| --- | --- | --- |
| `qwen_image` | `c9e2d5e8-fd0d-481f-b33f-febae1f92350` | completed；512×512 PNG |
| `qwen_image_edit` | `2f34b63d-36b7-4ab5-be5f-992d07282bee` | completed；4 steps；512×512 PNG；217,455 bytes；约 325s |
| `z_image` | `c76827b7-1cc9-4267-9868-68379c6b30be` | completed；512×288 PNG |
| `qwen_image_edit_establishing` | `71e6a069-8502-4ef3-9a83-152801b49503` | completed；关键帧已登记到分镜 |
| `character_sheet` | `db18c2d5-ea47-4922-8479-c5648dccf7c0` | completed；888,100 bytes；已登记为 MAYA 角色资产 |
| `character_turnaround_view` | `4b7e3f31-b0a6-4f43-ae2c-d44f8abc0a78` | 5/5 views completed；无失败 |
| `qwen_multiangle` | `037d9e53-5d7d-4d75-a908-b41e86e6d21c` | front、side_left 子任务 completed |
| `ltx_video_2_3` | `263e0e5b-951c-4152-ba9b-5fe6a0590c7a` | completed；1.000s MP4；79,869 bytes |
| `ltx_video_2_3_flf2v` | `2de2b0cb-a01e-4ddc-b5d0-f7ab30e3fd65` | completed；1.000s MP4；77,239 bytes |
| `ltx_video_2_3_ia2v` | `e21d807f-bb2f-47ca-ab6d-b2f061c1c23b` | completed；1.041667s MP4；49,886 bytes |
| `minimax_music3` | `ac7033e6-b6d7-44f5-badc-3de84693abb5` | completed；MP3，44.1 kHz，stereo，0.998458s，28,329 bytes |
| `flux2_kontext` | `8c080d70-c609-4829-ab3f-6696d88f00ee` | completed；512×288 PNG，247,550 bytes；峰值约 28.5 GB VRAM |
| `minimax_h3` | `b919314b-52b0-46c5-99b2-287da582fd49` | completed；H.264/AAC，416×256，24fps，1.625s，78,262 bytes；峰值约 32.2 GB VRAM |
| `minimax_h3_r2v` | `a1b0735c-d422-482f-b664-4ee108fa80f4` | completed；H.264/AAC，416×256，24fps，1.625s，106,986 bytes；峰值约 32.2 GB VRAM |
| `flux2` | `29dbcfed-c9a1-469f-8a5b-ec3806d14258` | completed；512×512 PNG，324,706 bytes；20 steps；约 315.755s；峰值约 31.4 GB VRAM |
| `qwen_vl_caption` | `dcad36e1-ecd2-4437-b105-ac2b2fd19a01` | completed；Qwen2.5-VL-3B；文本产物 321 bytes |
| `chatterbox_tts` | `bcc49b2d-698e-40a5-9be4-a5cb32614170` | completed；MP3，24 kHz，单声道，2.560s，36,665 bytes |

至此，19 个本地 JSON 中已有 18 个完成实际 V100 推理验收；剩余 1 个 `krea2` 是外部 API 路由，见下方边界说明。

## Hunyuan Foley

主模型 `hunyuanvideo_foley.safetensors`、Synchformer、VAE、SigLIP2 和 CLAP 依赖均已下载到本地 SSD，并通过文件大小/哈希校验。

- prompt：`be02d522-881b-4f30-9ea2-116324aa1f5c`
- 配置：1 秒视频、10 steps、FP16、强制 offload、V100 32 GB
- 输出：`/assets/v100_workflow_audit_1796547965/audio/v100_audit_hunyuan_00001.flac`
- 元数据：FLAC，48 kHz，单声道，1.000s，48,735 bytes
- 状态：completed；未读取或播放音频内容

## 预置工作流边界

`krea2` 是外部 Krea API 路由，不是本地 V100 ComfyUI 权重链路；本轮不把它冒充成本地可用。视频驱动列表中的 `wan_video` 没有对应的 `backend/core/workflows/*.json`，因此不计作已安装的内置工作流。MiniMax H3 两条链路在 V100 32 GB 上接近显存上限，已通过最小实测，但正式生产应保留低分辨率、短时长和串行队列策略。

## 回归测试

远端后端回归共运行 `164/164`，全部通过。两个时间线日志是测试专门验证“没有有效媒体时应失败”的预期异常，不是测试失败。`git diff --check` 通过，`backend/core/workflows/` 下 19 个 JSON 全部可解析。

音频异步驱动映射修复已提交：`180c5e8 fix: persist comfy audio driver job mapping`。Chatterbox、Hunyuan Foley、QwenVL 的工作流和 V100 兼容改动待本轮全部验收完成后按功能拆分提交。

## 下载纪律

模型下载默认必须直连，禁止继承代理；出现直连失败时先尝试其他国内直连镜像。只有前辈针对某一条具体下载明确授权时，才允许该条下载临时使用代理；授权不继承到续传、后续文件或其他任务。
