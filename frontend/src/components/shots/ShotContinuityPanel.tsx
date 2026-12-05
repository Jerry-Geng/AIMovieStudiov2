"use client";

import { useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Loader2,
  ScanLine,
  XCircle,
} from "lucide-react";
import {
  analyzeShotContinuity,
  type ShotContinuityCategory,
  type ShotContinuityResponse,
  type ShotResponse,
} from "@/lib/api";

const categoryLabels: Record<ShotContinuityCategory, string> = {
  characters: "角色",
  wardrobe: "服装",
  location: "地点",
  lighting: "光照",
  gaze: "视线",
  motion: "运动方向",
  framing: "画幅",
};

export function ShotContinuityPanel({
  projectId,
  shots,
  selectedSceneId,
}: {
  projectId: string;
  shots: ShotResponse[];
  selectedSceneId: string | null;
}) {
  const [open, setOpen] = useState(false);
  const [scope, setScope] = useState<"project" | "scene">("project");
  const [expandedPair, setExpandedPair] = useState<string | null>(null);
  const [result, setResult] = useState<ShotContinuityResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const orderedShots = useMemo(
    () => [...shots]
      .filter((shot) => !shot.hidden)
      .filter((shot) => scope !== "scene" || !selectedSceneId || shot.scene_id === selectedSceneId)
      .sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0)),
    [shots, scope, selectedSceneId],
  );

  const runAnalysis = async () => {
    setLoading(true);
    setError(null);
    try {
      const shotIds = scope === "scene" && selectedSceneId
        ? orderedShots.map((shot) => shot.id)
        : undefined;
      setResult(await analyzeShotContinuity(projectId, shotIds));
      setOpen(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "连续性分析失败");
    } finally {
      setLoading(false);
    }
  };

  const issuePairs = result?.pairs.filter((pair) => pair.issues.length > 0 || pair.boundary_note) || [];

  return (
    <section className="mb-4 rounded-xl border border-studio-border bg-studio-panel/40">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5">
        <div>
          <div className="flex items-center gap-2 text-xs font-semibold">
            <ScanLine className="h-3.5 w-3.5 text-studio-accent" />
            Shot continuity analysis
          </div>
          <p className="mt-0.5 text-[10px] text-studio-muted">
            只比较镜头、场景和资产元数据，不读取生成媒体。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={scope}
            onChange={(event) => setScope(event.target.value as "project" | "scene")}
            className="rounded-md border border-studio-border bg-studio-bg px-2 py-1 text-[10px] text-studio-text"
            aria-label="Continuity analysis scope"
          >
            <option value="project">All project shots</option>
            <option value="scene" disabled={!selectedSceneId}>Current scene</option>
          </select>
          <button
            type="button"
            onClick={runAnalysis}
            disabled={loading || orderedShots.length < 2}
            className="flex items-center gap-1.5 rounded-md bg-studio-accent px-2.5 py-1.5 text-[10px] font-medium text-white hover:bg-studio-accentHover disabled:cursor-not-allowed disabled:opacity-40"
          >
            {loading ? <Loader2 className="h-3 w-3 animate-spin" /> : <ScanLine className="h-3 w-3" />}
            Analyze
          </button>
          {result && (
            <button
              type="button"
              onClick={() => setOpen((value) => !value)}
              className="rounded-md border border-studio-border p-1.5 text-studio-muted hover:text-studio-text"
              aria-label={open ? "Collapse continuity results" : "Expand continuity results"}
            >
              {open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </button>
          )}
        </div>
      </div>

      {error && <p role="alert" className="border-t border-studio-border px-3 py-2 text-[10px] text-studio-danger">{error}</p>}

      {result && open && (
        <div className="border-t border-studio-border px-3 py-3">
          <div className="mb-3 flex flex-wrap items-center gap-2 text-[10px]">
            {result.valid ? (
              <span className="flex items-center gap-1 text-studio-success"><CheckCircle2 className="h-3.5 w-3.5" /> No blocking errors</span>
            ) : (
              <span className="flex items-center gap-1 text-studio-danger"><XCircle className="h-3.5 w-3.5" /> Blocking continuity errors</span>
            )}
            <span className="text-studio-muted">{result.checked_count} shots · {result.pair_count} adjacent pairs</span>
            <span className="text-studio-danger">{result.summary.errors} errors</span>
            <span className="text-amber-400">{result.summary.warnings} warnings</span>
          </div>

          {issuePairs.length === 0 ? (
            <p className="text-[10px] text-studio-muted">结构化字段未发现需要复核的相邻镜头对。</p>
          ) : (
            <div className="space-y-2">
              {issuePairs.map((pair) => {
                const pairKey = `${pair.previous.shot_id}:${pair.current.shot_id}`;
                const pairOpen = expandedPair === pairKey;
                return (
                  <div key={pairKey} className="rounded-lg border border-studio-border bg-studio-bg/40">
                    <button
                      type="button"
                      onClick={() => setExpandedPair(pairOpen ? null : pairKey)}
                      className="flex w-full items-center justify-between gap-2 px-2.5 py-2 text-left"
                    >
                      <span className="min-w-0 truncate text-[10px] font-medium">
                        {pair.previous.shot_name} <span className="text-studio-muted">→</span> {pair.current.shot_name}
                      </span>
                      <span className="flex shrink-0 items-center gap-1.5 text-[9px] text-studio-muted">
                        {pair.issues.length > 0 && <span className="text-amber-400">{pair.issues.length} issues</span>}
                        {pairOpen ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                      </span>
                    </button>
                    {pairOpen && (
                      <div className="space-y-2 border-t border-studio-border px-2.5 py-2">
                        {pair.boundary_note && <p className="text-[10px] text-studio-muted">{pair.boundary_note}</p>}
                        {pair.issues.map((issue) => (
                          <div key={`${issue.code}:${issue.category}`} className="rounded-md bg-studio-panel/60 p-2">
                            <div className="flex items-start gap-1.5">
                              <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0 text-amber-400" />
                              <div className="min-w-0">
                                <p className="text-[10px] font-medium text-studio-text">
                                  {categoryLabels[issue.category]} · {issue.message}
                                </p>
                                {issue.suggestions.map((suggestion) => (
                                  <p key={suggestion} className="mt-1 text-[10px] text-studio-muted">建议：{suggestion}</p>
                                ))}
                                <p className="mt-1 text-[9px] text-studio-muted/70">字段：{issue.fields.join(", ")}</p>
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
