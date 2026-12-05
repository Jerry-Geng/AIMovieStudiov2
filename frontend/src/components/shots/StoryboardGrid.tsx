"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { GripVertical, Loader2, RotateCcw, Save, Trash2, X } from "lucide-react";
import {
  fetchStoryboard,
  saveStoryboard,
  undoStoryboard,
  type ShotResponse,
  type StoryboardBoard,
  type StoryboardCell,
  type StoryboardLayoutSize,
} from "@/lib/api";

export function StoryboardGrid({ projectId, shots, onClose }: {
  projectId: string;
  shots: ShotResponse[];
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [layoutSize, setLayoutSize] = useState<StoryboardLayoutSize>(9);
  const [board, setBoard] = useState<StoryboardBoard | null>(null);
  const [draftCells, setDraftCells] = useState<StoryboardCell[]>([]);
  const [draggedSlot, setDraggedSlot] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const orderedShots = useMemo(
    () => shots.filter((shot) => !shot.hidden).slice().sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0)),
    [shots],
  );
  const shotMap = useMemo(() => new Map(orderedShots.map((shot) => [shot.id, shot])), [orderedShots]);

  const loadBoard = useCallback(async (nextLayout: StoryboardLayoutSize) => {
    setLoading(true);
    setError(null);
    try {
      const next = await fetchStoryboard(projectId, nextLayout);
      setLayoutSize(next.layout_size);
      setBoard(next);
      setDraftCells(next.cells.map((cell) => ({ ...cell })));
      setDirty(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法读取故事板");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    const dialog = dialogRef.current;
    dialog?.showModal();
    void loadBoard(9);
    return () => dialog?.close();
  }, [loadBoard]);

  const close = () => {
    if (dirty && !window.confirm("当前布局尚未保存，确定放弃修改吗？")) return;
    onClose();
  };

  const updateCell = (slotId: string, shotId: string | null) => {
    setDraftCells((current) => current.map((cell) => cell.slot_id === slotId ? { ...cell, shot_id: shotId || null } : cell));
    setDirty(true);
  };

  const swapCells = (sourceSlot: string, targetSlot: string) => {
    if (sourceSlot === targetSlot) return;
    setDraftCells((current) => {
      const next = current.map((cell) => ({ ...cell }));
      const sourceIndex = next.findIndex((cell) => cell.slot_id === sourceSlot);
      const targetIndex = next.findIndex((cell) => cell.slot_id === targetSlot);
      if (sourceIndex < 0 || targetIndex < 0) return current;
      const sourceShotId = next[sourceIndex].shot_id;
      next[sourceIndex].shot_id = next[targetIndex].shot_id;
      next[targetIndex].shot_id = sourceShotId;
      return next;
    });
    setDirty(true);
  };

  const save = async () => {
    if (!board || saving) return;
    setSaving(true);
    setError(null);
    try {
      const next = await saveStoryboard(projectId, layoutSize, draftCells, board.revision);
      setBoard(next);
      setDraftCells(next.cells.map((cell) => ({ ...cell })));
      setDirty(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "保存故事板失败");
    } finally {
      setSaving(false);
    }
  };

  const undo = async () => {
    if (!board || saving || !board.can_undo) return;
    if (dirty && !window.confirm("当前有未保存布局，撤销会先放弃这些修改，继续吗？")) return;
    setSaving(true);
    setError(null);
    try {
      const next = await undoStoryboard(projectId, layoutSize, board.revision);
      setBoard(next);
      setDraftCells(next.cells.map((cell) => ({ ...cell })));
      setDirty(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "撤销故事板失败");
    } finally {
      setSaving(false);
    }
  };

  const changeLayout = (value: string) => {
    const nextLayout = Number(value) as StoryboardLayoutSize;
    if (dirty && !window.confirm("切换宫格会放弃当前未保存布局，继续吗？")) return;
    setLayoutSize(nextLayout);
    void loadBoard(nextLayout);
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="storyboard-grid-title"
      onCancel={(event) => { event.preventDefault(); close(); }}
      onClick={(event) => { if (event.target === event.currentTarget) close(); }}
      className="m-auto w-11/12 max-w-6xl overflow-hidden rounded-2xl border border-studio-border bg-studio-panel p-0 text-studio-text shadow-2xl backdrop:bg-black/65"
    >
      <div className="flex max-h-[90vh] flex-col">
        <header className="flex items-center gap-3 border-b border-studio-border px-5 py-3">
          <div className="min-w-0 flex-1">
            <h2 id="storyboard-grid-title" className="text-base font-semibold">固定故事板</h2>
            <p className="mt-0.5 text-[11px] text-studio-muted">稳定槽位 · 可重复引用镜头 · 保存后可撤销清空和重排</p>
          </div>
          <select value={layoutSize} onChange={(event) => changeLayout(event.target.value)} disabled={loading || saving}
            className="rounded-lg border border-studio-border bg-studio-bg px-2.5 py-1.5 text-xs text-studio-text">
            <option value={9}>9 格（3×3）</option>
            <option value={25}>25 格（5×5）</option>
          </select>
          <button type="button" onClick={save} disabled={!dirty || loading || saving}
            className="flex items-center gap-1.5 rounded-lg bg-studio-accent px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40">
            {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
            保存布局
          </button>
          <button type="button" onClick={undo} disabled={!board?.can_undo || loading || saving}
            className="flex items-center gap-1.5 rounded-lg border border-studio-border px-3 py-1.5 text-xs text-studio-muted hover:border-studio-accent/60 hover:text-studio-text disabled:opacity-40">
            <RotateCcw className="h-3.5 w-3.5" />
            撤销
          </button>
          <button type="button" onClick={close} className="rounded-lg border border-studio-border p-1.5 text-studio-muted hover:text-studio-text" aria-label="关闭">
            <X className="h-4 w-4" />
          </button>
        </header>
        {error && <p role="alert" className="border-b border-studio-border px-5 py-2 text-xs text-studio-danger">{error}</p>}
        <div className="min-h-0 overflow-auto p-5">
          {loading ? (
            <div className="flex min-h-80 items-center justify-center text-studio-muted"><Loader2 className="h-6 w-6 animate-spin" /></div>
          ) : (
            <div className={`mx-auto grid max-w-5xl gap-2 ${layoutSize === 9 ? "grid-cols-3" : "grid-cols-5"}`}>
              {draftCells.map((cell, index) => {
                const shot = cell.shot_id ? shotMap.get(cell.shot_id) : undefined;
                return (
                  <article key={cell.slot_id} draggable={!!cell.shot_id}
                    onDragStart={() => setDraggedSlot(cell.slot_id)}
                    onDragEnd={() => setDraggedSlot(null)}
                    onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = "move"; }}
                    onDrop={(event) => { event.preventDefault(); if (draggedSlot) swapCells(draggedSlot, cell.slot_id); setDraggedSlot(null); }}
                    className={`group overflow-hidden rounded-xl border bg-studio-bg ${draggedSlot === cell.slot_id ? "border-studio-accent opacity-50" : "border-studio-border"}`}
                  >
                    <div className="relative aspect-video overflow-hidden bg-studio-panel">
                      {shot?.frame_image_path ? (
                        <img src={shot.frame_image_path} alt={shot.name} className="h-full w-full object-cover" />
                      ) : (
                        <div className="flex h-full items-center justify-center text-[10px] text-studio-muted/60">
                          {cell.shot_id ? `镜头已删除 · ${cell.shot_id}` : "空格"}
                        </div>
                      )}
                      <span className="absolute left-1.5 top-1.5 rounded bg-black/65 px-1.5 py-0.5 text-[9px] font-semibold text-white">{index + 1}</span>
                      {cell.shot_id && <GripVertical className="absolute right-1.5 top-1.5 h-3.5 w-3.5 text-white/80 opacity-0 transition-opacity group-hover:opacity-100" />}
                    </div>
                    <div className="flex items-center gap-1 border-t border-studio-border/60 p-1.5">
                      <select value={cell.shot_id ?? ""} onChange={(event) => updateCell(cell.slot_id, event.target.value || null)}
                        className="min-w-0 flex-1 rounded border border-studio-border bg-studio-panel px-1 py-1 text-[10px] text-studio-text" aria-label={`第 ${index + 1} 格镜头`}>
                        <option value="">空格</option>
                        {cell.shot_id && !shot && <option value={cell.shot_id}>已删除：{cell.shot_id}</option>}
                        {orderedShots.map((item) => <option key={item.id} value={item.id}>{item.name || item.id}</option>)}
                      </select>
                      {cell.shot_id && <button type="button" onClick={() => updateCell(cell.slot_id, null)} className="rounded p-1 text-studio-muted hover:bg-studio-danger/20 hover:text-studio-danger" title="清空此格">
                        <Trash2 className="h-3 w-3" />
                      </button>}
                    </div>
                    <div className="truncate px-1.5 pb-1.5 text-[9px] text-studio-muted" title={shot?.id || cell.shot_id || ""}>
                      {shot?.name || cell.shot_id || "等待选择镜头"}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
        <footer className="flex items-center justify-between border-t border-studio-border px-5 py-2 text-[10px] text-studio-muted">
          <span>{dirty ? "有未保存修改" : `版本 ${board?.revision ?? 0}`} · 拖动卡片可交换位置，选择同一镜头可创建重复格</span>
          <button type="button" onClick={close} className="text-studio-accent hover:underline">完成</button>
        </footer>
      </div>
    </dialog>
  );
}
