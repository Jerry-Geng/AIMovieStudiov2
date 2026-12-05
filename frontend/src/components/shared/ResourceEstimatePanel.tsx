"use client";

import { useEffect, useState } from "react";
import { AlertCircle, Clock3, Cpu, Loader2, Zap } from "lucide-react";
import { getResourceEstimate, type ResourceEstimate, type ResourceEstimateRequest } from "@/lib/api";

function formatSeconds(value: number): string {
  if (value < 60) return `${value.toFixed(value < 10 ? 1 : 0)}s`;
  const minutes = Math.floor(value / 60);
  const seconds = Math.round(value % 60);
  return `${minutes}m ${seconds}s`;
}

export function ResourceEstimatePanel({
  request,
  compact = false,
}: {
  request: ResourceEstimateRequest | null;
  compact?: boolean;
}) {
  const [estimate, setEstimate] = useState<ResourceEstimate | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!request?.model_id) {
      setEstimate(null);
      setError(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      setLoading(true);
      setError(null);
      void getResourceEstimate(request)
        .then((value) => {
          if (!cancelled) setEstimate(value);
        })
        .catch((reason) => {
          if (!cancelled) {
            setEstimate(null);
            setError(reason instanceof Error ? reason.message : "Resource estimate unavailable");
          }
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    }, 180);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [JSON.stringify(request)]);

  if (!request?.model_id) return null;
  if (loading && !estimate) {
    return (
      <div className="flex items-center gap-1.5 text-[10px] text-studio-muted">
        <Loader2 className="w-3 h-3 animate-spin" />
        Calculating resource estimate...
      </div>
    );
  }
  if (error) return <p className="text-[10px] text-yellow-400">{error}</p>;
  if (!estimate) return null;

  return (
    <div className={`rounded-lg border border-studio-accent/20 bg-studio-accent/5 text-[10px] text-studio-muted ${compact ? "px-2 py-1.5" : "px-2.5 py-2"}`}>
      <div className="flex items-center gap-1.5 flex-wrap">
        <Zap className="w-3 h-3 text-studio-accent" />
        <span className="font-medium text-studio-text">Estimated consumption</span>
        <span className="inline-flex items-center gap-1"><Clock3 className="w-3 h-3" /> wall {formatSeconds(estimate.estimated_wall_seconds)}</span>
        <span className="inline-flex items-center gap-1"><Cpu className="w-3 h-3" /> {estimate.estimated_compute_seconds.toFixed(1)} {estimate.compute_unit}</span>
        <span>concurrency {estimate.concurrency_limit}</span>
        {estimate.estimated_vram_gb != null && <span>VRAM ~{estimate.estimated_vram_gb} GB</span>}
        {estimate.estimated_cost != null && <span>{estimate.cost_currency || "cost"} {estimate.estimated_cost.toFixed(4)}</span>}
      </div>
      <div className="mt-1 text-[9px] text-studio-muted/80">Basis: {estimate.estimate_basis || estimate.cost_basis}</div>
      {estimate.estimated_cost == null && estimate.cost_basis && <div className="text-[9px] text-studio-muted/80">Billing: {estimate.cost_basis}</div>}
      {estimate.warnings.length > 0 && (
        <div className="mt-1 space-y-0.5 text-yellow-400">
          {estimate.warnings.map((warning) => <div key={warning} className="flex items-start gap-1"><AlertCircle className="w-3 h-3 mt-0.5 shrink-0" />{warning}</div>)}
        </div>
      )}
    </div>
  );
}
