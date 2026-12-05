"use client";

import { useEffect, useState } from "react";
import { Check, ClipboardList, Loader2 } from "lucide-react";
import {
  fetchDesignSheets,
  updateDesignSheet,
  type AssetResponse,
  type DesignSheetRecord,
  type DesignSheetStatus,
} from "@/lib/api";

const purposeLabels: Record<string, string> = {
  primary: "Primary image", turnaround: "Turnaround", front: "Front view", side: "Side view", back: "Back view",
  three_quarter: "Three-quarter", expression: "Expression", wardrobe: "Wardrobe", location: "Location", prop: "Prop",
  style: "Style", effect: "Effect", other: "Other",
};

const statusLabels: Record<DesignSheetStatus, string> = {
  draft: "Draft", approved: "Approved", rejected: "Rejected",
};

export function DesignWorkflowPanel({ projectId, asset, refreshToken = 0 }: { projectId: string; asset: AssetResponse; refreshToken?: number }) {
  const [sheets, setSheets] = useState<DesignSheetRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [updatingId, setUpdatingId] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    fetchDesignSheets(projectId, asset.id).then((response) => {
      if (!active) return;
      setSheets(response.sheets);
      setLoading(false);
    }).catch((reason) => {
      if (!active) return;
      setError(reason instanceof Error ? reason.message : "Failed to load design workflow");
      setLoading(false);
    });
    return () => { active = false; };
  }, [asset.id, projectId, refreshToken]);

  const changeStatus = async (sheet: DesignSheetRecord, status: DesignSheetStatus) => {
    setUpdatingId(sheet.id);
    setError("");
    try {
      const updated = await updateDesignSheet(projectId, asset.id, sheet.id, { expected_revision: sheet.revision, status });
      setSheets((current) => current.map((item) => item.id === updated.id ? updated : item));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Failed to update design sheet");
    } finally {
      setUpdatingId(null);
    }
  };

  return (
    <div className="rounded-xl border border-studio-border bg-studio-bg/60">
      <div className="flex items-center gap-2 px-3 py-2">
        <ClipboardList className="h-3.5 w-3.5 text-studio-accent" />
        <p className="flex-1 text-[10px] font-semibold uppercase tracking-wider text-studio-muted">Design workflow</p>
        <span className="text-[9px] text-studio-muted">{sheets.length} records</span>
      </div>
      <div className="border-t border-studio-border px-3 py-2">
        {loading && <div className="flex items-center gap-1 text-[10px] text-studio-muted"><Loader2 className="h-3 w-3 animate-spin" />Loading workflow...</div>}
        {!loading && sheets.length === 0 && <p className="text-[10px] leading-4 text-studio-muted">Generated turnaround, view, expression, and wardrobe images will appear here with purpose, source, version, and review status.</p>}
        <div className="space-y-1.5">{sheets.map((sheet) => {
          const sourceLabel = [sheet.source?.model_id, sheet.source?.template_id, sheet.source?.seed !== undefined && sheet.source?.seed !== null ? `seed ${sheet.source.seed}` : ""].filter(Boolean).join(" · ") || "manual record";
          return <div key={sheet.id} className="rounded border border-studio-border bg-studio-panel/50 p-2">
            <div className="flex items-center gap-1.5"><span className="flex-1 text-[10px] font-medium text-studio-text">{purposeLabels[sheet.purpose] || sheet.purpose} · v{sheet.version}</span><select value={sheet.status} disabled={updatingId === sheet.id} onChange={(event) => void changeStatus(sheet, event.target.value as DesignSheetStatus)} className="rounded border border-studio-border bg-studio-bg px-1.5 py-0.5 text-[9px] text-studio-muted">{(Object.keys(statusLabels) as DesignSheetStatus[]).map((status) => <option key={status} value={status}>{statusLabels[status]}</option>)}</select>{sheet.status === "approved" && <Check className="h-3 w-3 text-emerald-300" />}</div>
            <div className="mt-1 flex items-center gap-1.5 text-[9px] text-studio-muted"><a href={sheet.path} target="_blank" rel="noreferrer" className="max-w-[210px] truncate text-studio-accent hover:underline">{sheet.path}</a><span>·</span><span className="truncate">{sourceLabel}</span></div>
            {sheet.notes && <p className="mt-1 text-[9px] text-studio-muted">{sheet.notes}</p>}
            <p className="mt-1 text-[9px] text-studio-muted">{new Date(sheet.updated_at).toLocaleString()} · revision {sheet.revision}</p>
          </div>;
        })}</div>
        {error && <p className="mt-1 text-[10px] text-red-300">{error}</p>}
      </div>
    </div>
  );
}
