import type { ShotAssetRef } from "@/lib/api";

export interface ScreenplayAssetMergeResult {
  assets: ShotAssetRef[];
  added: number;
  refreshed: number;
}

/**
 * Add newly matched screenplay references and fill only missing image snapshots.
 * Existing non-empty image paths are shot-level choices and remain untouched.
 */
export function mergeScreenplayAssetRefs(
  currentAssets: ShotAssetRef[],
  desiredAssets: ShotAssetRef[],
): ScreenplayAssetMergeResult {
  const currentById = new Map<string, ShotAssetRef>(
    currentAssets.map((asset): [string, ShotAssetRef] => [asset.asset_id, asset]),
  );
  const desiredById = new Map<string, ShotAssetRef>(
    desiredAssets.map((asset): [string, ShotAssetRef] => [asset.asset_id, asset]),
  );
  const additions = desiredAssets.filter((asset) => !currentById.has(asset.asset_id));
  const refreshIds = new Set(
    desiredAssets
      .filter((asset) => {
        const current = currentById.get(asset.asset_id);
        return !!current && !current.image_path && !!asset.image_path;
      })
      .map((asset) => asset.asset_id),
  );

  const assets = currentAssets.map((current) => {
    const latest = desiredById.get(current.asset_id);
    return latest && refreshIds.has(current.asset_id) && latest.image_path
      ? { ...current, image_path: latest.image_path }
      : current;
  });

  return {
    assets: [...assets, ...additions],
    added: additions.length,
    refreshed: refreshIds.size,
  };
}
