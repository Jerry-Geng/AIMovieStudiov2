"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, FileText, Loader2, RefreshCw, Trash2, Upload, X } from "lucide-react";
import {
  createSourceText,
  deleteSourceText,
  fetchSourceTextContent,
  fetchSourceTexts,
  uploadSourceText,
  type SourceTextRecord,
} from "@/lib/api";

type Notify = (message: string, kind?: "success" | "info" | "error") => void;

interface SourceTextPanelProps {
  projectId: string;
  onClose: () => void;
  onNotify?: Notify;
}

function formatCount(value: number): string {
  return new Intl.NumberFormat("zh-CN").format(value);
}

export function SourceTextPanel({ projectId, onClose, onNotify }: SourceTextPanelProps) {
  const [sources, setSources] = useState<SourceTextRecord[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<string | null>(null);
  const [selectedChapterId, setSelectedChapterId] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const [loading, setLoading] = useState(true);
  const [contentLoading, setContentLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [pasteText, setPasteText] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);

  const selectedSource = useMemo(
    () => sources.find((source) => source.source_id === selectedSourceId) ?? null,
    [selectedSourceId, sources],
  );

  const refresh = useCallback(async (preferredSourceId?: string) => {
    setLoading(true);
    setError(null);
    try {
      const response = await fetchSourceTexts(projectId);
      setSources(response.sources);
      setSelectedSourceId((current) => {
        if (preferredSourceId && response.sources.some((source) => source.source_id === preferredSourceId)) return preferredSourceId;
        if (current && response.sources.some((source) => source.source_id === current)) return current;
        return response.sources[0]?.source_id ?? null;
      });
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "无法加载原文源库";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setLoading(false);
    }
  }, [onNotify, projectId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!selectedSourceId) {
      setContent("");
      return;
    }
    let cancelled = false;
    setContentLoading(true);
    setError(null);
    void fetchSourceTextContent(projectId, selectedSourceId, selectedChapterId ?? undefined)
      .then((response) => {
        if (!cancelled) setContent(response.text);
      })
      .catch((cause) => {
        if (cancelled) return;
        const message = cause instanceof Error ? cause.message : "无法读取原文";
        setError(message);
        onNotify?.(message, "error");
      })
      .finally(() => {
        if (!cancelled) setContentLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [onNotify, projectId, selectedChapterId, selectedSourceId]);

  const createFromPaste = async () => {
    if (!pasteText.trim()) {
      setError("请先粘贴一段原文");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const response = await createSourceText(projectId, {
        title: title.trim() || "粘贴原文",
        filename: "pasted.txt",
        text: pasteText,
      });
      setPasteText("");
      setTitle("");
      await refresh(response.source.source_id);
      onNotify?.("原文已加入源库", "success");
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "无法保存原文";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setBusy(false);
    }
  };

  const uploadFile = async (file: File) => {
    setBusy(true);
    setError(null);
    try {
      const response = await uploadSourceText(projectId, file, { title: title.trim() || undefined });
      setTitle("");
      await refresh(response.source.source_id);
      onNotify?.("原文文件已加入源库", "success");
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "无法上传原文";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const removeSelected = async () => {
    if (!selectedSource || !window.confirm(`确定删除“${selectedSource.title}”吗？原文文件也会删除。`)) return;
    setBusy(true);
    setError(null);
    try {
      await deleteSourceText(projectId, selectedSource.source_id, selectedSource.updated_at);
      await refresh();
      onNotify?.("原文已删除", "success");
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "无法删除原文";
      setError(message);
      onNotify?.(message, "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/70 p-3 sm:p-6" role="dialog" aria-modal="true" aria-label="原文源库">
      <div className="flex h-[min(88vh,780px)] w-full max-w-6xl flex-col overflow-hidden rounded-2xl border border-studio-border bg-studio-bg shadow-2xl">
        <header className="flex items-center justify-between border-b border-studio-border px-4 py-3 sm:px-5">
          <div className="flex min-w-0 items-center gap-3">
            <div className="rounded-xl bg-studio-accent/15 p-2 text-studio-accent"><BookOpen className="h-5 w-5" /></div>
            <div className="min-w-0">
              <h2 className="truncate text-sm font-semibold text-studio-text">原文源库</h2>
              <p className="text-[11px] text-studio-muted">保存小说、章节和改编上下文；不会自动修改项目。</p>
            </div>
          </div>
          <button type="button" onClick={onClose} className="rounded-lg p-2 text-studio-muted hover:bg-studio-panelHover hover:text-studio-text" aria-label="关闭原文源库">
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <aside className="flex w-full shrink-0 flex-col border-b border-studio-border lg:w-80 lg:border-b-0 lg:border-r">
            <div className="space-y-2 border-b border-studio-border p-3">
              <input value={title} onChange={(event) => setTitle(event.target.value)} placeholder="可选：原文标题" className="w-full rounded-lg border border-studio-border bg-studio-panel px-3 py-2 text-xs text-studio-text outline-none placeholder:text-studio-muted focus:border-studio-accent" />
              <div className="flex gap-2">
                <button type="button" disabled={busy} onClick={() => inputRef.current?.click()} className="flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-studio-border px-3 py-2 text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text disabled:cursor-not-allowed disabled:opacity-50">
                  {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}上传文本
                </button>
                <button type="button" disabled={loading || busy} onClick={() => void refresh()} className="rounded-lg border border-studio-border p-2 text-studio-muted hover:bg-studio-panelHover hover:text-studio-text disabled:opacity-50" aria-label="刷新原文列表">
                  <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
                </button>
                <input ref={inputRef} type="file" accept=".txt,.md,.fountain,text/plain,text/markdown" className="hidden" onChange={(event) => { const file = event.target.files?.[0]; if (file) void uploadFile(file); }} />
              </div>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-2">
              {loading && sources.length === 0 ? (
                <div className="flex items-center justify-center gap-2 py-10 text-xs text-studio-muted"><Loader2 className="h-4 w-4 animate-spin" />加载中…</div>
              ) : sources.length === 0 ? (
                <div className="px-3 py-10 text-center text-xs leading-6 text-studio-muted">还没有原文。<br />可上传 .txt / .md / .fountain，或在右侧粘贴文本。</div>
              ) : (
                <div className="space-y-1">
                  {sources.map((source) => (
                    <button key={source.source_id} type="button" onClick={() => { setSelectedSourceId(source.source_id); setSelectedChapterId(null); }} className={`w-full rounded-xl border p-3 text-left transition-colors ${selectedSourceId === source.source_id ? "border-studio-accent/60 bg-studio-accent/10" : "border-transparent hover:bg-studio-panelHover"}`}>
                      <div className="flex items-start gap-2"><FileText className="mt-0.5 h-4 w-4 shrink-0 text-studio-accent" /><div className="min-w-0 flex-1"><div className="truncate text-xs font-medium text-studio-text">{source.title}</div><div className="mt-1 truncate text-[10px] text-studio-muted">{source.filename || source.format} · {formatCount(source.char_count)} 字 · {source.chapter_count} 段</div></div></div>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </aside>

          <main className="flex min-h-0 flex-1 flex-col">
            {selectedSource ? (
              <>
                <div className="flex flex-wrap items-center gap-2 border-b border-studio-border px-4 py-3 sm:px-5">
                  <div className="min-w-0 flex-1"><h3 className="truncate text-sm font-medium text-studio-text">{selectedSource.title}</h3><p className="text-[10px] text-studio-muted">{formatCount(selectedSource.char_count)} 字 · {selectedSource.chapter_count} 段 · {selectedSource.format}</p></div>
                  <select value={selectedChapterId ?? ""} onChange={(event) => setSelectedChapterId(event.target.value || null)} className="max-w-[60%] rounded-lg border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text outline-none focus:border-studio-accent"><option value="">全文</option>{selectedSource.chapters.map((chapter) => <option key={chapter.chapter_id} value={chapter.chapter_id}>{chapter.title}</option>)}</select>
                  <button type="button" disabled={busy} onClick={() => void removeSelected()} className="rounded-lg p-2 text-studio-muted hover:bg-red-500/10 hover:text-red-300 disabled:opacity-50" aria-label="删除当前原文"><Trash2 className="h-4 w-4" /></button>
                </div>
                <div className="min-h-0 flex-1 overflow-y-auto p-4 sm:p-5">{contentLoading ? <div className="flex items-center gap-2 text-xs text-studio-muted"><Loader2 className="h-4 w-4 animate-spin" />读取中…</div> : <pre className="whitespace-pre-wrap break-words font-sans text-xs leading-6 text-studio-text/90">{content}</pre>}</div>
              </>
            ) : (
              <div className="flex min-h-0 flex-1 flex-col gap-3 p-4 sm:p-5"><div className="text-xs text-studio-muted">将原文粘贴到这里，保存后即可作为后续对话创作的上下文。</div><textarea value={pasteText} onChange={(event) => setPasteText(event.target.value)} placeholder="粘贴小说原文或一个章节…" className="min-h-0 flex-1 resize-none rounded-xl border border-studio-border bg-studio-panel p-4 text-xs leading-6 text-studio-text outline-none placeholder:text-studio-muted focus:border-studio-accent" /><div className="flex items-center justify-between gap-3"><span className="text-[10px] text-studio-muted">当前 {formatCount(pasteText.length)} 字</span><button type="button" disabled={busy || !pasteText.trim()} onClick={() => void createFromPaste()} className="rounded-lg bg-studio-accent px-4 py-2 text-xs font-medium text-white hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50">{busy ? "保存中…" : "保存到源库"}</button></div></div>
            )}
            {error && <div className="border-t border-red-500/20 bg-red-500/5 px-4 py-2 text-xs text-red-300 sm:px-5">{error}</div>}
          </main>
        </div>
      </div>
    </div>
  );
}
