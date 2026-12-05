"use client";

import { useEffect, useMemo, useState } from "react";
import { ArrowDown, ArrowUp, CheckCircle2, Link2, Loader2, Plus, Save, X } from "lucide-react";
import {
  fetchReferencePackage,
  saveReferencePackage,
  validateReferencePackage,
  type AssetResponse,
  type ReferenceKind,
  type ReferencePackage,
  type ReferencePackageEntry,
  type ReferenceOperation,
  type ShotResponse,
} from "@/lib/api";

const KINDS: Array<{ value: ReferenceKind; label: string }> = [
  { value: "character", label: "角色" },
  { value: "location", label: "地点" },
  { value: "prop", label: "道具" },
  { value: "style", label: "风格" },
  { value: "first_frame", label: "首帧" },
  { value: "last_frame", label: "尾帧" },
  { value: "motion", label: "运动参考" },
];

function newId() {
  return `ref-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function kindLabel(kind: ReferenceKind) {
  return KINDS.find((item) => item.value === kind)?.label || kind;
}

function mediaTypeFor(kind: ReferenceKind): "image" | "video" {
  return kind === "motion" ? "video" : "image";
}

export function ReferencePackagePanel({
  projectId,
  shotId,
  assets,
  allShots,
  imageDriverId,
  videoDriverId,
  onUseImageReferences,
}: {
  projectId: string;
  shotId: string;
  assets: AssetResponse[];
  allShots: ShotResponse[];
  imageDriverId: string;
  videoDriverId: string;
  onUseImageReferences: (paths: string[]) => void;
}) {
  const [pkg, setPkg] = useState<ReferencePackage | null>(null);
  const [entries, setEntries] = useState<ReferencePackageEntry[]>([]);
  const [revision, setRevision] = useState(0);
  const [kind, setKind] = useState<ReferenceKind>("character");
  const [path, setPath] = useState("");
  const [label, setLabel] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [validation, setValidation] = useState<ReferencePackage["validation"]>(null);

  const candidates = useMemo(() => {
    const result: Array<{ path: string; label: string; mediaType: "image" | "video" }> = [];
    for (const asset of assets) {
      if (asset.primary_image) result.push({ path: asset.primary_image, label: `素材 · ${asset.name}`, mediaType: "image" });
    }
    for (const shot of allShots) {
      if (shot.frame_image_path) result.push({ path: shot.frame_image_path, label: `镜头首帧 · ${shot.name}`, mediaType: "image" });
      if (shot.video_clip_path) result.push({ path: shot.video_clip_path, label: `镜头视频 · ${shot.name}`, mediaType: "video" });
    }
    return result.filter((candidate, index, list) => list.findIndex((item) => item.path === candidate.path) === index);
  }, [assets, allShots]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    void fetchReferencePackage(projectId, shotId).then((payload) => {
      if (!active) return;
      setPkg(payload);
      setEntries(payload.entries);
      setRevision(payload.revision);
    }).catch((err) => {
      if (active) setError(err instanceof Error ? err.message : "无法加载参考包");
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [projectId, shotId]);

  const addEntry = () => {
    const trimmed = path.trim();
    if (!trimmed) {
      setError("请先选择或填写参考路径");
      return;
    }
    if (entries.some((entry) => entry.path === trimmed)) {
      setError("同一参考路径不能在包内重复添加");
      return;
    }
    setEntries((current) => [...current, {
      id: newId(), kind, path: trimmed, label: label.trim() || kindLabel(kind),
      asset_id: null, media_type: mediaTypeFor(kind),
    }]);
    setPath("");
    setLabel("");
    setError(null);
  };

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const payload = await saveReferencePackage(projectId, shotId, entries, revision);
      setPkg(payload);
      setEntries(payload.entries);
      setRevision(payload.revision);
      setValidation(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存参考包失败");
    } finally {
      setBusy(false);
    }
  };

  const validate = async (operation: ReferenceOperation, driverId: string) => {
    if (!driverId) {
      setError(`没有可用的${operation === "image" ? "图片" : "视频"}驱动`);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const payload = await validateReferencePackage(projectId, shotId, driverId, operation);
      setPkg(payload);
      setValidation(payload.validation);
    } catch (err) {
      setError(err instanceof Error ? err.message : "参考包校验失败");
    } finally {
      setBusy(false);
    }
  };

  const move = (index: number, direction: -1 | 1) => {
    const target = index + direction;
    if (target < 0 || target >= entries.length) return;
    setEntries((current) => {
      const next = [...current];
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
    setValidation(null);
  };

  const useForImage = () => {
    const paths = [
      ...entries.filter((entry) => entry.kind !== "motion").map((entry) => entry.path),
    ];
    onUseImageReferences(paths);
  };

  return (
    <div className="rounded-lg border border-studio-border bg-studio-panel p-3">
      <div className="mb-2 flex items-center justify-between">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold"><Link2 className="h-3.5 w-3.5 text-studio-accent" />多图参考包</h3>
        <span className="text-[10px] text-studio-muted">{entries.length} 项 · v{revision}</span>
      </div>
      <p className="mb-2 text-[10px] text-studio-muted">按列表顺序提交角色、地点、道具、风格、首尾帧和运动参考；先校验驱动能力，再提交生成。</p>

      {loading ? <div className="flex items-center gap-1.5 text-[10px] text-studio-muted"><Loader2 className="h-3 w-3 animate-spin" />加载中…</div> : (
        <>
          <div className="space-y-1">
            {entries.map((entry, index) => (
              <div key={entry.id} className="flex items-center gap-1.5 rounded-md border border-studio-border bg-studio-bg px-2 py-1">
                <span className="w-5 text-[10px] text-studio-muted">{index + 1}</span>
                <select value={entry.kind} onChange={(event) => { const nextKind = event.target.value as ReferenceKind; setEntries((current) => current.map((item) => item.id === entry.id ? { ...item, kind: nextKind, media_type: mediaTypeFor(nextKind) } : item)); setValidation(null); }} className="w-24 rounded border border-studio-border bg-studio-panel px-1 py-0.5 text-[10px]">
                  {KINDS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
                </select>
                <span className="min-w-0 flex-1 truncate text-[10px]" title={entry.path}>{entry.label || entry.path}</span>
                <span className="max-w-40 truncate text-[9px] text-studio-muted" title={entry.path}>{entry.path}</span>
                <button type="button" onClick={() => move(index, -1)} disabled={index === 0} className="rounded p-0.5 text-studio-muted hover:text-studio-text disabled:opacity-30" title="上移"><ArrowUp className="h-3 w-3" /></button>
                <button type="button" onClick={() => move(index, 1)} disabled={index === entries.length - 1} className="rounded p-0.5 text-studio-muted hover:text-studio-text disabled:opacity-30" title="下移"><ArrowDown className="h-3 w-3" /></button>
                <button type="button" onClick={() => { setEntries((current) => current.filter((item) => item.id !== entry.id)); setValidation(null); }} className="rounded p-0.5 text-studio-danger hover:bg-studio-danger/10" title="移除"><X className="h-3 w-3" /></button>
              </div>
            ))}
            {entries.length === 0 && <p className="rounded-md border border-dashed border-studio-border py-3 text-center text-[10px] text-studio-muted">尚未配置参考项</p>}
          </div>

          <div className="mt-2 grid grid-cols-1 gap-1.5 md:grid-cols-[auto_auto_1fr_auto]">
            <select value={kind} onChange={(event) => setKind(event.target.value as ReferenceKind)} className="rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[10px]">{KINDS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select>
            <select defaultValue="" onChange={(event) => { const candidate = candidates.find((item) => item.path === event.target.value); if (candidate) { setPath(candidate.path); setLabel(candidate.label); } }} className="rounded border border-studio-border bg-studio-bg px-1.5 py-1 text-[10px]">
              <option value="">选择现有素材/结果…</option>
              {candidates.map((candidate) => <option key={candidate.path} value={candidate.path}>{candidate.label} · {candidate.mediaType}</option>)}
            </select>
            <input value={path} onChange={(event) => setPath(event.target.value)} placeholder="或填写 /assets/... 路径" className="min-w-0 rounded border border-studio-border bg-studio-bg px-2 py-1 text-[10px]" />
            <button type="button" onClick={addEntry} className="flex items-center justify-center gap-1 rounded border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:text-studio-text"><Plus className="h-3 w-3" />加入</button>
          </div>
          <input value={label} onChange={(event) => setLabel(event.target.value)} placeholder="可选：参考项名称" className="mt-1.5 w-full rounded border border-studio-border bg-studio-bg px-2 py-1 text-[10px]" />

          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <button type="button" onClick={() => void save()} disabled={busy} className="flex items-center gap-1 rounded bg-studio-accent px-2.5 py-1 text-[10px] text-white disabled:opacity-40"><Save className="h-3 w-3" />保存顺序</button>
            <button type="button" onClick={() => void validate("image", imageDriverId)} disabled={busy} className="rounded border border-studio-border px-2.5 py-1 text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40">校验图片 · {imageDriverId || "无驱动"}</button>
            <button type="button" onClick={() => void validate("video", videoDriverId)} disabled={busy} className="rounded border border-studio-border px-2.5 py-1 text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40">校验视频 · {videoDriverId || "无驱动"}</button>
            <button type="button" onClick={useForImage} disabled={entries.every((entry) => entry.kind === "motion")} className="rounded border border-studio-border px-2.5 py-1 text-[10px] text-studio-muted hover:text-studio-text disabled:opacity-40">用于图片生成</button>
            {busy && <Loader2 className="h-3 w-3 animate-spin text-studio-muted" />}
          </div>

          {validation && (
            <div className={`mt-2 rounded-md border p-2 text-[10px] ${validation.valid ? "border-studio-success/40 bg-studio-success/10" : "border-studio-danger/40 bg-studio-danger/10"}`}>
              <div className="flex items-center gap-1.5 font-medium">{validation.valid ? <CheckCircle2 className="h-3 w-3 text-studio-success" /> : <X className="h-3 w-3 text-studio-danger" />} {validation.driver_name} · {validation.operation} · {validation.counts.total_references} 个参考</div>
              {validation.errors.map((message) => <div key={message} className="mt-1 text-studio-danger">{message}</div>)}
              {validation.warnings.map((message) => <div key={message} className="mt-1 text-amber-400">{message}</div>)}
            </div>
          )}
          {error && <p role="alert" className="mt-2 rounded bg-studio-danger/10 p-1.5 text-[10px] text-studio-danger">{error}</p>}
        </>
      )}
    </div>
  );
}
