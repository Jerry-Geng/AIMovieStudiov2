"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

type Locale = "zh-CN" | "en";
type LocaleContextValue = { locale: Locale; setLocale: (locale: Locale) => void };

const LocaleContext = createContext<LocaleContextValue>({
  locale: "zh-CN",
  setLocale: () => undefined,
});

const EN_TO_ZH: Record<string, string> = {
  "Project storyboard sheet": "全剧分镜表",
  "Approved source draft": "审核草稿来源",
  "(animated)": "（动画）",
  "(not supported by this model)": "（此模型不支持）",
  "(optional override)": "（可选覆盖项）",
  "(optional — for cloud instances)": "（可选，适用于云端实例）",
  "(optional)": "（可选）",
  ") — ordered: start → end": "）— 按起点到终点排序",
  "3D preview unavailable (WebGL disabled). Use the sliders below.": "3D 预览不可用（WebGL 已禁用）。请使用下方滑块。",
  "3D previs stage unavailable (WebGL disabled).": "3D 预演舞台不可用（WebGL 已禁用）。",
  "A professional, model-agnostic AI filmmaking workstation. Generate assets, build storyboards with 3D camera direction, create video clips, and assemble timelines — all in one place.": "专业的模型无关型 AI 影视制作工作台。生成素材、使用 3D 摄影机调度制作分镜、创建视频片段并编排时间线，一站完成。",
  "A short description...": "简短描述……",
  "Action Axis (180° Line)": "动作轴线（180°线）",
  "Action prompt... (e.g. 'knight draws sword') — leave empty for camera-only": "动作提示词……（例如“骑士拔剑”）；仅控制镜头时可留空",
  "Active": "启用",
  "Add": "添加",
  "Add Asset": "添加素材",
  "Add Custom Workflow": "添加自定义工作流",
  "Add Image (": "添加图片（",
  "Add Key": "添加关键帧",
  "Add LoRA": "添加 LoRA",
  "Add Sound...": "添加声音……",
  "Add another model directory": "添加其他模型目录",
  "Add asset": "添加素材",
  "Add audio track": "添加音轨",
  "Add extra directories to scan for model files (e.g. a shared models folder on another drive).": "添加模型扫描目录（例如其他磁盘上的共享模型文件夹）。",
  "Add image": "添加图片",
  "Add object": "添加物体",
  "Added": "已添加",
  "Advanced": "高级",
  "Advanced Settings": "高级设置",
  "All changes saved": "所有更改已保存",
  "Already have an account?": "已有账号？",
  "Analyzing workflow for required models...": "正在分析工作流所需模型……",
  "Art style": "艺术风格",
  "Aspect Ratio": "宽高比",
  "Aspect ratio": "宽高比",
  "Asset Generation": "素材生成",
  "Asset Name": "素材名称",
  "Asset name...": "素材名称……",
  "Assets": "素材",
  "Assets (": "素材（",
  "Attribute Transfer": "属性迁移",
  "Audio": "音频",
  "Audio (": "音频（",
  "Audio (Dialogue / Music)": "音频（对白 / 音乐）",
  "Audio Files": "音频文件",
  "Audio Generation": "音频生成",
  "Audio Reference (Voice Lock)": "音频参考（音色锁定）",
  "Auth Token": "认证令牌",
  "Auto-continue from previous shot's last frame": "自动从上一个镜头的最后一帧继续",
  "Auto-detected": "自动检测",
  "Auto-passes to the next shot's video generation as the first frame anchor for visual continuity.": "自动传递给下一个镜头的视频生成，作为保持画面连续性的首帧锚点。",
  "Bearer token or API key": "Bearer 令牌或 API 密钥",
  "Build Scene in Frames": "按帧构建场景",
  "Build a workflow in ComfyUI, export it as JSON (API format), then upload it here. It will appear as a new model in the dropdowns — no code changes needed.": "在 ComfyUI 中构建工作流并导出为 JSON（API 格式），然后上传到这里。它会作为新模型出现在下拉列表中，无需修改代码。",
  "CFG Scale": "CFG 强度",
  "Camera Angles (": "机位角度（",
  "Shot video duration (seconds)": "镜头视频时长（秒）",
  "Use queue default": "使用队列默认值",
  "Leave blank to use the duration chosen for the scene queue.": "留空则使用场次队列中设置的时长。",
  "Shot duration:": "镜头时长：",
  "Prop references": "道具参考素材",
  "Loading prop assets...": "正在加载道具素材……",
  "No prop assets with reference images found.": "没有找到带参考图的道具素材。",
  "Character references": "角色参考素材",
  "Loading character assets...": "正在加载角色素材……",
  "No character assets with reference images found.": "没有找到带参考图的角色素材。",
  "Unique dialogue-name matches are selected automatically. Assets with duplicate names need manual selection.": "对白角色名唯一匹配的素材会自动选中；同名素材需要手动选择。",
  "Camera movement": "镜头运动",
  "Edit action, dialogue, performance notes, and transitions; imported text remains available below. Plan changes sync only to linked draft fields that still match the previous plan.": "可编辑动作、对白、表演提示和转场；下方保留导入原文供对照。计划只会同步到仍与旧计划一致的关联草稿字段。",
  "Action": "动作",
  "Dialogue": "对白",
  "Parenthetical": "括号表演提示",
  "Dialogue text": "对白内容",
  "Dialogue text...": "对白内容……",
  "Describe action...": "描述动作……",
  "Stage direction or delivery note...": "表演或语气提示……",
  "Restore imported text": "恢复导入原文",
  "Imported screenplay text": "导入的剧本文字",
  "Camera movement:": "镜头运动：",
  "Movement intensity": "运镜强度",
  "Use model default": "使用模型默认运镜",
  "Static": "固定",
  "Dolly in": "推近",
  "Dolly out": "拉远",
  "Pan left": "左摇",
  "Pan right": "右摇",
  "Tilt up": "上仰",
  "Tilt down": "下俯",
  "Crane up": "升镜",
  "Crane down": "降镜",
  "Orbit left": "左环绕",
  "Orbit right": "右环绕",
  "Handheld": "手持",
  "Zoom in": "变焦推近",
  "Zoom out": "变焦拉远",
  "Dolly zoom": "希区柯克变焦",
  "Truck left": "左移",
  "Truck right": "右移",
  "Pedestal up": "垂直升高",
  "Pedestal down": "垂直降低",
  "Arc left": "左弧移",
  "Arc right": "右弧移",
  "Shake": "震动",
  "Roll": "滚转",
  "Camera Ctrl": "摄影机控制",
  "Camera:": "摄影机：",
  "Cancel": "取消",
  "Category": "类别",
  "Character Description": "角色描述",
  "Choose a username": "选择用户名",
  "Clean up missing video files": "清理缺失的视频文件",
  "Clear": "清除",
  "Clear all settings": "清除所有设置",
  "Click": "点击",
  "Click \"New Project\" to get started": "点击“新建项目”开始使用",
  "Click to enlarge": "点击放大",
  "Clip Name": "片段名称",
  "Clip Properties": "片段属性",
  "Close (Esc)": "关闭（Esc）",
  "Close shot": "近景",
  "Cloud API": "云端 API",
  "Cloud API Keys": "云端 API 密钥",
  "Cloud APIs": "云端 API",
  "Cloud foley engines (Fal/Replicate) require a publicly accessible video URL": "云端拟音引擎（Fal/Replicate）需要可公开访问的视频 URL",
  "Collapse asset library": "收起素材库",
  "Collapse inspector": "收起检查器",
  "Color": "颜色",
  "ComfyUI LoRAs": "ComfyUI LoRA",
  "ComfyUI Models": "ComfyUI 模型",
  "ComfyUI Server": "ComfyUI 服务器",
  "Confirm": "确认",
  "Confirm delete": "确认删除",
  "Connect cloud generation services. Keys are stored locally in": "连接云端生成服务。密钥会保存在本机的",
  "Connect to a local or remote ComfyUI instance. Use": "连接本地或远程 ComfyUI 实例。请使用",
  "Connected": "已连接",
  "Continue": "继续",
  "Continue from last frame": "从最后一帧继续",
  "Continuity Chain": "连续性链路",
  "Copy": "复制",
  "Copy clip (Ctrl+C)": "复制片段（Ctrl+C）",
  "Copy shot text to clipboard": "复制镜头文本",
  "Coverage Set": "覆盖组",
  "Matched location cards to imported scenes:": "已将地点卡关联到导入场景：",
  "Skipped ambiguous location matches:": "因名称对应多张地点卡而跳过关联的场景数：",
  "Create & Generate": "创建并生成",
  "Create Asset": "创建素材",
  "Create New Project": "创建新项目",
  "Create Scene": "创建场景",
  "Create a scene to group shots": "创建场景以归组镜头",
  "Create new shots from this frame with different angles and actions.": "基于此帧创建不同机位和动作的新镜头。",
  "Create your first shot to start the storyboard": "创建第一个镜头以开始制作分镜",
  "Ctrl+Enter to generate · Shot name auto-derived from prompt": "按 Ctrl+Enter 生成 · 镜头名称会根据提示词自动生成",
  "Custom": "自定义",
  "Custom ComfyUI Workflows": "自定义 ComfyUI 工作流",
  "Custom Prompt": "自定义提示词",
  "Custom Variation": "自定义变化",
  "Custom duration in seconds": "自定义时长（秒）",
  "Delete": "删除",
  "Delete all": "全部删除",
  "Delete all scenes (discard entire screenplay)": "删除所有场景（丢弃整份剧本）",
  "Delete asset": "删除素材",
  "Delete keyframe at current frame": "删除当前帧的关键帧",
  "Delete project": "删除项目",
  "Delete selected": "删除所选项",
  "Delete shot": "删除镜头",
  "Delete take": "删除拍摄条次",
  "Delete workflow": "删除工作流",
  "Denoise": "去噪",
  "Denoise: 1.0 = new composition, 0.75 = light edit, 0.5 = minimal changes. CFG default 1 (Lightning LoRA). Steps default 4.": "去噪：1.0 = 重新构图，0.75 = 轻度编辑，0.5 = 尽量少改动。Lightning LoRA 默认 CFG 为 1、步数为 4。",
  "Depth Pass": "深度通道",
  "Depth Range": "深度范围",
  "Describe the asset to generate...": "描述要生成的素材……",
  "Describe the music you want... (use the prompt builder above or type directly)": "描述你想要的音乐……（使用上方提示词构建器，或直接输入）",
  "Describe the scene... (e.g. 'Circus tent at dusk, characters facing off')": "描述场景……（例如“黄昏时的马戏帐篷，人物彼此对峙”）",
  "Describe the shot composition...": "描述镜头构图……",
  "Describe the sound effects for the video... (e.g., footsteps on gravel, wind blowing, door creaking)": "描述视频中的音效……（例如碎石上的脚步声、风声、门轴声）",
  "Describe the variation (e.g. 'same scene but character is now running')": "描述变化内容……（例如“场景不变，但角色开始奔跑”）",
  "Describe what should happen in the retake segment...": "描述重拍片段中应发生的内容……",
  "Description (optional)": "描述（可选）",
  "Description...": "描述……",
  "Dialogue Text": "对白文本",
  "Dismiss": "关闭",
  "Display Name": "显示名称",
  "Don't have an account?": "还没有账号？",
  "Double-click an item to rename · Drag in 3D to move": "双击项目可重命名 · 在 3D 视图中拖动可移动",
  "Download": "下载",
  "Download rendered video": "下载渲染后的视频",
  "Drag and drop video or audio files here to get started": "将视频或音频文件拖到这里开始",
  "Drop a .fountain or .fdx file here or": "将 .fountain 或 .fdx 文件拖到这里，或",
  "Drop on left half = transition in - right half = transition out": "拖到左半边 = 转场进入；拖到右半边 = 转场退出",
  "Duplicate shot": "复制镜头",
  "Duration": "时长",
  "EDL (CMX 3600)": "EDL（CMX 3600）",
  "Email": "邮箱",
  "End (s):": "结束（秒）：",
  "Engine": "引擎",
  "Enhance prompt (LLM rewrites prompt for better LTX results)": "优化提示词（由 LLM 改写以改善 LTX 效果）",
  "Establishing shot": "场景建立镜头",
  "Wide shot": "远景",
  "Medium shot": "中景",
  "Close-up": "特写",
  "Extreme close-up": "大特写",
  "Over the shoulder": "过肩镜头",
  "Subsequent shot": "后续镜头",
  "Insert shot": "插入镜头",
  "Point of view": "主观视角",
  "Aerial shot": "航拍镜头",
  "Two shot": "双人镜头",
  "Visual direction:": "视觉指导：",
  "Edit plan": "编辑计划",
  "Edit shot types, names, visual direction, camera movement, and character references before generation": "生成前编辑镜头类型、名称、视觉指导、镜头运动和角色参考素材",
  "Saving the plan updates its character and prop references on linked drafts. Manual shot references are preserved.": "保存计划会同步已关联草稿的角色和道具参考，同时保留镜头手动引用。",
  "Shot name": "镜头名称",
  "Shot type": "镜头类型",
  "Visual direction": "视觉指导",
  "Describe framing, camera intent, or performance direction...": "描述构图、镜头意图或表演调度……",
  "Preserve the original action and dialogue. Name, type, and visual direction changes sync to linked draft shots only where those fields have not been manually edited.": "原始动作和对白保持不变。镜头名称、类型和视觉指导只会同步到对应草稿镜头中仍未被手动修改的字段。",
  "Original action and dialogue": "原始动作和对白",
  "Plan saved. Updated linked draft shots:": "计划已保存。已更新关联草稿镜头：",
  "; manual edits preserved on shots:": "；保留手动修改的镜头数：",
  "Save plan": "保存计划",
  "Enlarge breakdown for reading": "放大剧本拆解视图",
  "Enter dialogue for text-to-speech...": "输入要进行语音合成的对白……",
  "Enter the dialogue you want to generate...": "输入要生成的对白……",
  "Enter username or email": "输入用户名或邮箱",
  "Establishing": "建立镜头",
  "Establishing frame": "场景建立帧",
  "Expand asset library": "展开素材库",
  "Expand inspector": "展开检查器",
  "Export": "导出",
  "Export quality preset": "导出画质预设",
  "Extra Model Directories": "额外模型目录",
  "Fade In": "淡入",
  "Fade Out": "淡出",
  "Failed": "失败",
  "First Frame": "首帧",
  "First keyframe will use the scene's establishing frame for continuity": "第一个关键帧将使用场景建立帧，以保持画面连续",
  "First shot — auto establishing": "第一个镜头 — 自动建立场景",
  "Fix: Reverse Angle": "修正：反打机位",
  "Focal Length": "焦距",
  "Foley (": "拟音（",
  "Foley Prompt": "拟音提示词",
  "For Adobe Premiere Pro": "适用于 Adobe Premiere Pro",
  "For DaVinci, Avid, Premiere": "适用于 DaVinci、Avid、Premiere",
  "From Library": "从素材库选择",
  "Full keep": "完全保留",
  "Fullscreen preview (F)": "全屏预览（F）",
  "Generate": "生成",
  "Generate Foley": "生成拟音",
  "Generate Frame": "生成帧",
  "Generate Music": "生成音乐",
  "Generate Speech": "生成语音",
  "Generate Storyboard Frame": "生成分镜帧",
  "Generate a multi-view design sheet from this": "据此生成多视图设计图",
  "Generate characters, locations, props, and vehicles using AI models": "使用 AI 模型生成角色、地点、道具和载具",
  "Generate dialogue and narration using text-to-speech models": "使用语音合成模型生成对白和旁白",
  "Generate multiple camera angles from the current frame.": "根据当前帧生成多个机位。",
  "Generate new shots from this frame with different angles, compositions, and actions:": "基于此帧生成不同机位、构图和动作的新镜头：",
  "Generate speech to get started": "生成语音以开始",
  "Generates 5 separate views (front, side, back, three-quarter, face closeup) with auto-described character context, composited into a single sheet.": "生成 5 个独立视图（正面、侧面、背面、四分之三侧面、面部特写），自动补充角色描述并合成为一张图。",
  "Generating": "正在生成",
  "Generating...": "正在生成……",
  "Generation Backend": "生成后端",
  "Generation Prompt": "生成提示词",
  "Get Started": "开始使用",
  "Get key": "获取密钥",
  "Go to end": "跳到末尾",
  "Go to end (End)": "跳到末尾（End）",
  "Go to start": "跳到开头",
  "Go to start (Home)": "跳到开头（Home）",
  "Height": "高度",
  "History": "历史记录",
  "Horiz": "水平",
  "How closely the AI should follow this reference": "AI 对此参考图的遵循程度",
  "Idle": "空闲",
  "Image": "图像",
  "Images (": "图片（",
  "Import": "导入",
  "Import Fountain screenplay": "导入 Fountain 剧本",
  "Import Screenplay": "导入剧本",
  "This screenplay matches content already in this project.": "此剧本与当前项目中已有内容重复。",
  "Matching existing scenes: ": "匹配到的已有场景数：",
  "Create another copy anyway": "仍然导入为另一份副本",
  "This exact screenplay was already imported. No duplicate scenes or assets were created.": "这份剧本已经导入过，没有重复创建场景或素材。",
  "In": "入点",
  "Info": "信息",
  "Inspector": "检查器",
  "Language": "语言",
  "Last Frame (Continuity)": "尾帧（连续性）",
  "Last Frame (optional)": "尾帧（可选）",
  "Last frame": "尾帧",
  "Library": "素材库",
  "Lighting": "光照",
  "Linked Group": "关联组",
  "Linked References": "关联参考",
  "LoRAs": "LoRA",
  "LoRAs Directory": "LoRA 目录",
  "Load from file": "从文件加载",
  "Loading LoRAs...": "正在加载 LoRA……",
  "Loading models...": "正在加载模型……",
  "Loading projects...": "正在加载项目……",
  "Loading workflows...": "正在加载工作流……",
  "Loading workspace...": "正在加载工作区……",
  "Loading...": "加载中……",
  "Local ComfyUI": "本地 ComfyUI",
  "Local ComfyUI (default)": "本地 ComfyUI（默认）",
  "Long Take Mode": "长镜头模式",
  "Loop playback (Shift+L)": "循环播放（Shift+L）",
  "Loose Reference": "弱参考",
  "Lyrics": "歌词",
  "MP4 saved to library": "MP4 已保存到素材库",
  "Make sure the FastAPI server is running on port 8001": "请确认 FastAPI 服务已在 8001 端口运行",
  "Manage your AI movie projects": "管理你的 AI 影视项目",
  "Mark a time range and regenerate just that portion. The new segment is spliced back.": "标记一个时间范围，只重新生成这部分内容，再将新片段拼接回去。",
  "Megapixels": "百万像素",
  "Model": "模型",
  "Model Override": "模型覆盖",
  "Model-agnostic Driver System • Local ComfyUI + Cloud APIs": "模型无关的驱动系统 • 本地 ComfyUI + 云端 API",
  "Model:": "模型：",
  "Models Directory": "模型目录",
  "Mood": "情绪",
  "Multi-Angle Generation": "多机位生成",
  "Music (": "音乐（",
  "My Projects": "我的项目",
  "Name": "名称",
  "Neg Prompt": "负面提示词",
  "Negative Prompt": "负面提示词",
  "Negative prompt (optional)...": "负面提示词（可选）……",
  "New Project": "新建项目",
  "New Shot": "新建镜头",
  "New scene": "新建场景",
  "Next frame": "下一帧",
  "Next frame (Right Arrow)": "下一帧（→）",
  "Next shot": "下一个镜头",
  "No LoRAs found.": "未找到 LoRA。",
  "No LoRAs found. Is ComfyUI running?": "未找到 LoRA。ComfyUI 正在运行吗？",
  "No assets available": "没有可用素材",
  "No assets bound. Add assets for consistency.": "尚未关联素材。添加素材以保持一致性。",
  "No assets yet": "还没有素材",
  "No audio files": "没有音频文件",
  "No audio files in the project library": "项目素材库中没有音频文件",
  "No audio files yet": "还没有音频文件",
  "No custom workflows registered yet.": "尚未注册自定义工作流。",
  "No drivers available — check API keys and ComfyUI connection": "没有可用驱动 — 请检查 API 密钥和 ComfyUI 连接",
  "No frame": "没有帧",
  "No frame generated yet": "尚未生成帧",
  "No frames available": "没有可用帧",
  "No frames available to link": "没有可关联的帧",
  "No images available. Generate storyboard frames, create assets, or upload images first.": "没有可用图片。请先生成分镜帧、创建素材或上传图片。",
  "No model references found in workflow JSON.": "工作流 JSON 中没有找到模型引用。",
  "No models found. Is ComfyUI running?": "未找到模型。ComfyUI 正在运行吗？",
  "No objects in scene": "场景中没有物体",
  "No projects yet": "还没有项目",
  "No scenes yet": "还没有场景",
  "No shot selected — a new shot will be created on generate.": "未选择镜头 — 点击生成后会创建新镜头。",
  "No shots yet": "还没有镜头",
  "No storyboard frames": "没有分镜帧",
  "No takes yet": "还没有拍摄条次",
  "No uploaded images": "没有已上传的图片",
  "No uploaded videos. Use the Library tab to upload mocap or performance footage.": "没有已上传的视频。请在“素材库”标签中上传动作捕捉或表演素材。",
  "No video clips yet": "还没有视频片段",
  "None": "无",
  "Not set": "未设置",
  "Optional: override the LoRAs folder if your setup uses a non-standard path. Leave empty to use": "可选：如果 LoRA 使用非标准路径，可在此覆盖目录。留空则使用",
  "Or paste screenplay text": "或粘贴剧本文本",
  "Original Prompt": "原始提示词",
  "Other (": "其他（",
  "Out": "出点",
  "Partial": "部分",
  "Partial Match": "部分匹配",
  "Password": "密码",
  "Paste ComfyUI workflow JSON here (API format)...": "在此粘贴 ComfyUI 工作流 JSON（API 格式）……",
  "Paste clip (Ctrl+V)": "粘贴片段（Ctrl+V）",
  "Pick": "选择",
  "Pick audio for lip-sync / dialogue...": "选择用于口型同步 / 对白的音频……",
  "Pick audio for voice/music lock...": "选择用于锁定音色 / 音乐的音频……",
  "Pick character/scene image...": "选择角色 / 场景图片……",
  "Pick end frame for interpolation...": "选择插帧用的尾帧……",
  "Pick first frame (optional)...": "选择首帧（可选）……",
  "Pick frame, asset, or image...": "选择帧、素材或图片……",
  "Pick video for motion transfer...": "选择用于动作迁移的视频……",
  "Playback": "播放",
  "Playback speed": "播放速度",
  "Previs": "预演",
  "Project Assets (": "项目素材（",
  "Projects": "项目",
  "Prompt": "提示词",
  "Prompt Builder": "提示词构建器",
  "Prompt Enhance": "提示词优化",
  "Prompt-defined": "按提示词定义",
  "Properties": "属性",
  "Public URL": "公开 URL",
  "Queued": "排队中",
  "Quick Start": "快速开始",
  "Quick Upload": "快速上传",
  "Random": "随机",
  "Randomize seed": "随机种子",
  "Ready": "就绪",
  "Recipe Assets": "方案素材",
  "Recording...": "录制中……",
  "Redo (Ctrl+Y)": "重做（Ctrl+Y）",
  "Ref Audio": "参考音频",
  "Ref Video": "参考视频",
  "Reference": "参考",
  "Reference Asset": "参考素材",
  "Reference Assets": "参考素材",
  "Reference Voice": "参考音色",
  "Reference from the imported script. Copy any shot's text into a new shot's description.": "来自导入剧本的参考内容。复制任意镜头的文本到新镜头的描述中。",
  "Regenerate a portion of the video and splice it back.": "重新生成视频的一部分并拼接回去。",
  "Regenerate frame": "重新生成帧",
  "Register Workflow": "注册工作流",
  "Remote / cloud server (uses API for file uploads instead of filesystem)": "远程 / 云端服务器（通过 API 上传文件，而非访问文件系统）",
  "Remove": "移除",
  "Remove LoRA": "移除 LoRA",
  "Remove clip": "移除片段",
  "Remove from recipe": "从方案中移除",
  "Remove image": "移除图片",
  "Remove keyframe": "移除关键帧",
  "Remove this directory": "移除此目录",
  "Remove transition in": "移除入场转场",
  "Remove transition out": "移除出场转场",
  "Rename": "重命名",
  "Render": "渲染",
  "Render Previs": "渲染预演",
  "Render Resolution": "渲染分辨率",
  "Render timeline to MP4": "将时间线渲染为 MP4",
  "Render to MP4": "渲染为 MP4",
  "Rendering MP4...": "正在渲染 MP4……",
  "Rendering to MP4...": "正在渲染为 MP4……",
  "Rendering...": "正在渲染……",
  "Checking render...": "正在查询导出任务……",
  "Reconnecting to render status...": "正在重新连接导出任务……",
  "Add a picture clip before rendering.": "请先在时间线上添加画面片段。",
  "Render failed": "导出失败",
  "Required Models (": "所需模型（",
  "Reset": "重置",
  "Reset scene (clears everything — undoable)": "重置场景（清除所有内容，可撤销）",
  "Reset to auto": "恢复自动",
  "Resolution": "分辨率",
  "Resolution (MP)": "分辨率（百万像素）",
  "Restore": "恢复",
  "Restore storyboard": "恢复分镜",
  "Result": "结果",
  "Results": "结果",
  "Retake Mode": "重拍模式",
  "Ripple Delete": "波纹删除",
  "SFX (": "音效（",
  "Save": "保存",
  "Save All to Assets": "全部保存到素材库",
  "Save as": "另存为",
  "Saving...": "正在保存……",
  "Scale": "缩放",
  "Scene": "场景",
  "Scene name...": "场景名称……",
  "Scenes": "场景",
  "Screenplay": "剧本",
  "Screenplay Breakdown": "剧本拆解",
  "Screenplay Breakdown ·": "剧本拆解 ·",
  "Search LoRAs...": "搜索 LoRA……",
  "Search assets, clips, audio...": "搜索素材、片段和音频……",
  "Seed": "种子",
  "Segment": "片段",
  "Segment Duration": "片段时长",
  "Select": "选择",
  "Select All": "全选",
  "Select LoRAs to apply style or character modifications to your generations.": "选择要用于生成的风格或角色 LoRA。",
  "Select a scene from the left panel first. Shots need a scene to inherit characters, location, and the establishing frame.": "请先从左侧面板选择场景。镜头需要关联场景，才能继承角色、地点和场景建立帧。",
  "Select a shot from the storyboard": "从分镜中选择镜头",
  "Select a video...": "选择视频……",
  "Select active audio track": "选择当前音轨",
  "Select angles (Qwen Multiangle LoRA):": "选择机位（Qwen 多角度 LoRA）：",
  "Select as active": "设为当前项",
  "Send to Timeline": "发送到时间线",
  "Send to timeline": "发送到时间线",
  "Server URL": "服务器 URL",
  "Set Key": "设置密钥",
  "Set this to your ComfyUI": "请将此项设为 ComfyUI 的",
  "Set your ComfyUI": "设置 ComfyUI",
  "Settings": "设置",
  "Settings & API Keys": "设置与 API 密钥",
  "Shot Assets": "镜头素材",
  "Shot Camera": "镜头摄影机",
  "Shot Clips": "镜头片段",
  "Shot Videos": "镜头视频",
  "Shot View": "镜头视图",
  "Shot name (e.g. 'Scene 1 - Low Angle')": "镜头名称（例如“场景 1 - 低机位”）",
  "Shots": "镜头",
  "Sign In": "登录",
  "Sign in": "登录",
  "Sign Out": "退出登录",
  "Sign Up": "注册",
  "Sign up": "注册",
  "Skip to end": "跳到末尾",
  "Skip to start": "跳到开头",
  "Snap": "吸附",
  "Snap: 0.5m": "吸附：0.5 米",
  "Sound Presets": "声音预设",
  "Source": "来源",
  "Speed": "速度",
  "Split at Playhead": "在播放头处分割",
  "Split clip at playhead (S)": "在播放头处分割片段（S）",
  "Start": "开始",
  "Start (s):": "开始（秒）：",
  "Steps": "步数",
  "Steps & CFG": "步数与 CFG",
  "Stop": "停止",
  "Storyboard": "分镜",
  "Storyboard Frames (": "分镜帧（",
  "Swap the model file (e.g. use a smaller/faster version)": "替换模型文件（例如使用更小或更快的版本）",
  "TTS Model": "TTS 模型",
  "Take": "拍摄条次",
  "Takes (": "拍摄条次（",
  "Template": "模板",
  "Templates": "模板",
  "These models are referenced in the workflow. Models already in ComfyUI are marked as found. Upload the missing ones before using this driver.": "工作流引用了这些模型。ComfyUI 中已有的模型会标记为已找到。使用此驱动前，请先上传缺失模型。",
  "This permanently deletes every scene, all shots, storyboard frames, and video files in this project. This cannot be undone.": "这将永久删除项目中的所有场景、镜头、分镜帧和视频文件，且无法撤销。",
  "This will permanently delete the scene, all its shots, storyboard frames, and video files. This cannot be undone.": "这将永久删除此场景及其所有镜头、分镜帧和视频文件，且无法撤销。",
  "Through the Lens": "镜头视角",
  "Time": "时间",
  "Time of Day": "时段",
  "Timeline": "时间线",
  "Timeline format": "时间线格式",
  "Toggle snap-to-grid (N)": "切换吸附到网格（N）",
  "Track": "轨道",
  "Transfer": "迁移",
  "Transition": "转场",
  "Transitions": "转场",
  "Transitions (drag onto a clip)": "转场（拖到片段上）",
  "Trim In": "裁剪入点",
  "Trim Out": "裁剪出点",
  "Type": "类型",
  "Undo (Ctrl+Z)": "撤销（Ctrl+Z）",
  "Unlink": "取消关联",
  "Unlink audio/video": "取消音视频关联",
  "Update all existing shots in this scene with the current recipe (including retention levels)": "使用当前方案更新此场景中的所有现有镜头（包括保留级别）",
  "Update key": "更新密钥",
  "Upload": "上传",
  "Upload LoRA": "上传 LoRA",
  "Upload LoRA files (.safetensors, .pt, .pth) to ComfyUI's": "将 LoRA 文件（.safetensors、.pt、.pth）上传到 ComfyUI 的",
  "Upload Model": "上传模型",
  "Upload New": "上传新文件",
  "Upload a LoRA file to ComfyUI": "上传 LoRA 文件到 ComfyUI",
  "Upload as simple image (no asset metadata)": "作为普通图片上传（不含素材元数据）",
  "Upload checkpoint models (.safetensors, .ckpt, .pt) to ComfyUI's": "将 checkpoint 模型（.safetensors、.ckpt、.pt）上传到 ComfyUI 的",
  "Upload file (auto-categorizes by type)": "上传文件（自动按类型分类）",
  "Uploaded (": "已上传（",
  "Uploaded Footage (Motion / Mocap)": "已上传素材（动作 / 动作捕捉）",
  "Uploaded Images (": "已上传图片（",
  "Uploaded Videos": "已上传视频",
  "Use in Camera Director": "在镜头导演中使用",
  "Username": "用户名",
  "Username or Email": "用户名或邮箱",
  "Video": "视频",
  "Video Clips (": "视频片段（",
  "Video Model": "视频模型",
  "Video Source": "视频来源",
  "Video with Foley Audio": "含拟音音轨的视频",
  "View": "查看",
  "View Projects": "查看项目",
  "Voice": "音色",
  "Voice (": "音色（",
  "Voice Library": "音色库",
  "Volume": "音量",
  "We found this path automatically — click Save to confirm, or change it if needed.": "已自动找到此路径 — 点击“保存”确认，或按需修改。",
  "Weak ref": "弱参考",
  "What to avoid in the generation...": "描述生成时应避免的内容……",
  "Width": "宽度",
  "Workflow JSON": "工作流 JSON",
  "Write your own design sheet prompt...": "编写自己的设计图提示词……",
  "Zoom": "缩放",
  "Zoom in (Ctrl+=)": "放大（Ctrl+=）",
  "Zoom level": "缩放级别",
  "Zoom out (Ctrl+-)": "缩小（Ctrl+-）",
  "Zoom to fit": "缩放至适合窗口",
  "[Verse] Lyrics for your song... [Chorus] Leave empty for instrumental": "[主歌] 输入歌词……[副歌] 纯音乐请留空",
  "180° Set": "180° 组",
  "1x (Normal)": "1×（正常）",
  "360° Set": "360° 机位组",
  "Default (1)": "默认（1）",
  "Default (4)": "默认（4）",
  "Default (workflow built-in)": "默认（工作流内置）",
  "Hero set": "主角组",
  "Keyframes (": "关键帧（",
  "My Awesome Film": "我的电影示例",
  "My Custom Model": "我的自定义模型",
  "Pre-built ElevenLabs voices. Use inline tags like [excited], [whispers], [laughs] in your text for emotion control.": "内置 ElevenLabs 音色。可在文本中使用 [excited]、[whispers]、[laughs] 等标签控制情绪。",
  "SMPTE timecode": "SMPTE 时间码",
  "Words:": "字数：",
  "and loaded into environment variables on backend restart.": "并在后端重启时载入环境变量。",
  "browse": "浏览",
  "light:": "轻度：",
  "m away. Adjust so your scene fills the gradient.": "米外。请调整位置，让场景填满渐变区域。",
  "· Take": "· 拍摄条次",
  "⚠ 180° Rule: Camera crossed the line": "⚠ 180° 轴线规则：摄影机越轴",
  "API Key": "API 密钥",
  "background, scenery, environment...": "背景、景物、环境……",
  "Cannot connect to backend server": "无法连接到后端服务器",
  "Chinese": "中文",
  "Driver ID": "驱动 ID",
  "English": "英语",
  "e.g. Narrator Line 1": "例如：旁白第 1 句",
  "e.g. Opening Theme": "例如：片头主题曲",
  "e.g. Scene 1 Ambience": "例如：场景 1 环境音",
  "e.g. a woman in her 30s wearing a brown leather jacket, dark jeans, boots, short black hair": "例如：一位 30 多岁的女性，穿棕色皮夹克、深色牛仔裤和靴子，黑色短发",
  "e.g. background characters, crowd, extra people...": "例如：背景角色、人群、临时演员……",
  "e.g., noisy, harsh, crash, bang": "例如：嘈杂、刺耳、撞击、砰的一声",
  "French": "法语",
  "Fountain (.fountain, .txt) or Final Draft (.fdx)": "Fountain（.fountain、.txt）或 Final Draft（.fdx）",
  "fps": "帧/秒",
  "German": "德语",
  "Img2Img": "图生图",
  "in Settings (gear icon) so the app can find your LoRAs.": "在设置（齿轮图标）中配置，以便应用找到 LoRA。",
  "in Settings (gear icon).": "在设置（齿轮图标）中配置。",
  "In ComfyUI": "在 ComfyUI 中",
  "Japanese": "日语",
  "Keyboard Shortcuts": "键盘快捷键",
  "Keyboard shortcuts (?)": "键盘快捷键（？）",
  "Keyframes": "关键帧",
  "Keys": "密钥",
  "Korean": "韩语",
  "models": "模型",
  "models/checkpoints/": "models/checkpoints/",
  "models/loras/": "models/loras/",
  "my_custom_model": "my_custom_model",
  "No models found. Set your ComfyUI": "未找到模型。请设置 ComfyUI",
  "POV": "主观视角",
  "Preserve Exactly": "完全保留",
  "Preview": "预览",
  "Preview video": "预览视频",
  "Previous frame": "上一帧",
  "Previous frame (Left Arrow)": "上一帧（←）",
  "Previous shot": "上一个镜头",
  "REC": "录制",
  "scene identity lock": "场景身份锁定",
  "scenes": "场景",
  "scenes?": "场景？",
  "script shot": "剧本镜头",
  "shot": "镜头",
  "shots": "镜头",
  "Spanish": "西班牙语",
  "take": "拍摄条次",
  "to insert": "以插入",
  "Turnaround Pro requires local ComfyUI (Multiangle LoRA + multi-step pipeline)": "Turnaround Pro 需要本地 ComfyUI（多角度 LoRA + 多步流程）",
  "Using:": "当前使用：",
  "view": "视图",
  "views complete": "个视图已完成",
  "White = at camera · Black =": "白色 = 摄影机位置 · 黑色 =",
  "you@example.com": "you@example.com",
  "of": "的",
  "by": "由",
  "soon": "即将推出",
  "chars": "字符",
  "max": "最大",
  "mood:": "情绪：",
  "auto": "自动",
  "directory.": "目录。",
  "directory. These appear in the LoRA selector in all generation tabs.": "目录。这些文件会显示在所有生成标签页的 LoRA 选择器中。",
  "folder so LoRA and model uploads go to the right place. Leave empty for remote/cloud servers.": "文件夹，以便将 LoRA 和模型上传到正确位置。远程或云端服务器请留空。",
  "for local, or any URL for a cloud-hosted ComfyUI.": "用于本地实例；云端 ComfyUI 可填写任意 URL。",
  "per keyframe pair": "每对关键帧",
  "recipe": "方案",
  "· Drag to reorder": "· 拖动以重新排序",

  // Generation and native select labels. Native select options are now
  // localized by the text walker as well, so these labels must be present in
  // the same dictionary as ordinary buttons and headings.
  "Shot": "镜头",
  "Camera": "摄影机",
  "Character": "角色",
  "Location": "地点",
  "Prop": "道具",
  "Vehicle": "载具",
  "Style": "风格",
  "Effect": "特效",
  "Square": "方形",
  "Portrait": "竖幅",
  "Landscape": "横幅",
  "Wide": "宽幅",
  "Vertical": "竖屏",
  "Hero": "主角",
  "Villain": "反派",
  "Civilian": "普通人",
  "Child": "儿童",
  "City": "城市",
  "Interior": "室内",
  "Nature": "自然",
  "Sci-Fi": "科幻",
  "Weapon": "武器",
  "Artifact": "神器",
  "Gadget": "小工具",
  "Car": "汽车",
  "Spaceship": "宇宙飞船",
  "Creature": "生物",
  "Color Palette": "色板",
  "Mood Board": "情绪板",
  "Fire": "火焰",
  "Magic": "魔法",
  "Estimated consumption": "预计资源消耗",
  "wall": "实际耗时",
  "gpu_seconds": "GPU 秒",
  "concurrency": "并发数",
  "VRAM ~": "显存约",
  "Basis:": "依据：",
  "Billing:": "计费：",
  "local inference; electricity is not priced": "本地推理；不计电费",
  "Qwen Image V100 heuristic": "Qwen Image V100 启发式估算",
  "Storyboard Models": "分镜模型",
  "Other Models": "其他模型",
  "Cloud": "云端",
  "Local": "本地",
  "(requires API key)": "（需要 API 密钥）",
  "ref": "参考图",
  "refs": "参考图",
  "No model matches the current reference, resolution, duration, audio, or LoRA requirements.": "没有模型满足当前的参考图、分辨率、时长、音频或 LoRA 要求。",
  "Calculating resource estimate...": "正在计算资源估算……",
  "Resource estimate unavailable": "资源估算不可用",
  "Add to scene": "添加到场景",
  "Already in scene": "已在场景中",
  "Adding...": "正在添加……",
  "Selected:": "已选择：",
  "Select an asset in the Assets tab first": "请先在“素材”面板中选择一个素材",
  "Select an asset in Assets, then add it here": "请在“素材”面板中选择素材，再在这里添加",
  "Failed to add asset to scene": "素材添加到场景失败",
};

const ZH_TO_EN: Record<string, string> = {};
for (const [en, zh] of Object.entries(EN_TO_ZH)) {
  if (!(zh in ZH_TO_EN)) ZH_TO_EN[zh] = en;
}

function normalize(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

function translateCore(value: string, locale: Locale): string {
  const key = normalize(value);
  if (locale === "zh-CN") {
    if (EN_TO_ZH[key]) return EN_TO_ZH[key];
    let match = key.match(/^Delete project "(.+)"\? This cannot be undone\.$/);
    if (match) return "确定删除项目“" + match[1] + "”吗？此操作无法撤销。";
    match = key.match(/^Delete "(.+)"\? This cannot be undone\.$/);
    if (match) return "确定删除“" + match[1] + "”吗？此操作无法撤销。";
    match = key.match(/^No LoRAs match "(.+)"$/);
    if (match) return "没有匹配“" + match[1] + "”的 LoRA";
    return value;
  }
  if (ZH_TO_EN[key]) return ZH_TO_EN[key];
  return value;
}

function translatePreservingSpace(value: string, locale: Locale): string {
  const translated = translateCore(value, locale);
  if (translated === value || normalize(translated) === normalize(value)) return value;
  const leading = value.match(/^\s*/)?.[0] ?? "";
  const trailing = value.match(/\s*$/)?.[0] ?? "";
  return leading + normalize(translated) + trailing;
}

const textSources = new WeakMap<Text, string>();
const attributeSources = new WeakMap<Element, Map<string, string>>();
const translatedAttributes = ["placeholder", "title", "aria-label", "aria-description"];

function processText(node: Text, locale: Locale): void {
  const raw = node.nodeValue ?? "";
  if (!raw.trim() || node.parentElement?.closest("textarea, input, [contenteditable='true'], [data-locale-ignore]")) return;

  const stored = textSources.get(node);
  const storedZh = stored === undefined ? undefined : translatePreservingSpace(stored, "zh-CN");
  const source = stored !== undefined && raw === storedZh ? stored : raw;
  const translated = translatePreservingSpace(source, locale);

  if (translated !== raw) {
    textSources.set(node, source);
    node.nodeValue = translated;
  } else if (locale === "en" && stored !== undefined && raw === storedZh) {
    textSources.delete(node);
  } else if (stored !== undefined && raw !== storedZh && raw !== stored) {
    textSources.delete(node);
  }
}

function processElement(element: Element, locale: Locale): void {
  if (element.closest("[data-locale-ignore]")) return;
  let sources = attributeSources.get(element);
  for (const name of translatedAttributes) {
    const raw = element.getAttribute(name);
    if (raw === null) continue;
    const stored = sources?.get(name);
    const storedZh = stored === undefined ? undefined : translateCore(stored, "zh-CN");
    const source = stored !== undefined && raw === storedZh ? stored : raw;
    const translated = translateCore(source, locale);
    if (translated !== raw) {
      if (!sources) {
        sources = new Map<string, string>();
        attributeSources.set(element, sources);
      }
      sources.set(name, source);
      element.setAttribute(name, translated);
    } else if (locale === "en" && stored !== undefined && raw === storedZh) {
      sources?.delete(name);
    } else if (stored !== undefined && raw !== storedZh && raw !== stored) {
      sources?.delete(name);
    }
  }
}

function localizeTree(root: Node, locale: Locale): void {
  if (root.nodeType === Node.TEXT_NODE) {
    processText(root as Text, locale);
    return;
  }
  if (root.nodeType === Node.ELEMENT_NODE) {
    const element = root as Element;
    processElement(element, locale);
    if (element.closest("[data-locale-ignore]")) return;
  }

  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let node = walker.nextNode();
  while (node) {
    processText(node as Text, locale);
    node = walker.nextNode();
  }
  if (root.nodeType === Node.ELEMENT_NODE) {
    const element = root as Element;
    processElement(element, locale);
    element.querySelectorAll("*").forEach((child) => processElement(child, locale));
  }
}

export function LocaleProvider({ children }: { children: ReactNode }) {
  const [locale, setLocale] = useState<Locale>("zh-CN");

  useEffect(() => {
    const saved = window.localStorage.getItem("ai-movie-studio-locale");
    if (saved === "en" || saved === "zh-CN") setLocale(saved);
  }, []);

  useEffect(() => {
    document.documentElement.lang = locale;
    window.localStorage.setItem("ai-movie-studio-locale", locale);
    if (!document.body) return;

    localizeTree(document.body, locale);
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        if (record.type === "characterData" && record.target.nodeType === Node.TEXT_NODE) {
          processText(record.target as Text, locale);
        } else if (record.type === "attributes" && record.target.nodeType === Node.ELEMENT_NODE) {
          processElement(record.target as Element, locale);
        } else if (record.type === "childList") {
          record.addedNodes.forEach((node) => localizeTree(node, locale));
        }
      }
    });
    observer.observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: translatedAttributes,
    });

    const nativeConfirm = window.confirm.bind(window);
    const nativeAlert = window.alert.bind(window);
    window.confirm = (message) => nativeConfirm(translateCore(String(message), locale));
    window.alert = (message) => nativeAlert(translateCore(String(message), locale));

    return () => {
      observer.disconnect();
      window.confirm = nativeConfirm;
      window.alert = nativeAlert;
    };
  }, [locale]);

  return (
    <LocaleContext.Provider value={{ locale, setLocale }}>
      {children}
    </LocaleContext.Provider>
  );
}

export function useStudioLocale(): Locale {
  return useContext(LocaleContext).locale;
}

export function LocaleSwitcher() {
  const { locale, setLocale } = useContext(LocaleContext);
  const nextLocale: Locale = locale === "zh-CN" ? "en" : "zh-CN";
  return (
    <button
      type="button"
      data-locale-ignore
      onClick={() => setLocale(nextLocale)}
      title={locale === "zh-CN" ? "Switch to English" : "切换到中文"}
      aria-label={locale === "zh-CN" ? "Switch to English" : "切换到中文"}
      className="shrink-0 px-2.5 py-1.5 rounded-lg border border-studio-border bg-studio-panel text-xs text-studio-muted hover:text-studio-text hover:border-studio-accent/40 transition-colors"
    >
      {locale === "zh-CN" ? "EN" : "中文"}
    </button>
  );
}
