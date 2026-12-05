"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  Captions,
  Download,
  FileUp,
  Loader2,
  Plus,
  RefreshCw,
  Trash2,
} from "lucide-react";
import {
  correctSubtitleTiming,
  createSubtitleTrack,
  deleteSubtitleTrack,
  importSubtitleTrack,
  subtitleExportUrl,
  transcribeSubtitles,
  updateSubtitleTrack,
  updateSubtitleStyle,
  DEFAULT_SUBTITLE_STYLE,
} from "@/lib/api";
import type { SubtitleCue, SubtitleStyle, SubtitleStyleTemplate, SubtitleTrack } from "@/lib/api";
import { useStudioStore } from "@/lib/store";

interface SubtitleTrackPanelProps {
  projectId: string;
}

type CueDraft = { start: string; end: string; text: string; speaker: string };

const SUBTITLE_STYLE_PRESETS: Record<SubtitleStyleTemplate, Partial<SubtitleStyle>> = {
  classic: {},
  minimal: { backgroundOpacity: 0, outlineWidth: 0, shadowOpacity: 0.8, fontSize: 46 },
  boxed: { backgroundOpacity: 0.78, outlineWidth: 0, shadowOpacity: 0, fontSize: 46 },
  cinematic: { color: "#FFE8B0", backgroundOpacity: 0.3, outlineWidth: 2, shadowOpacity: 0.7, fontSize: 52, marginPercent: 7 },
};

function cueDraft(cue: SubtitleCue): CueDraft {
  return {
    start: String(cue.startTime),
    end: String(cue.endTime),
    text: cue.text,
    speaker: cue.speaker || "",
  };
}

function trackInput(track: SubtitleTrack) {
  return {
    name: track.name,
    language: track.language,
    source: track.source,
    enabled: track.enabled,
    cues: track.cues,
  };
}

export function SubtitleTrackPanel({ projectId }: SubtitleTrackPanelProps) {
  const { timeline, setSubtitleTracks, setSubtitleStyle, pushUndoSnapshot } = useStudioStore();
  const tracks = timeline.subtitleTracks ?? [];
  const timelineStyle = useMemo(
    () => ({ ...DEFAULT_SUBTITLE_STYLE, ...(timeline.subtitleStyle ?? {}) }),
    [timeline.subtitleStyle],
  );
  const [selectedTrackId, setSelectedTrackId] = useState<string | null>(tracks[0]?.id ?? null);
  const [nameDraft, setNameDraft] = useState("");
  const [languageDraft, setLanguageDraft] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [asrLanguage, setAsrLanguage] = useState("");
  const [asrModel, setAsrModel] = useState("large-v3");
  const [offset, setOffset] = useState("0");
  const [scale, setScale] = useState("1");
  const [cueDrafts, setCueDrafts] = useState<Record<string, CueDraft>>({});
  const [styleDraft, setStyleDraft] = useState<SubtitleStyle>(timelineStyle);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const selectedTrack = useMemo(
    () => tracks.find((track) => track.id === selectedTrackId) ?? tracks[0] ?? null,
    [selectedTrackId, tracks],
  );

  useEffect(() => {
    setStyleDraft(timelineStyle);
  }, [timelineStyle]);

  const saveStyle = async (style: SubtitleStyle) => {
    pushUndoSnapshot();
    setSubtitleStyle(style);
    setError(null);
    try {
      const saved = await updateSubtitleStyle(projectId, style);
      setStyleDraft(saved);
      setSubtitleStyle(saved);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "字幕样式保存失败");
    }
  };

  const patchStyle = (patch: Partial<SubtitleStyle>, persist = true) => {
    const next = { ...styleDraft, ...patch };
    setStyleDraft(next);
    if (persist) void saveStyle(next);
  };

  const handleTemplateChange = (template: SubtitleStyleTemplate) => {
    patchStyle({ ...SUBTITLE_STYLE_PRESETS[template], template });
  };

  useEffect(() => {
    if (!selectedTrack) {
      setSelectedTrackId(null);
      setNameDraft("");
      setLanguageDraft("");
      return;
    }
    setSelectedTrackId(selectedTrack.id);
    setNameDraft(selectedTrack.name);
    setLanguageDraft(selectedTrack.language);
  }, [selectedTrack?.id, selectedTrack?.name, selectedTrack?.language]);

  const replaceTrack = (track: SubtitleTrack) => {
    setSubtitleTracks(tracks.map((item) => (item.id === track.id ? track : item)));
  };

  const saveTrack = async (track: SubtitleTrack) => {
    pushUndoSnapshot();
    replaceTrack(track);
    setError(null);
    try {
      const saved = await updateSubtitleTrack(projectId, track.id, trackInput(track));
      replaceTrack(saved);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "字幕轨保存失败");
    }
  };

  const handleCreate = async () => {
    setBusy("create");
    setError(null);
    try {
      pushUndoSnapshot();
      const track = await createSubtitleTrack(projectId);
      setSubtitleTracks([...tracks, track]);
      setSelectedTrackId(track.id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "字幕轨创建失败");
    } finally {
      setBusy(null);
    }
  };

  const handleDelete = async () => {
    if (!selectedTrack) return;
    setBusy("delete");
    setError(null);
    try {
      pushUndoSnapshot();
      await deleteSubtitleTrack(projectId, selectedTrack.id);
      const remaining = tracks.filter((track) => track.id !== selectedTrack.id);
      setSubtitleTracks(remaining);
      setSelectedTrackId(remaining[0]?.id ?? null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "字幕轨删除失败");
    } finally {
      setBusy(null);
    }
  };

  const handleTrackMetaBlur = (field: "name" | "language") => {
    if (!selectedTrack) return;
    const next = {
      ...selectedTrack,
      [field]: (field === "name" ? nameDraft : languageDraft).trim() || (field === "name" ? "字幕" : "und"),
    } as SubtitleTrack;
    if (next[field] !== selectedTrack[field]) void saveTrack(next);
  };

  const handleEnabledChange = () => {
    if (!selectedTrack) return;
    void saveTrack({ ...selectedTrack, enabled: !selectedTrack.enabled });
  };

  const handleAddCue = () => {
    if (!selectedTrack) return;
    const lastEnd = selectedTrack.cues.reduce((max, cue) => Math.max(max, cue.endTime), 0);
    const cue: SubtitleCue = {
      id: `cue-${Date.now().toString(36)}`,
      startTime: Math.round(lastEnd * 100) / 100,
      endTime: Math.round((lastEnd + 2) * 100) / 100,
      text: "新字幕",
      speaker: null,
      words: [],
      order: selectedTrack.cues.length,
    };
    void saveTrack({ ...selectedTrack, cues: [...selectedTrack.cues, cue] });
  };

  const updateCueDraft = (cue: SubtitleCue, patch: Partial<CueDraft>) => {
    setCueDrafts((current) => ({ ...current, [cue.id]: { ...(current[cue.id] ?? cueDraft(cue)), ...patch } }));
  };

  const commitCue = (cue: SubtitleCue) => {
    if (!selectedTrack) return;
    const draft = cueDrafts[cue.id] ?? cueDraft(cue);
    const start = Math.max(0, Number(draft.start));
    const end = Math.max(start + 0.01, Number(draft.end));
    const nextCue: SubtitleCue = {
      ...cue,
      startTime: Number.isFinite(start) ? start : cue.startTime,
      endTime: Number.isFinite(end) ? end : cue.endTime,
      text: draft.text.trim() || cue.text,
      speaker: draft.speaker.trim() || null,
    };
    const next = { ...selectedTrack, cues: selectedTrack.cues.map((item) => (item.id === cue.id ? nextCue : item)) };
    setCueDrafts((current) => {
      const copy = { ...current };
      delete copy[cue.id];
      return copy;
    });
    if (JSON.stringify(nextCue) !== JSON.stringify(cue)) void saveTrack(next);
  };

  const deleteCue = (cueId: string) => {
    if (!selectedTrack) return;
    void saveTrack({ ...selectedTrack, cues: selectedTrack.cues.filter((cue) => cue.id !== cueId) });
  };

  const handleImportFile = async (file: File | undefined) => {
    if (!file) return;
    setBusy("import");
    setError(null);
    try {
      const format = file.name.toLowerCase().endsWith(".vtt") ? "vtt" : "srt";
      const text = await file.text();
      pushUndoSnapshot();
      const imported = await importSubtitleTrack(projectId, format, text, file.name.replace(/\.(srt|vtt)$/i, ""), languageDraft || "und", selectedTrack?.id);
      if (selectedTrack) replaceTrack(imported);
      else setSubtitleTracks([...tracks, imported]);
      setSelectedTrackId(imported.id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "字幕导入失败");
    } finally {
      setBusy(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleExport = async (format: "srt" | "vtt") => {
    if (!selectedTrack) return;
    setBusy(`export-${format}`);
    setError(null);
    try {
      const response = await fetch(subtitleExportUrl(projectId, selectedTrack.id, format));
      if (!response.ok) throw new Error(`字幕导出失败 (HTTP ${response.status})`);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `${selectedTrack.name || "subtitles"}.${format}`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "字幕导出失败");
    } finally {
      setBusy(null);
    }
  };

  const handleTiming = async () => {
    if (!selectedTrack) return;
    setBusy("timing");
    setError(null);
    try {
      pushUndoSnapshot();
      const corrected = await correctSubtitleTiming(projectId, selectedTrack.id, Number(offset) || 0, Number(scale) || 1);
      replaceTrack(corrected);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "字幕时间码修正失败");
    } finally {
      setBusy(null);
    }
  };

  const handleTranscribe = async () => {
    if (!sourceUrl.trim()) return;
    setBusy("transcribe");
    setError(null);
    try {
      pushUndoSnapshot();
      const result = await transcribeSubtitles(projectId, sourceUrl.trim(), asrLanguage.trim() || undefined, asrModel.trim() || "large-v3");
      setSubtitleTracks([...tracks, result.track]);
      setSelectedTrackId(result.track.id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "字幕转写失败");
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="border-b border-studio-border bg-studio-panel/80 px-4 py-3">
      <div className="flex items-center justify-between gap-3 mb-3">
        <div className="flex items-center gap-2">
          <Captions className="w-4 h-4 text-cyan-300" />
          <span className="text-xs font-medium">字幕轨</span>
          <span className="text-[10px] text-studio-muted">{tracks.length} 条，启用轨会参与预览和 MP4 导出</span>
        </div>
        <div className="flex items-center gap-1.5">
          <button type="button" onClick={handleCreate} disabled={busy !== null} className="studio-button text-[11px] px-2 py-1 flex items-center gap-1">
            {busy === "create" ? <Loader2 className="w-3 h-3 animate-spin" /> : <Plus className="w-3 h-3" />} 新建
          </button>
          <input ref={fileInputRef} type="file" accept=".srt,.vtt,text/plain" className="hidden" onChange={(event) => void handleImportFile(event.target.files?.[0])} />
          <button type="button" onClick={() => fileInputRef.current?.click()} disabled={busy !== null} className="studio-button text-[11px] px-2 py-1 flex items-center gap-1">
            <FileUp className="w-3 h-3" /> 导入 SRT/VTT
          </button>
        </div>
      </div>

      {error && <div className="mb-2 rounded border border-red-500/30 bg-red-500/10 px-2 py-1.5 text-[11px] text-red-300">{error}</div>}

      <div className="mb-3 rounded border border-studio-border bg-studio-bg/60 p-2">
        <div className="mb-2 flex items-center justify-between gap-2">
          <span className="text-[11px] font-medium text-studio-text">样式与安全区</span>
          <span className="text-[10px] text-studio-muted">预览与 MP4 导出共用这些参数</span>
        </div>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-8 items-end">
          <label className="text-[10px] text-studio-muted">模板
            <select value={styleDraft.template} onChange={(event) => handleTemplateChange(event.target.value as SubtitleStyleTemplate)} className="studio-input mt-1 w-full text-[11px]">
              <option value="classic">Classic</option>
              <option value="minimal">Minimal</option>
              <option value="boxed">Boxed</option>
              <option value="cinematic">Cinematic</option>
            </select>
          </label>
          <label className="text-[10px] text-studio-muted">位置
            <select value={styleDraft.position} onChange={(event) => patchStyle({ position: event.target.value as SubtitleStyle["position"] })} className="studio-input mt-1 w-full text-[11px]">
              <option value="top">顶部</option>
              <option value="center">居中</option>
              <option value="bottom">底部</option>
            </select>
          </label>
          <label className="text-[10px] text-studio-muted">字号
            <input type="number" min={8} max={200} step={1} value={styleDraft.fontSize} onChange={(event) => setStyleDraft({ ...styleDraft, fontSize: Number(event.target.value) || DEFAULT_SUBTITLE_STYLE.fontSize })} onBlur={() => void saveStyle(styleDraft)} className="studio-input mt-1 w-full text-[11px]" />
          </label>
          <label className="text-[10px] text-studio-muted">字体
            <input value={styleDraft.fontFamily} onChange={(event) => setStyleDraft({ ...styleDraft, fontFamily: event.target.value })} onBlur={() => void saveStyle(styleDraft)} className="studio-input mt-1 w-full text-[11px]" />
          </label>
          <label className="text-[10px] text-studio-muted">文字色
            <input type="color" value={styleDraft.color} onChange={(event) => patchStyle({ color: event.target.value })} className="mt-1 h-7 w-full cursor-pointer rounded border border-studio-border bg-studio-bg" />
          </label>
          <label className="text-[10px] text-studio-muted">描边宽
            <input type="number" min={0} max={20} step={0.5} value={styleDraft.outlineWidth} onChange={(event) => setStyleDraft({ ...styleDraft, outlineWidth: Number(event.target.value) || 0 })} onBlur={() => void saveStyle(styleDraft)} className="studio-input mt-1 w-full text-[11px]" />
          </label>
          <label className="text-[10px] text-studio-muted">背景透明度
            <input type="number" min={0} max={1} step={0.05} value={styleDraft.backgroundOpacity} onChange={(event) => setStyleDraft({ ...styleDraft, backgroundOpacity: Number(event.target.value) || 0 })} onBlur={() => void saveStyle(styleDraft)} className="studio-input mt-1 w-full text-[11px]" />
          </label>
          <label className="text-[10px] text-studio-muted">阴影透明度
            <input type="number" min={0} max={1} step={0.05} value={styleDraft.shadowOpacity} onChange={(event) => setStyleDraft({ ...styleDraft, shadowOpacity: Number(event.target.value) || 0 })} onBlur={() => void saveStyle(styleDraft)} className="studio-input mt-1 w-full text-[11px]" />
          </label>
        </div>
        <div className="mt-2 flex flex-wrap items-end gap-2">
          <label className="text-[10px] text-studio-muted">描边色
            <input type="color" value={styleDraft.outlineColor} onChange={(event) => patchStyle({ outlineColor: event.target.value })} className="mt-1 h-7 w-12 cursor-pointer rounded border border-studio-border bg-studio-bg" />
          </label>
          <label className="text-[10px] text-studio-muted">背景色
            <input type="color" value={styleDraft.backgroundColor} onChange={(event) => patchStyle({ backgroundColor: event.target.value })} className="mt-1 h-7 w-12 cursor-pointer rounded border border-studio-border bg-studio-bg" />
          </label>
          <label className="text-[10px] text-studio-muted">阴影色
            <input type="color" value={styleDraft.shadowColor} onChange={(event) => patchStyle({ shadowColor: event.target.value })} className="mt-1 h-7 w-12 cursor-pointer rounded border border-studio-border bg-studio-bg" />
          </label>
          <label className="text-[10px] text-studio-muted">阴影 X
            <input type="number" min={-20} max={20} step={0.5} value={styleDraft.shadowX} onChange={(event) => setStyleDraft({ ...styleDraft, shadowX: Number(event.target.value) || 0 })} onBlur={() => void saveStyle(styleDraft)} className="studio-input mt-1 w-16 text-[11px]" />
          </label>
          <label className="text-[10px] text-studio-muted">阴影 Y
            <input type="number" min={-20} max={20} step={0.5} value={styleDraft.shadowY} onChange={(event) => setStyleDraft({ ...styleDraft, shadowY: Number(event.target.value) || 0 })} onBlur={() => void saveStyle(styleDraft)} className="studio-input mt-1 w-16 text-[11px]" />
          </label>
          <label className="text-[10px] text-studio-muted">字体文件路径（可选）
            <input value={styleDraft.fontFile} onChange={(event) => setStyleDraft({ ...styleDraft, fontFile: event.target.value })} onBlur={() => void saveStyle(styleDraft)} placeholder="/usr/share/fonts/...ttf" className="studio-input mt-1 w-64 text-[11px]" />
          </label>
          <label className="text-[10px] text-studio-muted">安全区边距 %
            <input type="number" min={0} max={25} step={0.5} value={styleDraft.marginPercent} onChange={(event) => setStyleDraft({ ...styleDraft, marginPercent: Number(event.target.value) || 0 })} onBlur={() => void saveStyle(styleDraft)} className="studio-input mt-1 w-20 text-[11px]" />
          </label>
          <label className="text-[10px] text-studio-muted">显示偏移 秒
            <input type="number" step={0.01} value={styleDraft.offsetSeconds} onChange={(event) => setStyleDraft({ ...styleDraft, offsetSeconds: Number(event.target.value) || 0 })} onBlur={() => void saveStyle(styleDraft)} className="studio-input mt-1 w-20 text-[11px]" />
          </label>
          <label className="flex items-center gap-1.5 pb-1 text-[11px] text-studio-muted"><input type="checkbox" checked={styleDraft.safeAreaPreview} onChange={(event) => patchStyle({ safeAreaPreview: event.target.checked })} />预览安全区</label>
        </div>
      </div>

      <div className="grid grid-cols-[180px_minmax(0,1fr)] gap-3 min-h-[190px]">
        <div className="space-y-1 overflow-y-auto max-h-[280px] pr-1">
          {tracks.length === 0 && <div className="text-[11px] text-studio-muted py-3">还没有字幕轨。可新建、导入或从素材转写。</div>}
          {tracks.map((track) => (
            <button
              key={track.id}
              type="button"
              onClick={() => setSelectedTrackId(track.id)}
              className={`w-full text-left rounded border px-2 py-1.5 ${selectedTrack?.id === track.id ? "border-cyan-400/60 bg-cyan-400/10" : "border-studio-border bg-studio-bg/50"}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-[11px]">{track.name}</span>
                <span className={`h-1.5 w-1.5 rounded-full ${track.enabled ? "bg-green-400" : "bg-studio-muted"}`} />
              </div>
              <div className="text-[10px] text-studio-muted">{track.language} · {track.cues.length} 条 · {track.source}</div>
            </button>
          ))}
        </div>

        {selectedTrack ? (
          <div className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-end gap-2">
              <label className="text-[10px] text-studio-muted">名称<input value={nameDraft} onChange={(event) => setNameDraft(event.target.value)} onBlur={() => handleTrackMetaBlur("name")} className="studio-input mt-1 w-36 text-[11px]" /></label>
              <label className="text-[10px] text-studio-muted">语言<input value={languageDraft} onChange={(event) => setLanguageDraft(event.target.value)} onBlur={() => handleTrackMetaBlur("language")} className="studio-input mt-1 w-16 text-[11px]" /></label>
              <label className="flex items-center gap-1.5 pb-1 text-[11px] text-studio-muted"><input type="checkbox" checked={selectedTrack.enabled} onChange={handleEnabledChange} />参与输出</label>
              <button type="button" onClick={handleAddCue} className="studio-button text-[11px] px-2 py-1 flex items-center gap-1"><Plus className="w-3 h-3" />字幕</button>
              <button type="button" onClick={handleDelete} disabled={busy !== null} className="studio-button text-[11px] px-2 py-1 text-red-300 flex items-center gap-1"><Trash2 className="w-3 h-3" />删除轨</button>
              <button type="button" onClick={() => void handleExport("srt")} disabled={busy !== null} className="studio-button text-[11px] px-2 py-1 flex items-center gap-1"><Download className="w-3 h-3" />SRT</button>
              <button type="button" onClick={() => void handleExport("vtt")} disabled={busy !== null} className="studio-button text-[11px] px-2 py-1 flex items-center gap-1"><Download className="w-3 h-3" />VTT</button>
            </div>

            <div className="rounded border border-studio-border bg-studio-bg/60 p-2">
              <div className="flex flex-wrap items-end gap-2">
                <label className="text-[10px] text-studio-muted">偏移(秒)<input value={offset} onChange={(event) => setOffset(event.target.value)} className="studio-input mt-1 w-20 text-[11px]" /></label>
                <label className="text-[10px] text-studio-muted">缩放<input value={scale} onChange={(event) => setScale(event.target.value)} className="studio-input mt-1 w-20 text-[11px]" /></label>
                <button type="button" onClick={() => void handleTiming()} disabled={busy !== null} className="studio-button text-[11px] px-2 py-1 flex items-center gap-1"><RefreshCw className="w-3 h-3" />修正时间码</button>
                <span className="text-[10px] text-studio-muted">新时间 = 旧时间 × 缩放 + 偏移</span>
              </div>
            </div>

            <div className="rounded border border-studio-border bg-studio-bg/60 p-2">
              <div className="flex flex-wrap items-end gap-2">
                <label className="min-w-[260px] flex-1 text-[10px] text-studio-muted">音频/视频素材 URL<input value={sourceUrl} onChange={(event) => setSourceUrl(event.target.value)} placeholder="/assets/项目/素材文件" className="studio-input mt-1 w-full text-[11px]" /></label>
                <label className="text-[10px] text-studio-muted">语言<input value={asrLanguage} onChange={(event) => setAsrLanguage(event.target.value)} placeholder="自动" className="studio-input mt-1 w-16 text-[11px]" /></label>
                <label className="text-[10px] text-studio-muted">模型<input value={asrModel} onChange={(event) => setAsrModel(event.target.value)} className="studio-input mt-1 w-24 text-[11px]" /></label>
                <button type="button" onClick={() => void handleTranscribe()} disabled={busy !== null || !sourceUrl.trim()} className="studio-button text-[11px] px-2 py-1 flex items-center gap-1"><RefreshCw className="w-3 h-3" />转写</button>
              </div>
              <div className="mt-1 text-[10px] text-studio-muted">转写需要后端配置 faster-whisper 或 Whisper；未配置时会明确返回不可用，不会生成伪字幕。</div>
            </div>

            <div className="space-y-1 max-h-[280px] overflow-y-auto pr-1">
              {selectedTrack.cues.map((cue, index) => {
                const draft = cueDrafts[cue.id] ?? cueDraft(cue);
                return (
                  <div key={cue.id} className="grid grid-cols-[54px_54px_minmax(120px,1fr)_92px_28px] gap-1 items-center rounded border border-studio-border/70 bg-studio-bg/50 px-1.5 py-1">
                    <input aria-label={`字幕 ${index + 1} 开始`} value={draft.start} onChange={(event) => updateCueDraft(cue, { start: event.target.value })} onBlur={() => commitCue(cue)} className="studio-input text-[10px]" />
                    <input aria-label={`字幕 ${index + 1} 结束`} value={draft.end} onChange={(event) => updateCueDraft(cue, { end: event.target.value })} onBlur={() => commitCue(cue)} className="studio-input text-[10px]" />
                    <input aria-label={`字幕 ${index + 1} 文本`} value={draft.text} onChange={(event) => updateCueDraft(cue, { text: event.target.value })} onBlur={() => commitCue(cue)} className="studio-input text-[11px]" />
                    <input aria-label={`字幕 ${index + 1} 说话人`} value={draft.speaker} onChange={(event) => updateCueDraft(cue, { speaker: event.target.value })} onBlur={() => commitCue(cue)} placeholder="说话人" className="studio-input text-[10px]" />
                    <button type="button" title="删除字幕" onClick={() => deleteCue(cue.id)} className="text-studio-muted hover:text-red-300"><Trash2 className="w-3.5 h-3.5 mx-auto" /></button>
                  </div>
                );
              })}
              {selectedTrack.cues.length === 0 && <div className="py-3 text-center text-[11px] text-studio-muted">此轨暂无字幕，点击“字幕”添加。</div>}
            </div>
          </div>
        ) : (
          <div className="flex items-center justify-center text-[11px] text-studio-muted">选择或新建一条字幕轨开始编辑。</div>
        )}
      </div>
    </section>
  );
}
