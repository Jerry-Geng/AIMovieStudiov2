"use client";

import { useRef, useState } from "react";
import { Loader2, Upload } from "lucide-react";
import { useStudioLocale } from "@/components/LocaleProvider";
import { activatePrimaryImageVersion, uploadPrimaryImageVersion, type AssetResponse } from "@/lib/api";

export function AssetPrimaryVersions({
  projectId, asset, onChange, onPreview,
}: {
  projectId: string;
  asset: AssetResponse;
  onChange: (asset: AssetResponse) => void;
  onPreview: (url: string) => void;
}) {
  const zh = useStudioLocale() === "zh-CN";
  const fileInput = useRef<HTMLInputElement>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const versions = [...(asset.primary_image_versions ?? [])].sort((a, b) => b.version - a.version);

  async function update(action: () => Promise<AssetResponse>) {
    setPending(true);
    setError(null);
    try {
      onChange(await action());
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : (zh ? "更新主图失败" : "Could not update the primary image"));
    } finally {
      setPending(false);
    }
  }

  return (
    <section data-locale-ignore className="space-y-2 rounded-lg border border-studio-border bg-studio-bg p-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-studio-text">
          {zh ? "主图版本" : "Primary image versions"}
          {asset.active_primary_version != null && (
            <span className="ml-2 text-studio-accent">v{asset.active_primary_version}</span>
          )}
        </h3>
        <input
          hidden ref={fileInput} type="file"
          accept="image/png,image/jpeg,image/webp,image/gif,image/bmp,image/tiff"
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file) void update(() => uploadPrimaryImageVersion(projectId, asset.id, file));
          }}
        />
        <button
          type="button" disabled={pending}
          onClick={() => fileInput.current?.click()}
          className="flex items-center gap-1.5 rounded border border-studio-border px-2 py-1 text-[11px] text-studio-text hover:border-studio-accent/60 disabled:opacity-50"
        >
          {pending ? <Loader2 className="h-3 w-3 animate-spin" /> : <Upload className="h-3 w-3" />}
          {zh ? "上传并设为主图" : "Upload as primary"}
        </button>
      </div>
      {error && <p role="alert" className="text-xs text-studio-danger">{error}</p>}
      {versions.length > 0 && (
        <details>
          <summary className="cursor-pointer text-[11px] text-studio-muted hover:text-studio-text">
            {zh ? `版本历史（${versions.length}）` : `Version history (${versions.length})`}
          </summary>
          <ul className="mt-2 max-h-52 space-y-1 overflow-y-auto">
            {versions.map((version) => {
              const active = asset.active_primary_version === version.version;
              return (
                <li key={version.version} className="flex items-center gap-2 rounded bg-studio-panel px-2 py-1.5">
                  <button type="button" onClick={() => onPreview(version.image_url)}
                    className="h-10 w-10 shrink-0 overflow-hidden rounded bg-studio-bg"
                    aria-label={zh ? `查看版本 v${version.version}` : `Preview version v${version.version}`}>
                    <img loading="lazy" src={version.image_url} alt="" className="h-full w-full object-contain" />
                  </button>
                  <span className="min-w-0 flex-1 text-xs text-studio-text">
                    v{version.version}
                    {version.created_at && <span className="ml-2 text-[10px] text-studio-muted">{version.created_at.split("T")[0]}</span>}
                  </span>
                  {active ? (
                    <span className="shrink-0 text-[11px] text-studio-accent">{zh ? "当前主图" : "Primary"}</span>
                  ) : (
                    <button
                      type="button" disabled={pending}
                      onClick={() => { void update(() => activatePrimaryImageVersion(projectId, asset.id, version.version)); }}
                      className="shrink-0 text-[11px] text-studio-accent hover:underline disabled:opacity-50"
                    >
                      {zh ? "设为主图" : "Set as primary"}
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        </details>
      )}
    </section>
  );
}
