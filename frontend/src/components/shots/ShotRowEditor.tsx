"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUpDown,
  Copy,
  Loader2,
  Plus,
  Save,
  Trash2,
  X,
} from "lucide-react";
import {
  bulkUpdateShotRows,
  createShot,
  deleteShot,
  fetchShotRows,
  reorderShots,
  updateShot,
  type ShotReviewStatus,
  type ShotRow,
  type ShotRowColor,
} from "@/lib/api";

type SceneLike = { id: string; name?: string };
type BulkField = "shotType" | "duration" | "prompt" | "color" | "review";

const SHOT_TYPES = [
  "wide", "medium", "close_up", "extreme_close_up", "over_the_shoulder",
  "establishing", "subsequent", "insert", "pov", "aerial", "two_shot",
];
const COLORS: Array<{ value: ShotRowColor; label: string }> = [
  { value: "none", label: "无标记" },
  { value: "red", label: "红" },
  { value: "amber", label: "黄" },
  { value: "green", label: "绿" },
  { value: "blue", label: "蓝" },
  { value: "purple", label: "紫" },
];
const REVIEWS: Array<{ value: ShotReviewStatus; label: string }> = [
  { value: "unreviewed", label: "未审核" },
  { value: "in_review", label: "审核中" },
  { value: "approved", label: "已通过" },
  { value: "needs_changes", label: "需修改" },
  { value: "rejected", label: "已拒绝" },
];
const COLOR_CLASSES: Record<ShotRowColor, string> = {
  none: "border-studio-border",
  red: "border-red-400/80",
  amber: "border-amber-400/80",
  green: "border-emerald-400/80",
  blue: "border-sky-400/80",
  purple: "border-purple-400/80",
};

export function ShotRowEditor({
  projectId,
  selectedSceneId,
  scenes,
  onClose,
  onRefresh,
}: {
  projectId: string;
  selectedSceneId: string | null;
  scenes: SceneLike[];
  onClose: () => void;
  onRefresh: () => Promise<void>;
}) {
  const [rows, setRows] = useState<ShotRow[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [enabled, setEnabled] = useState<Record<BulkField, boolean>>({
    shotType: false, duration: false, prompt: false, color: false, review: false,
  });
  const [bulkShotType, setBulkShotType] = useState("medium");
  const [bulkDuration, setBulkDuration] = useState("5");
  const [bulkPrompt, setBulkPrompt] = useState("");
  const [bulkColor, setBulkColor] = useState<ShotRowColor>("none");
  const [bulkReview, setBulkReview] = useState<ShotReviewStatus>("unreviewed");

  const sceneName = useCallback((sceneId: string | null) => {
    if (!sceneId) return "未分配场景";
    return scenes.find((scene) => scene.id === sceneId)?.name || sceneId;
  }, [scenes]);

  const load = useCallback(async () => {
    setError(null);
    try {
      const payload = await fetchShotRows(projectId);
      setRows(payload.rows);
      setSelectedIds((current) => current.filter((id) => payload.rows.some((row) => row.shot.id === id)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "无法加载分镜行");
    }
  }, [projectId]);

  useEffect(() => { void load(); }, [load]);

  const allSelected = rows.length > 0 && selectedIds.length === rows.length;
  const selectedRows = useMemo(
    () => rows.filter((row) => selectedIds.includes(row.shot.id)),
    [rows, selectedIds],
  );

  const toggleSelected = (shotId: string) => {
    setSelectedIds((current) => current.includes(shotId)
      ? current.filter((id) => id !== shotId)
      : [...current, shotId]);
  };

  const toggleAll = () => {
    setSelectedIds(allSelected ? [] : rows.map((row) => row.shot.id));
  };

  const updateSingle = async (shotId: string, update: Record<string, unknown>) => {
    setBusy(true);
    setError(null);
    try {
      const payload = await bulkUpdateShotRows(projectId, { shot_ids: [shotId], ...update });
      setRows(payload.rows);
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "无法保存分镜行");
    } finally {
      setBusy(false);
    }
  };

  const applyBulk = async () => {
    if (selectedIds.length === 0) {
      setError("请先选择至少一个镜头");
      return;
    }
    const request: {
      shot_ids: string[];
      shot_type?: string;
      duration_seconds?: number;
      prompt?: string;
      color?: ShotRowColor;
      review_status?: ShotReviewStatus;
    } = { shot_ids: selectedIds };
    if (enabled.shotType) request.shot_type = bulkShotType;
    if (enabled.duration) {
      const duration = Number(bulkDuration);
      if (!Number.isFinite(duration) || duration < 1 || duration > 30) {
        setError("时长必须在 1～30 秒之间");
        return;
      }
      request.duration_seconds = duration;
    }
    if (enabled.prompt) request.prompt = bulkPrompt;
    if (enabled.color) request.color = bulkColor;
    if (enabled.review) request.review_status = bulkReview;
    if (Object.keys(request).length === 1) {
      setError("请勾选至少一个要批量修改的字段");
      return;
    }

    setBusy(true);
    setError(null);
    try {
      const payload = await bulkUpdateShotRows(projectId, request);
      setRows(payload.rows);
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "批量修改失败");
    } finally {
      setBusy(false);
    }
  };

  const sortRows = async (mode: "scene" | "name" | "sequence") => {
    const next = [...rows].sort((left, right) => {
      if (mode === "scene") {
        const sceneCompare = sceneName(left.shot.scene_id).localeCompare(sceneName(right.shot.scene_id), "zh-CN");
        if (sceneCompare !== 0) return sceneCompare;
      }
      if (mode === "name") {
        const nameCompare = left.shot.name.localeCompare(right.shot.name, "zh-CN");
        if (nameCompare !== 0) return nameCompare;
      }
      return (left.shot.sequence_order ?? 0) - (right.shot.sequence_order ?? 0);
    });
    if (mode === "sequence") {
      next.sort((left, right) => (left.shot.sequence_order ?? 0) - (right.shot.sequence_order ?? 0));
    }
    setBusy(true);
    setError(null);
    try {
      await reorderShots(projectId, next.map((row) => row.shot.id));
      await load();
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "排序失败");
    } finally {
      setBusy(false);
    }
  };

  const createNew = async () => {
    const sceneId = selectedSceneId || rows.find((row) => row.shot.scene_id)?.shot.scene_id;
    if (!sceneId) {
      setError("新镜头需要先选择一个场景");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await createShot(projectId, "新镜头", "", sceneId, "medium");
      await load();
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "新建镜头失败");
    } finally {
      setBusy(false);
    }
  };

  const duplicateSelected = async () => {
    if (selectedRows.length === 0) {
      setError("请先选择要复制的镜头");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      for (const row of selectedRows) {
        const shot = row.shot;
        const duplicate = await createShot(
          projectId,
          `${shot.name} (copy)`,
          shot.description || "",
          shot.scene_id || undefined,
          shot.shot_type,
          shot.hidden,
          shot.assets,
          shot.script_breakdown_index ?? undefined,
          shot.camera_movement,
          shot.planned_video_duration_seconds,
        );
        await updateShot(projectId, duplicate.id, {
          frame_image_path: shot.frame_image_path,
          angle_images: shot.angle_images,
          video_clip_path: shot.video_clip_path,
          video_takes: shot.video_takes,
          audio_clip_path: shot.audio_clip_path,
          last_frame_path: shot.last_frame_path,
          status: shot.status,
          generation_recipe: shot.generation_recipe,
        });
      }
      setSelectedIds([]);
      await load();
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "复制镜头失败");
    } finally {
      setBusy(false);
    }
  };

  const deleteSelected = async () => {
    if (selectedRows.length === 0) {
      setError("请先选择要删除的镜头");
      return;
    }
    if (!confirm(`确定删除选中的 ${selectedRows.length} 个镜头吗？`)) return;
    setBusy(true);
    setError(null);
    try {
      for (const row of selectedRows) await deleteShot(projectId, row.shot.id);
      setSelectedIds([]);
      await load();
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除镜头失败");
    } finally {
      setBusy(false);
    }
  };

  const setFieldEnabled = (field: BulkField) => {
    setEnabled((current) => ({ ...current, [field]: !current[field] }));
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
      <div className="flex h-[92vh] w-[min(1500px,96vw)] flex-col overflow-hidden rounded-2xl border border-studio-border bg-studio-bg shadow-2xl">
        <div className="flex items-center justify-between border-b border-studio-border px-5 py-3">
          <div>
            <h3 className="text-sm font-semibold">Shot row editor · 分镜行编辑</h3>
            <p className="mt-0.5 text-xs text-studio-muted">
              {rows.length} 个镜头 · 已选 {selectedIds.length} 个 · 结果和来源配方按 shot ID 保留
            </p>
          </div>
          <button type="button" onClick={onClose} className="rounded-lg p-2 text-studio-muted hover:bg-studio-panel hover:text-studio-text" title="关闭">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2 border-b border-studio-border bg-studio-panel/50 px-5 py-3">
          <button type="button" onClick={createNew} disabled={busy} className="flex items-center gap-1.5 rounded-lg bg-studio-accent px-3 py-1.5 text-xs text-white disabled:opacity-40">
            <Plus className="h-3.5 w-3.5" /> 新建
          </button>
          <button type="button" onClick={duplicateSelected} disabled={busy || selectedIds.length === 0} className="flex items-center gap-1.5 rounded-lg border border-studio-border px-3 py-1.5 text-xs text-studio-muted hover:text-studio-text disabled:opacity-40">
            <Copy className="h-3.5 w-3.5" /> 复制选中
          </button>
          <button type="button" onClick={deleteSelected} disabled={busy || selectedIds.length === 0} className="flex items-center gap-1.5 rounded-lg border border-studio-border px-3 py-1.5 text-xs text-studio-muted hover:border-studio-danger/60 hover:text-studio-danger disabled:opacity-40">
            <Trash2 className="h-3.5 w-3.5" /> 删除选中
          </button>
          <span className="mx-1 h-5 w-px bg-studio-border" />
          <span className="text-[11px] text-studio-muted">排序</span>
          <button type="button" onClick={() => void sortRows("sequence")} disabled={busy} className="rounded-md border border-studio-border px-2 py-1 text-[11px] text-studio-muted hover:text-studio-text">原顺序</button>
          <button type="button" onClick={() => void sortRows("scene")} disabled={busy} className="rounded-md border border-studio-border px-2 py-1 text-[11px] text-studio-muted hover:text-studio-text">按场景</button>
          <button type="button" onClick={() => void sortRows("name")} disabled={busy} className="flex items-center gap-1 rounded-md border border-studio-border px-2 py-1 text-[11px] text-studio-muted hover:text-studio-text"><ArrowUpDown className="h-3 w-3" />按名称</button>
        </div>

        <div className="grid grid-cols-1 gap-2 border-b border-studio-border px-5 py-3 xl:grid-cols-[auto_1fr_1fr_2fr_1fr]">
          <div className="flex items-center gap-2 text-xs text-studio-muted">
            <input type="checkbox" checked={allSelected} onChange={toggleAll} /> 全选
          </div>
          <label className="flex items-center gap-2 text-xs">
            <input type="checkbox" checked={enabled.shotType} onChange={() => setFieldEnabled("shotType")} />
            <span className="text-studio-muted">镜头类型</span>
            <select value={bulkShotType} onChange={(event) => setBulkShotType(event.target.value)} disabled={!enabled.shotType} className="min-w-0 flex-1 rounded-md border border-studio-border bg-studio-bg px-2 py-1 text-xs disabled:opacity-40">
              {SHOT_TYPES.map((type) => <option key={type} value={type}>{type}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-2 text-xs">
            <input type="checkbox" checked={enabled.duration} onChange={() => setFieldEnabled("duration")} />
            <span className="text-studio-muted">时长</span>
            <input type="number" min={1} max={30} step={0.5} value={bulkDuration} onChange={(event) => setBulkDuration(event.target.value)} disabled={!enabled.duration} className="w-20 rounded-md border border-studio-border bg-studio-bg px-2 py-1 text-xs disabled:opacity-40" /> 秒
          </label>
          <label className="flex min-w-0 items-center gap-2 text-xs">
            <input type="checkbox" checked={enabled.prompt} onChange={() => setFieldEnabled("prompt")} />
            <span className="shrink-0 text-studio-muted">提示词</span>
            <input value={bulkPrompt} onChange={(event) => setBulkPrompt(event.target.value)} disabled={!enabled.prompt} placeholder="批量替换当前提示词" className="min-w-0 flex-1 rounded-md border border-studio-border bg-studio-bg px-2 py-1 text-xs disabled:opacity-40" />
          </label>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <label className="flex items-center gap-1.5"><input type="checkbox" checked={enabled.color} onChange={() => setFieldEnabled("color")} /><span className="text-studio-muted">颜色</span><select value={bulkColor} onChange={(event) => setBulkColor(event.target.value as ShotRowColor)} disabled={!enabled.color} className="rounded-md border border-studio-border bg-studio-bg px-2 py-1 text-xs disabled:opacity-40">{COLORS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
            <label className="flex items-center gap-1.5"><input type="checkbox" checked={enabled.review} onChange={() => setFieldEnabled("review")} /><span className="text-studio-muted">审核</span><select value={bulkReview} onChange={(event) => setBulkReview(event.target.value as ShotReviewStatus)} disabled={!enabled.review} className="rounded-md border border-studio-border bg-studio-bg px-2 py-1 text-xs disabled:opacity-40">{REVIEWS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
            <button type="button" onClick={() => void applyBulk()} disabled={busy || selectedIds.length === 0} className="ml-auto flex items-center gap-1.5 rounded-lg bg-studio-accent px-3 py-1.5 text-xs text-white disabled:opacity-40"><Save className="h-3.5 w-3.5" />应用到选中</button>
          </div>
        </div>

        {error && <div role="alert" className="mx-5 mt-3 rounded-lg border border-studio-danger/40 bg-studio-danger/10 px-3 py-2 text-xs text-studio-danger">{error}</div>}

        <div className="min-h-0 flex-1 overflow-auto px-5 py-3">
          <table className="w-full min-w-[1050px] border-separate border-spacing-y-1 text-xs">
            <thead className="sticky top-0 z-10 bg-studio-bg text-left text-[10px] uppercase text-studio-muted">
              <tr>
                <th className="w-8 px-2 py-2"><input type="checkbox" checked={allSelected} onChange={toggleAll} /></th>
                <th className="w-12 px-2 py-2">#</th>
                <th className="min-w-[180px] px-2 py-2">镜头</th>
                <th className="min-w-[260px] px-2 py-2">提示词</th>
                <th className="w-36 px-2 py-2">类型</th>
                <th className="w-24 px-2 py-2">时长</th>
                <th className="w-28 px-2 py-2">颜色</th>
                <th className="w-32 px-2 py-2">审核</th>
                <th className="w-28 px-2 py-2">结果</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => {
                const shot = row.shot;
                return (
                  <tr key={shot.id} className={`border-l-2 bg-studio-panel/60 ${COLOR_CLASSES[row.color]}`}>
                    <td className="px-2 py-2 align-top"><input type="checkbox" checked={selectedIds.includes(shot.id)} onChange={() => toggleSelected(shot.id)} /></td>
                    <td className="px-2 py-2 align-top text-studio-muted">{index + 1}</td>
                    <td className="px-2 py-2 align-top">
                      <div className="font-medium text-studio-text">{shot.name}</div>
                      <div className="mt-0.5 truncate text-[10px] text-studio-muted">{sceneName(shot.scene_id)} · v{row.source_version}</div>
                    </td>
                    <td className="max-w-[360px] px-2 py-2 align-top"><div className="line-clamp-2 text-studio-muted" title={row.prompt}>{row.prompt || "（空提示词）"}</div></td>
                    <td className="px-2 py-2 align-top">
                      <select value={shot.shot_type} onChange={(event) => void updateSingle(shot.id, { shot_type: event.target.value })} disabled={busy} className="w-full rounded-md border border-studio-border bg-studio-bg px-2 py-1 text-[11px] disabled:opacity-40">
                        {SHOT_TYPES.map((type) => <option key={type} value={type}>{type}</option>)}
                      </select>
                    </td>
                    <td className="px-2 py-2 align-top text-studio-muted">{shot.planned_video_duration_seconds ?? "—"}{shot.planned_video_duration_seconds != null ? "s" : ""}</td>
                    <td className="px-2 py-2 align-top"><select value={row.color} onChange={(event) => void updateSingle(shot.id, { color: event.target.value as ShotRowColor })} disabled={busy} className="w-full rounded-md border border-studio-border bg-studio-bg px-2 py-1 text-[11px] disabled:opacity-40">{COLORS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></td>
                    <td className="px-2 py-2 align-top"><select value={row.review_status} onChange={(event) => void updateSingle(shot.id, { review_status: event.target.value as ShotReviewStatus })} disabled={busy} className="w-full rounded-md border border-studio-border bg-studio-bg px-2 py-1 text-[11px] disabled:opacity-40">{REVIEWS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></td>
                    <td className="px-2 py-2 align-top text-[10px] text-studio-muted">
                      <div>{shot.frame_image_path ? "帧" : "—"} {shot.video_clip_path ? "· 视频" : ""}</div>
                      <div className="mt-0.5">{shot.status}</div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {rows.length === 0 && !busy && <div className="py-16 text-center text-xs text-studio-muted">还没有分镜。可以用上方“新建”创建。</div>}
          {busy && <div className="flex items-center justify-center gap-2 py-4 text-xs text-studio-muted"><Loader2 className="h-4 w-4 animate-spin" />正在保存…</div>}
        </div>

        <div className="flex items-center justify-between border-t border-studio-border px-5 py-3 text-[11px] text-studio-muted">
          <span>类型/颜色/审核可直接改；提示词和时长支持勾选后批量应用。</span>
          <div className="flex items-center gap-2"><ArrowDown className="h-3 w-3 opacity-0" /><span>生成结果不会因行编辑被清空</span></div>
        </div>
      </div>
    </div>
  );
}
