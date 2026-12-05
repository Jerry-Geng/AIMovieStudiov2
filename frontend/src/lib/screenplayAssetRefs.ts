import type { AssetResponse, SceneScriptBreakdownShot } from "@/lib/api";

export const normalizeScreenplayAssetName = (name: string) =>
  name.trim().split(/\s+/u).join(" ").toLowerCase();

export function indexScreenplayCharacters(assets: AssetResponse[]): Map<string, AssetResponse[]> {
  const charactersByName = new Map<string, AssetResponse[]>();
  for (const asset of assets) {
    if (asset.type !== "character" || !asset.primary_image) continue;
    const name = normalizeScreenplayAssetName(asset.name);
    if (name) charactersByName.set(name, [...(charactersByName.get(name) ?? []), asset]);
  }
  return charactersByName;
}

export function suggestScreenplayCharacterIds(
  shot: SceneScriptBreakdownShot, charactersByName: Map<string, AssetResponse[]>,
): string[] {
  const ids = new Set<string>();
  for (const line of shot.dialogue_blocks ?? []) {
    const matches = charactersByName.get(normalizeScreenplayAssetName(line.character));
    if (matches?.length === 1) ids.add(matches[0].id);
  }
  return [...ids];
}
