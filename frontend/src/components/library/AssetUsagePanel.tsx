"use client";

import { useEffect, useState } from "react";
import { ChevronRight, RefreshCw } from "lucide-react";
import { useStudioLocale } from "@/components/LocaleProvider";
import { fetchAssetUsage, type AssetResponse, type AssetUsage, type AssetUsageSource, type AssetUsageTarget } from "@/lib/api";

const categories = ["shots", "plans", "scenes"] as const;
type UsageCategory = (typeof categories)[number];

const labels: Record<AssetUsageSource, [string, string]> = {
  scene_default: ["场次默认", "Scene default"],
  scene_reference: ["场次引用", "Scene reference"],
  heading_match: ["标题匹配", "Heading match"],
  plan_selection: ["计划勾选", "Plan selection"],
  dialogue_match: ["对白匹配", "Dialogue match"],
  scene_inherited: ["场次继承", "Inherited from scene"],
  plan_synced: ["计划同步", "From plan"],
  shot_manual: ["手动绑定", "Manual binding"],
  existing_binding: ["已有绑定", "Existing binding"],
};

export function AssetUsagePanel({
  projectId, asset, onOpen,
}: {
  projectId: string;
  asset: AssetResponse;
  onOpen: (target: AssetUsageTarget) => void;
}) {
  const zh = useStudioLocale() === "zh-CN";
  const [opened, setOpened] = useState(false);
  const [category, setCategory] = useState<UsageCategory>("shots");
  const [pinnedOnly, setPinnedOnly] = useState(false);
  const [revision, setRevision] = useState(0);
  const [usage, setUsage] = useState<AssetUsage | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!opened) return;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void fetchAssetUsage(projectId, asset.id, controller.signal).then((data) => {
      if (!controller.signal.aborted) setUsage(data);
    }).catch((failure) => {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Request failed");
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [opened, projectId, asset.id, asset.updated_at, revision]);

  const categoryName = {
    shots: zh ? "镜头" : "Shots",
    plans: zh ? "分镜计划" : "Plans",
    scenes: zh ? "场次" : "Scenes",
  };
  const refLabel = (kind: AssetUsage["shots"][number]["reference_kind"], version: number | null) => {
    if (kind === "pinned") return (zh ? "锁定" : "Pinned") + ` v${version}`;
    if (kind === "current") return (zh ? "跟随主图" : "Follow primary") + (version ? ` v${version}` : "");
    if (kind === "sheet") return zh ? "跟随角色设定图" : "Follow character sheet";
    if (kind === "missing") return zh ? "无参考图" : "No reference image";
    return zh ? "使用已存快照" : "Saved snapshot";
  };
  const rows = !usage ? [] : category === "shots"
    ? usage.shots.filter((item) => !pinnedOnly || item.reference_kind === "pinned").map((item) => ({
      key: item.shot_id,
      target: { kind: "shot", shotId: item.shot_id, sceneId: item.scene_id } as const,
      name: item.name,
      detail: [item.scene_name, refLabel(item.reference_kind, item.reference_version), item.hidden && (zh ? "隐藏镜头" : "Hidden shot")].filter(Boolean).join(" · "),
      sources: item.sources,
      pinned: item.reference_kind === "pinned",
    }))
    : category === "plans"
      ? usage.plans.map((item) => ({
        key: `${item.scene_id}:${item.plan_index}`,
        target: { kind: "plan", sceneId: item.scene_id, index: item.plan_index } as const,
        name: item.name,
        detail: item.scene_name,
        sources: item.sources,
        pinned: false,
      }))
      : usage.scenes.map((item) => ({
        key: item.scene_id,
        target: { kind: "scene", sceneId: item.scene_id } as const,
        name: item.name,
        detail: "",
        sources: item.sources,
        pinned: false,
      }));

  return (
    <details data-locale-ignore onToggle={(event) => setOpened(event.currentTarget.open)}
      className="rounded-lg border border-studio-border bg-studio-bg p-2.5">
      <summary className="cursor-pointer text-xs font-semibold text-studio-text">
        {zh ? "素材使用情况" : "Asset usage"}
      </summary>
      {opened && (
        <div className="mt-2 space-y-2">
          <div className="flex flex-wrap items-center gap-1">
            {categories.map((item) => (
              <button key={item} type="button" onClick={() => setCategory(item)}
                aria-pressed={category === item}
                className={"rounded border px-1.5 py-1 text-[11px] " + (item === category
                  ? "border-studio-accent/40 text-studio-accent" : "border-studio-border text-studio-muted hover:text-studio-text")}>
                {categoryName[item]} {usage ? usage[item].length : ""}
              </button>
            ))}
            <button type="button" onClick={() => setRevision((value) => value + 1)} disabled={loading}
              aria-label={zh ? "刷新使用情况" : "Refresh usage"}
              className="ml-auto rounded border border-studio-border p-1.5 text-studio-muted hover:text-studio-text disabled:opacity-40">
              <RefreshCw className={"h-3 w-3 " + (loading ? "animate-spin" : "")} />
            </button>
          </div>
          {category === "shots" && (
            <label className="flex items-center gap-1.5 text-[11px] text-studio-muted">
              <input type="checkbox" checked={pinnedOnly} className="accent-studio-accent"
                onChange={(event) => setPinnedOnly(event.target.checked)} />
              {zh ? "仅显示锁定版本的镜头" : "Pinned versions only"}
            </label>
          )}
          {error && <p role="alert" className="text-[11px] text-studio-danger">{error}</p>}
          {rows.length > 0 ? (
            <ul className="max-h-48 space-y-1 overflow-y-auto">
              {rows.map((row) => (
                <li key={row.key}>
                  <button type="button" onClick={() => onOpen(row.target)}
                    className="flex w-full items-center gap-2 rounded bg-studio-panel px-2 py-1.5 text-left hover:bg-studio-panelHover">
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-xs text-studio-text" title={row.name}>
                        {row.name || (zh ? "未命名" : "Untitled")}
                      </span>
                      <span className={"block truncate text-[10px] " + (row.pinned ? "text-studio-accent" : "text-studio-muted")}>
                        {[row.detail, ...row.sources.map((source) => labels[source][zh ? 0 : 1])].filter(Boolean).join(" · ")}
                      </span>
                    </span>
                    <ChevronRight className="h-3.5 w-3.5 shrink-0 text-studio-muted" />
                  </button>
                </li>
              ))}
            </ul>
          ) : !error && (
            <p className="px-1 text-[11px] text-studio-muted">
              {!usage || loading ? (zh ? "正在读取引用…" : "Loading usage…")
                : (zh ? "这里暂无引用" : "No references here")}
            </p>
          )}
        </div>
      )}
    </details>
  );
}
