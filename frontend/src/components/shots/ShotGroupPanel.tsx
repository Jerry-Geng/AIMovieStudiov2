"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Layers, Loader2, Play, RefreshCw, Save, X } from "lucide-react";
import {
  createShotGroup,
  createShotGroupFromStoryboard,
  fetchShotGroups,
  sortShotGroup,
  startShotGroupVideo,
  updateShotGroup,
  type ShotGroup,
  type ShotResponse,
  type StoryboardLayoutSize,
} from "@/lib/api";

export function ShotGroupPanel({ projectId, shots, videoModelId, onClose }: {
  projectId: string;
  shots: ShotResponse[];
  videoModelId: string;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [groups, setGroups] = useState<ShotGroup[]>([]);
  const [selectedGroupId, setSelectedGroupId] = useState<string | null>(null);
  const [newGroupName, setNewGroupName] = useState("新分镜组");
  const [storyboardSize, setStoryboardSize] = useState<StoryboardLayoutSize>(9);
  const [groupName, setGroupName] = useState("");
  const [orderedItemIds, setOrderedItemIds] = useState<string[]>([]);
  const [itemNames, setItemNames] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastBatchId, setLastBatchId] = useState<string | null>(null);

  const selectedGroup = useMemo(
    () => groups.find((group) => group.id === selectedGroupId) || null,
    [groups, selectedGroupId],
  );
  const shotMap = useMemo(() => new Map(shots.map((shot) => [shot.id, shot])), [shots]);
  const itemMap = useMemo(() => new Map(selectedGroup?.items.map((item) => [item.id, item]) || []), [selectedGroup]);
  const orderedItems = orderedItemIds.map((id) => itemMap.get(id)).filter((item): item is NonNullable<typeof item> => !!item);
  const imageShots = useMemo(
    () => shots.filter((shot) => !shot.hidden && shot.frame_image_path).slice().sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0)),
    [shots],
  );

  const replaceGroup = (next: ShotGroup) => {
    setGroups((current) => current.some((group) => group.id === next.id)
      ? current.map((group) => group.id === next.id ? next : group)
      : [...current, next]);
    setSelectedGroupId(next.id);
  };

  const loadGroups = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const next = await fetchShotGroups(projectId);
      setGroups(next);
      setSelectedGroupId((current) => current && next.some((group) => group.id === current) ? current : next[0]?.id || null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法读取分镜组");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    const dialog = dialogRef.current;
    dialog?.showModal();
    void loadGroups();
    return () => dialog?.close();
  }, [loadGroups]);

  useEffect(() => {
    if (!selectedGroup) {
      setGroupName("");
      setOrderedItemIds([]);
      setItemNames({});
      return;
    }
    setGroupName(selectedGroup.name);
    setOrderedItemIds(selectedGroup.items.map((item) => item.id));
    setItemNames(Object.fromEntries(selectedGroup.items.map((item) => [item.id, item.name])));
    setLastBatchId(selectedGroup.submissions.at(-1)?.queue_batch_id || null);
  }, [selectedGroup]);

  const createFromShots = async () => {
    if (!imageShots.length || busy) return;
    setBusy(true);
    setError(null);
    try {
      const next = await createShotGroup(projectId, {
        name: newGroupName.trim() || "当前分镜组",
        items: imageShots.map((shot) => ({ shot_id: shot.id, name: shot.name })),
      });
      replaceGroup(next);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "创建分镜组失败");
    } finally {
      setBusy(false);
    }
  };

  const createFromStoryboard = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const next = await createShotGroupFromStoryboard(projectId, { name: newGroupName.trim() || "故事板分镜组", layout_size: storyboardSize });
      replaceGroup(next);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "从故事板切分失败");
    } finally {
      setBusy(false);
    }
  };

  const saveSelected = async () => {
    if (!selectedGroup || busy) return;
    setBusy(true);
    setError(null);
    try {
      replaceGroup(await updateShotGroup(projectId, selectedGroup.id, {
        name: groupName,
        ordered_item_ids: orderedItemIds,
        item_names: itemNames,
      }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "保存分镜组失败");
    } finally {
      setBusy(false);
    }
  };

  const sortSelected = async (mode: "scene" | "name") => {
    if (!selectedGroup || busy) return;
    setBusy(true);
    setError(null);
    try {
      replaceGroup(await sortShotGroup(projectId, selectedGroup.id, mode));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "排序分镜组失败");
    } finally {
      setBusy(false);
    }
  };

  const moveItem = (itemId: string, delta: -1 | 1) => {
    const index = orderedItemIds.indexOf(itemId);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= orderedItemIds.length) return;
    const next = orderedItemIds.slice();
    [next[index], next[target]] = [next[target], next[index]];
    setOrderedItemIds(next);
  };

  const generateVideo = async () => {
    if (!selectedGroup || !videoModelId || busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await startShotGroupVideo(projectId, selectedGroup.id, {
        model_id: videoModelId,
        duration_seconds: 5,
        resolution: "native",
      });
      replaceGroup(result.group);
      setLastBatchId(result.queue?.state && typeof result.queue.state === "object" && result.queue.state !== null && "batchId" in result.queue.state
        ? String(result.queue.state.batchId)
        : result.submission_id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "启动分镜组视频队列失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="shot-group-title"
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
      className="m-auto w-11/12 max-w-6xl overflow-hidden rounded-2xl border border-studio-border bg-studio-panel p-0 text-studio-text shadow-2xl backdrop:bg-black/65"
    >
      <div className="flex max-h-[90vh] min-h-[32rem] flex-col">
        <header className="flex items-center gap-3 border-b border-studio-border px-5 py-3">
          <Layers className="h-4 w-4 text-studio-accent" />
          <div className="min-w-0 flex-1">
            <h2 id="shot-group-title" className="text-base font-semibold">分镜组</h2>
            <p className="mt-0.5 text-[11px] text-studio-muted">图片顺序、镜头映射和视频提交记录统一持久化</p>
          </div>
          <button type="button" onClick={() => void loadGroups()} disabled={loading || busy} className="rounded-lg border border-studio-border p-1.5 text-studio-muted hover:text-studio-text disabled:opacity-40" title="刷新">
            <RefreshCw className={"h-4 w-4 " + (loading ? "animate-spin" : "")} />
          </button>
          <button type="button" onClick={onClose} className="rounded-lg border border-studio-border p-1.5 text-studio-muted hover:text-studio-text" aria-label="关闭">
            <X className="h-4 w-4" />
          </button>
        </header>
        {error && <p role="alert" className="border-b border-studio-border px-5 py-2 text-xs text-studio-danger">{error}</p>}
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <aside className="w-64 shrink-0 overflow-y-auto border-r border-studio-border p-3">
            <div className="mb-2 text-[10px] uppercase tracking-wider text-studio-muted">创建分镜组</div>
            <input value={newGroupName} onChange={(event) => setNewGroupName(event.target.value)} className="mb-2 w-full rounded border border-studio-border bg-studio-bg px-2 py-1.5 text-xs text-studio-text" placeholder="分镜组名称" />
            <button type="button" onClick={() => void createFromShots()} disabled={busy || !imageShots.length} className="mb-1.5 w-full rounded-lg bg-studio-accent/20 px-2 py-1.5 text-left text-[10px] text-studio-accent disabled:opacity-40">从当前分镜帧创建（{imageShots.length}）</button>
            <div className="mb-3 flex gap-1">
              <select value={storyboardSize} onChange={(event) => setStoryboardSize(Number(event.target.value) as StoryboardLayoutSize)} className="min-w-0 flex-1 rounded border border-studio-border bg-studio-bg px-1.5 py-1.5 text-[10px] text-studio-text">
                <option value={9}>9 格故事板</option><option value={25}>25 格故事板</option>
              </select>
              <button type="button" onClick={() => void createFromStoryboard()} disabled={busy} className="rounded-lg border border-studio-border px-2 py-1.5 text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40">切分</button>
            </div>
            <div className="mb-2 text-[10px] uppercase tracking-wider text-studio-muted">已有分镜组</div>
            {groups.map((group) => (
              <button key={group.id} type="button" onClick={() => setSelectedGroupId(group.id)} className={`mb-1 w-full rounded-lg border px-2 py-2 text-left ${selectedGroupId === group.id ? "border-studio-accent bg-studio-accent/10" : "border-studio-border hover:border-studio-accent/50"}`}>
                <div className="truncate text-xs font-medium">{group.name}</div>
                <div className="mt-0.5 text-[9px] text-studio-muted">{group.items.length} 项 · {group.submissions.length} 次视频提交</div>
              </button>
            ))}
            {!groups.length && !loading && <p className="text-[10px] text-studio-muted">还没有分镜组</p>}
          </aside>
          <main className="min-h-0 flex-1 overflow-y-auto p-4">
            {loading ? <div className="flex h-full items-center justify-center text-studio-muted"><Loader2 className="h-6 w-6 animate-spin" /></div> : !selectedGroup ? (
              <div className="flex h-full items-center justify-center text-xs text-studio-muted">先从镜头或故事板创建一个分镜组</div>
            ) : (
              <>
                <div className="mb-3 flex flex-wrap items-center gap-2">
                  <input value={groupName} onChange={(event) => setGroupName(event.target.value)} className="min-w-48 flex-1 rounded border border-studio-border bg-studio-bg px-2 py-1.5 text-xs text-studio-text" />
                  <button type="button" onClick={() => void sortSelected("scene")} disabled={busy} className="rounded border border-studio-border px-2 py-1.5 text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40">按场次排序</button>
                  <button type="button" onClick={() => void sortSelected("name")} disabled={busy} className="rounded border border-studio-border px-2 py-1.5 text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40">按名称排序</button>
                  <button type="button" onClick={() => void saveSelected()} disabled={busy} className="flex items-center gap-1 rounded bg-studio-accent px-2.5 py-1.5 text-[10px] text-white disabled:opacity-40"><Save className="h-3 w-3" />保存顺序/名称</button>
                  <button type="button" onClick={() => void generateVideo()} disabled={busy || !videoModelId || orderedItems.some((item) => !item.shot_id)} className="flex items-center gap-1 rounded bg-emerald-500/20 px-2.5 py-1.5 text-[10px] text-emerald-200 disabled:opacity-40"><Play className="h-3 w-3" />批量生成视频</button>
                </div>
                {!videoModelId && <p className="mb-2 text-[10px] text-amber-300">尚未选择图生视频模型。</p>}
                {orderedItems.some((item) => !item.shot_id) && <p className="mb-2 text-[10px] text-amber-300">含只有图片、尚未绑定镜头的项目，需先绑定镜头才能批量生成视频。</p>}
                <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-4">
                  {orderedItems.map((item, index) => {
                    const shot = item.shot_id ? shotMap.get(item.shot_id) : undefined;
                    return (
                      <article key={item.id} className="overflow-hidden rounded-xl border border-studio-border bg-studio-bg">
                        <div className="relative aspect-video bg-studio-panel">
                          {item.image_path ? <img src={item.image_path} alt={item.name} className="h-full w-full object-cover" /> : <div className="flex h-full items-center justify-center text-[10px] text-studio-muted">无图片预览</div>}
                          <span className="absolute left-1.5 top-1.5 rounded bg-black/65 px-1.5 py-0.5 text-[9px] text-white">{index + 1}</span>
                        </div>
                        <div className="p-1.5">
                          <input value={itemNames[item.id] || ""} onChange={(event) => setItemNames((current) => ({ ...current, [item.id]: event.target.value }))} className="w-full rounded border border-studio-border bg-studio-panel px-1.5 py-1 text-[10px] text-studio-text" />
                          <div className="mt-1 flex items-center gap-1">
                            <span className="min-w-0 flex-1 truncate text-[9px] text-studio-muted" title={item.shot_id || item.image_path || ""}>{shot?.id || item.shot_id || item.source_slot_id || "图片"}</span>
                            <button type="button" onClick={() => moveItem(item.id, -1)} disabled={index === 0} className="rounded p-1 text-studio-muted hover:text-studio-text disabled:opacity-30" title="上移"><ArrowUp className="h-3 w-3" /></button>
                            <button type="button" onClick={() => moveItem(item.id, 1)} disabled={index === orderedItems.length - 1} className="rounded p-1 text-studio-muted hover:text-studio-text disabled:opacity-30" title="下移"><ArrowDown className="h-3 w-3" /></button>
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
                {lastBatchId && <p className="mt-3 text-[10px] text-studio-accent">最近视频队列：{lastBatchId}</p>}
              </>
            )}
          </main>
        </div>
      </div>
    </dialog>
  );
}
