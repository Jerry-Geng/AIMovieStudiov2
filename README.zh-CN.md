# AI Movie Studio 2 · Local Workbench（简体中文）

[English README](README.md) · [上游项目](https://github.com/Heroesjouney/AIMovieStudiov2)

这是 AI Movie Studio 2 的本地工作台 fork。上游提供项目、场景与镜头管理，ComfyUI 和云端生成驱动、参考图连续性、音频工具及时间线等基础能力。本 fork 面向自托管制作流程，逐步加入中文界面与更完整的剧本到成片编排。

安装和上游已有功能的使用说明，请先看 [README.md](README.md)。

## 当前状态

- 自定义开发分支：`local-workbench`
- 上游远程：`upstream` → `Heroesjouney/AIMovieStudiov2`
- Fork 远程：`origin` → `Jerry-Geng/AIMovieStudiov2`
- 已增加简体中文界面切换，默认中文，可切回英文。
- 已有剧本导入与场景/镜头拆解展示；可按项目或单场戏批量创建可编辑的草稿镜头，重复执行会跳过匹配项且不会自动生成图片。镜头生成和素材整理仍需要人工审核与操作。
- 新增全剧分镜帧/视频队列：按场次和镜头顺序串行调度，支持暂停、继续、失败项重试；运行中的队列可在服务重启后恢复，失败镜头可直接跳转到对应场次并选中镜头进行查看和返工。
- 新增项目空间画布：自动显示素材、场景与镜头关系；可拖排节点、添加便笺和手动连线，布局按项目自动保存，并可从画布跳回原编辑器。
- 已有多轨时间线、音频工具、MP4 渲染及 EDL/XML 导出。
- 分镜帧和场景视频均支持按镜头顺序串行生成、暂停/续跑和失败重试；视频队列只处理已有分镜图且尚无视频 take 的镜头。LTX Video 2.3 与 MiniMax H3 可选择“原生”或“快速草稿”分辨率档，快速档会按模型工作流降低空间分辨率，档位会随服务端队列 checkpoint 保存并写入 take 元数据。快速草稿可在相机 take 卡片中逐镜头审核；原生档队列只升级已通过的草稿，并在原生 take 完成后自动将成片设为当前镜头视频。已生成片段可按镜头顺序批量追加到时间线，重复导入会跳过。分镜帧和场景视频队列由服务端串行调度，状态保存在 `backend/.state/scene_queues/`；关闭浏览器后任务继续运行，服务重启后自动恢复已登记的任务。重新打开项目时会定位到最近有未完成队列的场景，页面只负责显示进度和队列控制。普通视频与 retake 的活动任务关联元数据保存在后端 `backend/.state/video_jobs/`，长镜头的分段、T2I 进度、重试与拼接状态保存在 `backend/.state/long_take_jobs/`。逐镜头审批后进入原生档队列的流程已实现；审核通过不自动启动高成本渲染，需在场景队列中选择原生档并手动提交。MiniMax H3 的 R2V 模式会在现有用户和场景参考图后追加镜头绑定素材，并遵循驱动声明的参考图上限；实际引用路径随 take 保存。H3 普通 I2V 模板没有额外参考图槽，因此不会误报已应用绑定素材。

项目打开后，点击页头的“画布”进入空间工作区。素材、场景和镜头会按项目关系自动显示；拖动节点、添加便笺或手动连线后会自动保存。双击节点或点“打开编辑”可返回对应编辑面板。画布布局保存在项目的 `canvas.json` 中。

在分镜页选中场景后，可分别点“批量生成缺失分镜”或“批量生成缺失视频”。视频队列使用每个镜头的分镜图做 I2V，按镜头顺序一次提交一个任务；两类队列共享生成锁，避免同一浏览器会话内并发占用生成设备。队列可在当前镜头完成后暂停；状态保存在服务端，关闭浏览器后生成继续运行，服务重启后会恢复运行中的队列，已暂停队列需手动继续。打开时间线面板后，点击“导入当前场景”可将已有视频按顺序追加到时间线；该操作支持撤销，并沿用时间线自动保存。

## 本地制作工作流方向

下列内容是计划，不代表当前版本已经实现：

1. 将剧本整理为可审核的场景、角色、地点、道具和镜头表。
2. 将角色、场景和道具资产跨镜头绑定，并让提示词和参考图随时间线镜头自动继承。
3. 增加故事板预览、单镜头重拍和更细粒度的失败恢复操作。
4. 将审核通过的片段、对白和声音整理进项目时间线并输出成片。

编排层优先复用 AI Movie Studio 2 的项目、镜头、生成驱动和时间线接口；自托管模型继续通过 ComfyUI 接入。

## 在 fork 分支开发

```bash
git clone --branch local-workbench https://github.com/Jerry-Geng/AIMovieStudiov2.git
cd AIMovieStudiov2
git remote add upstream https://github.com/Heroesjouney/AIMovieStudiov2.git
git remote -v
```

## 选择性同步上游更新

先查看上游新增提交及其依赖，再把需要的提交移植到 `local-workbench`：

```bash
git fetch upstream
git switch local-workbench
git log --oneline --reverse HEAD..upstream/main
git cherry-pick <commit-sha>
git push origin local-workbench
```

如果某个提交依赖同一改动链中的其他提交，应一并评估后再移植。发生冲突时，在 fork 工作分支解决并验证，不直接覆盖正在运行的部署目录。

## 许可证与内容

本项目遵循上游的 AGPL-3.0 许可证，详见 [LICENSE](LICENSE)。请勿将模型权重、生成媒体、运行时状态或访问凭据提交到公开仓库。
