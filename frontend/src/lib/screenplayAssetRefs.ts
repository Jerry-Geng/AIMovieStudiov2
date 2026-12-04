import type { AssetResponse, SceneResponse, SceneScriptBreakdownShot, ShotAssetRef } from "@/lib/api";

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


export interface ScreenplayAssetIndexes {
  byId: Map<string, AssetResponse>;
  charactersByName: Map<string, AssetResponse[]>;
  locationsByName: Map<string, AssetResponse[]>;
}

export const normalizeScreenplayAssetName = (name: string) =>
  name.trim().split(" ").filter(Boolean).join(" ").toLowerCase();

export const indexScreenplayAssets = (assets: AssetResponse[]): ScreenplayAssetIndexes => {
  const byId = new Map<string, AssetResponse>();
  const charactersByName = new Map<string, AssetResponse[]>();
  const locationsByName = new Map<string, AssetResponse[]>();
  for (const asset of assets) {
    byId.set(asset.id, asset);
    if (!asset.primary_image) continue;
    const key = normalizeScreenplayAssetName(asset.name);
    if (!key) continue;
    if (asset.type === "character") {
      charactersByName.set(key, [...(charactersByName.get(key) ?? []), asset]);
    }
    if (asset.type === "location") {
      locationsByName.set(key, [...(locationsByName.get(key) ?? []), asset]);
    }
  }
  return { byId, charactersByName, locationsByName };
};

const getScreenplayLocationName = (scene: SceneResponse) => {
  if (scene.screenplay_location?.trim()) return scene.screenplay_location.trim();
  const heading = scene.name.trim();
  const upperHeading = heading.toUpperCase();
  const prefixes = ["INT./EXT.", "EXT./INT.", "INT/EXT.", "EXT/INT.", "INT.", "EXT.", "INT", "EXT"];
  const prefix = prefixes.find((candidate) => upperHeading.startsWith(candidate));
  const remainder = prefix ? heading.slice(prefix.length).trim() : heading;
  const timeSeparator = remainder.indexOf(" - ");
  return (timeSeparator >= 0 ? remainder.slice(0, timeSeparator) : remainder).trim();
};

const sceneLocationRef = (scene: SceneResponse, indexes: ScreenplayAssetIndexes): ShotAssetRef | null => {
  const defaultLocationId = scene.defaults?.location_id;
  if (defaultLocationId) {
    const selected = indexes.byId.get(defaultLocationId);
    if (selected?.type === "location" && selected.primary_image) {
      return {
        asset_id: selected.id,
        asset_type: "location",
        asset_name: selected.name,
        image_path: selected.primary_image,
        retention: "fully_preserved",
      };
    }
    return null;
  }
  if (scene.reference_assets?.some((asset) => asset.asset_type === "location")) return null;

  const matches = indexes.locationsByName.get(
    normalizeScreenplayAssetName(getScreenplayLocationName(scene))
  );
  if (!matches || matches.length !== 1) return null;
  const asset = matches[0];
  if (!asset.primary_image) return null;
  return {
    asset_id: asset.id,
    asset_type: "location",
    asset_name: asset.name,
    image_path: asset.primary_image,
    retention: "fully_preserved",
  };
};

export const screenplayAssetRefs = (
  item: SceneScriptBreakdownShot,
  scene: SceneResponse,
  indexes: ScreenplayAssetIndexes,
): ShotAssetRef[] => {
  const refs: ShotAssetRef[] = [];
  const seen = new Set<string>();
  const location = sceneLocationRef(scene, indexes);
  if (location) {
    refs.push(location);
    seen.add(location.asset_id);
  }
  const selectedCharacters = Array.isArray(item.character_asset_ids)
    ? item.character_asset_ids
        .map((assetId) => indexes.byId.get(assetId))
        .filter((asset): asset is AssetResponse => !!asset && asset.type === "character")
    : (item.dialogue_blocks ?? [])
        .map((block) => {
          const matches = indexes.charactersByName.get(
            normalizeScreenplayAssetName(block.character)
          );
          return matches?.length === 1 ? matches[0] : undefined;
        })
        .filter((asset): asset is AssetResponse => !!asset);
  for (const asset of selectedCharacters) {
    if (!asset.primary_image || seen.has(asset.id)) continue;
    seen.add(asset.id);
    refs.push({
      asset_id: asset.id,
      asset_type: "character",
      asset_name: asset.name,
      image_path: asset.primary_image,
      retention: "fully_preserved",
    });
  }
  const selectedProps = Array.isArray(item.prop_asset_ids)
    ? item.prop_asset_ids
        .map((assetId) => indexes.byId.get(assetId))
        .filter((asset): asset is AssetResponse => !!asset && asset.type === "prop")
    : [];
  for (const asset of selectedProps) {
    if (!asset.primary_image || seen.has(asset.id)) continue;
    seen.add(asset.id);
    refs.push({
      asset_id: asset.id,
      asset_type: "prop",
      asset_name: asset.name,
      image_path: asset.primary_image,
      retention: "fully_preserved",
    });
  }
  return refs;
};
