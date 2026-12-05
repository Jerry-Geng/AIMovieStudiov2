"use client";

import { useState } from "react";
import { Check, Loader2, RefreshCw, WandSparkles, X } from "lucide-react";
import {
  analyzeTimelineSuggestions,
  applyTimelineSuggestion,
  rejectTimelineSuggestion,
  type TimelineSuggestion,
} from "@/lib/api";
import { useStudioStore } from "@/lib/store";

interface TimelineSuggestionPanelProps {
  projectId: string;
}

export function TimelineSuggestionPanel({ projectId }: TimelineSuggestionPanelProps) {
  const { timeline, applyTimelineImport } = useStudioStore();
  const [suggestion, setSuggestion] = useState<TimelineSuggestion | null>(null);
  const [selectedOperationIds, setSelectedOperationIds] = useState<string[]>([]);
  const [maxShotDuration, setMaxShotDuration] = useState("8");
  const [gapThreshold, setGapThreshold] = useState("0.35");
  const [beatTolerance, setBeatTolerance] = useState("0.35");
  const [beatInterval, setBeatInterval] = useState("");
  const [busy, setBusy] = useState<"analyze" | "apply" | "reject" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleAnalyze = async () => {
    setBusy("analyze");
    setError(null);
    try {
      const next = await analyzeTimelineSuggestions(
        projectId,
        timeline,
        [],
        {
          maxShotDuration: Number(maxShotDuration) || 8,
          gapThreshold: Number(gapThreshold) || 0.35,
          beatToleranceSeconds: Number(beatTolerance) || 0.35,
          beatIntervalSeconds: beatInterval.trim() ? Number(beatInterval) : null,
          snapToBeat: true,
          compactGaps: true,
        },
      );
      setSuggestion(next);
      setSelectedOperationIds(next.operations.map((operation) => operation.id));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "智能剪辑分析失败");
    } finally {
      setBusy(null);
    }
  };

  const handleApply = async () => {
    if (!suggestion) return;
    setBusy("apply");
    setError(null);
    try {
      const result = await applyTimelineSuggestion(projectId, suggestion.id, selectedOperationIds, suggestion.base_hash);
      applyTimelineImport(result.timeline);
      setSuggestion(result.suggestion);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "应用剪辑建议失败；时间线可能已变化");
    } finally {
      setBusy(null);
    }
  };

  const handleReject = async () => {
    if (!suggestion) return;
    setBusy("reject");
    setError(null);
    try {
      setSuggestion(await rejectTimelineSuggestion(projectId, suggestion.id));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "拒绝剪辑建议失败");
    } finally {
      setBusy(null);
    }
  };

  const toggleOperation = (operationId: string) => {
    setSelectedOperationIds((current) => current.includes(operationId)
      ? current.filter((id) => id !== operationId)
      : [...current, operationId]);
  };

  return (
    <section className="border-b border-studio-border bg-studio-panel/80 px-4 py-3">
      <div className="flex items-center justify-between gap-3 mb-2">
        <div className="flex items-center gap-2">
          <WandSparkles className="w-4 h-4 text-fuchsia-300" />
          <span className="text-xs font-medium">智能剪辑建议</span>
          <span className="text-[10px] text-studio-muted">只生成可预览 patch，确认后才写入时间线</span>
        </div>
        <button type="button" onClick={() => void handleAnalyze()} disabled={busy !== null} className="studio-button text-[11px] px-2 py-1 flex items-center gap-1">
          {busy === "analyze" ? <Loader2 className="w-3 h-3 animate-spin" /> : <RefreshCw className="w-3 h-3" />} 重新分析
        </button>
      </div>

      <div className="flex flex-wrap items-end gap-2 mb-2">
        <label className="text-[10px] text-studio-muted">镜头建议上限(秒)<input type="number" min={0.1} step={0.5} value={maxShotDuration} onChange={(event) => setMaxShotDuration(event.target.value)} className="studio-input mt-1 w-24 text-[11px]" /></label>
        <label className="text-[10px] text-studio-muted">空隙阈值(秒)<input type="number" min={0} step={0.05} value={gapThreshold} onChange={(event) => setGapThreshold(event.target.value)} className="studio-input mt-1 w-20 text-[11px]" /></label>
        <label className="text-[10px] text-studio-muted">节拍容差(秒)<input type="number" min={0} step={0.05} value={beatTolerance} onChange={(event) => setBeatTolerance(event.target.value)} className="studio-input mt-1 w-20 text-[11px]" /></label>
        <label className="text-[10px] text-studio-muted">节拍网格(秒，可选)<input type="number" min={0.1} step={0.05} value={beatInterval} onChange={(event) => setBeatInterval(event.target.value)} placeholder="如 0.5" className="studio-input mt-1 w-28 text-[11px]" /></label>
        <span className="text-[10px] text-studio-muted pb-1">也会读取音轨元数据中的 beatMarkers；不解码用户媒体。</span>
      </div>

      {error && <div className="mb-2 rounded border border-red-500/30 bg-red-500/10 px-2 py-1.5 text-[11px] text-red-300">{error}</div>}

      {suggestion ? (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-studio-border bg-studio-bg/60 px-2 py-1.5">
            <div className="min-w-0">
              <div className="text-[11px] text-studio-text">{suggestion.summary}</div>
              <div className="text-[10px] text-studio-muted">基线 {suggestion.base_hash.slice(0, 12)} · 状态 {suggestion.status}</div>
            </div>
            {suggestion.status === "proposed" && (
              <div className="flex items-center gap-1.5">
                <button type="button" onClick={() => void handleApply()} disabled={busy !== null || selectedOperationIds.length === 0} className="studio-button text-[11px] px-2 py-1 text-green-300 flex items-center gap-1"><Check className="w-3 h-3" />应用选中 patch ({selectedOperationIds.length})</button>
                <button type="button" onClick={() => void handleReject()} disabled={busy !== null} className="studio-button text-[11px] px-2 py-1 text-red-300 flex items-center gap-1"><X className="w-3 h-3" />拒绝</button>
              </div>
            )}
          </div>

          <div className="flex flex-wrap gap-2 text-[10px] text-studio-muted">
            {Object.entries(suggestion.metrics).map(([key, value]) => <span key={key} className="rounded bg-studio-bg px-1.5 py-0.5">{key}: {value}</span>)}
          </div>

          {suggestion.operations.length > 0 ? (
            <div className="space-y-1 max-h-[220px] overflow-y-auto pr-1">
              {suggestion.operations.map((operation) => (
                <label key={operation.id} className="flex items-start gap-2 rounded border border-studio-border/70 bg-studio-bg/50 px-2 py-1.5 text-[11px]">
                  <input type="checkbox" checked={selectedOperationIds.includes(operation.id)} disabled={suggestion.status !== "proposed"} onChange={() => toggleOperation(operation.id)} className="mt-0.5" />
                  <span className="min-w-0"><span className="text-studio-text">{operation.reason}</span><span className="ml-1 text-[10px] text-studio-muted">{operation.clipId} · {operation.category} · 置信度 {(operation.confidence * 100).toFixed(0)}%</span></span>
                </label>
              ))}
            </div>
          ) : (
            <div className="rounded border border-studio-border px-2 py-2 text-[11px] text-studio-muted">当前没有可直接应用的 patch，下面的洞察需要人工剪辑。</div>
          )}

          {suggestion.insights.length > 0 && (
            <div className="space-y-1">
              {suggestion.insights.map((insight) => <div key={insight.id} className="rounded border border-amber-400/20 bg-amber-400/5 px-2 py-1 text-[10px] text-amber-200">{insight.message}</div>)}
            </div>
          )}
        </div>
      ) : (
        <div className="rounded border border-dashed border-studio-border px-2 py-3 text-center text-[11px] text-studio-muted">点击“重新分析”生成可审核的时间线建议。</div>
      )}
    </section>
  );
}
