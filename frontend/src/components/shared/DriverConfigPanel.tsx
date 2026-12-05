"use client";

import { useCallback, useEffect, useState } from "react";
import { Activity, AlertCircle, CheckCircle2, Loader2, RefreshCw, ShieldCheck } from "lucide-react";
import { getDriverConfig, type DriverConfigStatus } from "@/lib/api";

const STATUS_LABELS: Record<string, string> = {
  healthy: "Healthy",
  configured: "Configured",
  ready: "Ready",
  missing_credentials: "Missing credentials",
  missing_workflow: "Missing workflow",
  unreachable: "Unreachable",
  unauthorized: "Unauthorized",
  error: "Error",
};

function statusClass(status: string): string {
  if (["healthy", "configured", "ready"].includes(status)) return "text-green-400";
  if (["missing_credentials", "missing_workflow", "unreachable"].includes(status)) return "text-yellow-400";
  return "text-studio-danger";
}

function DriverCard({ driver }: { driver: DriverConfigStatus }) {
  const good = ["healthy", "configured", "ready"].includes(driver.status);
  return (
    <div className="rounded-lg border border-studio-border bg-studio-bg p-3">
      <div className="flex items-start gap-2">
        {good ? <CheckCircle2 className="w-3.5 h-3.5 text-green-400 mt-0.5 shrink-0" /> : <AlertCircle className={`w-3.5 h-3.5 mt-0.5 shrink-0 ${statusClass(driver.status)}`} />}
        <div className="min-w-0 flex-1">
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <div className="text-xs font-medium truncate">{driver.display_name}</div>
              <div className="text-[9px] text-studio-muted font-mono truncate">{driver.driver_id}</div>
            </div>
            <span className={`text-[9px] shrink-0 ${statusClass(driver.status)}`}>
              {STATUS_LABELS[driver.status] || driver.status}
            </span>
          </div>
          <div className="flex flex-wrap gap-1 mt-1.5">
            <span className="px-1.5 py-0.5 text-[9px] rounded-full bg-studio-border/50 text-studio-muted">{driver.kind}</span>
            <span className="px-1.5 py-0.5 text-[9px] rounded-full bg-studio-border/50 text-studio-muted">{driver.category}</span>
            {driver.credential_ref && (
              <span className="flex items-center gap-1 px-1.5 py-0.5 text-[9px] rounded-full bg-studio-border/50 text-studio-muted">
                <ShieldCheck className="w-2.5 h-2.5" />
                {driver.credential_ref}
              </span>
            )}
          </div>
          {driver.endpoint && <p className="mt-1.5 text-[9px] text-studio-muted font-mono truncate">{driver.endpoint}</p>}
          <p className="mt-1 text-[10px] text-studio-muted leading-relaxed">{driver.detail}</p>
          {driver.model_ids.length > 0 && (
            <p className="mt-1 text-[9px] text-studio-muted/70 truncate" title={driver.model_ids.join(", ")}>
              Models: {driver.model_ids.join(", ")}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

export function DriverConfigPanel() {
  const [drivers, setDrivers] = useState<DriverConfigStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await getDriverConfig();
      setDrivers(response.drivers);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load driver status");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-3">
      <div className="flex items-start gap-2">
        <Activity className="w-4 h-4 text-studio-accent mt-0.5 shrink-0" />
        <p className="flex-1 text-[11px] text-studio-muted leading-relaxed">
          Configuration and health are server-side. This panel exposes only endpoint metadata, credential references, and masked status; raw keys and ComfyUI auth tokens are never returned.
        </p>
        <button type="button" onClick={() => void load()} disabled={loading} className="p-1.5 rounded-lg border border-studio-border text-studio-muted hover:text-studio-text hover:border-studio-accent/50 disabled:opacity-40" title="Refresh driver status">
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>
      {error && <p className="text-[10px] text-studio-danger">{error}</p>}
      {loading ? (
        <div className="flex items-center gap-2 text-xs text-studio-muted py-3">
          <Loader2 className="w-3.5 h-3.5 animate-spin" />
          Checking server-side drivers...
        </div>
      ) : drivers.length === 0 ? (
        <p className="text-[10px] text-studio-muted text-center py-3">No driver configuration found.</p>
      ) : (
        <div className="space-y-2 max-h-[28rem] overflow-y-auto pr-1">
          {drivers.map((driver) => <DriverCard key={`${driver.kind}:${driver.driver_id}`} driver={driver} />)}
        </div>
      )}
    </div>
  );
}
