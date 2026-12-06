/**
 * AI Movie Studio 2 - API Client
 * 
 * All backend API calls go through this module.
 */

const API_BASE = "/api";


export type SceneQueueKind = "frame" | "video";
export interface RecoverableSceneQueue {
  sceneId: string;
  kind: SceneQueueKind;
  status: "running" | "paused" | "failed";
  updatedAt: string;
}

export async function fetchSceneQueue(
  projectId: string,
  sceneId: string,
  kind: SceneQueueKind,
): Promise<Record<string, any> | null> {
  const url = `${API_BASE}/queues/${encodeURIComponent(projectId)}/${encodeURIComponent(sceneId)}/${kind}`;
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) throw new Error(`Could not load scene queue (HTTP ${response.status})`);
  const payload = await response.json();
  return payload.state || null;
}

export async function saveSceneQueue(
  projectId: string,
  sceneId: string,
  kind: SceneQueueKind,
  state: Record<string, any>,
): Promise<Record<string, any>> {
  const url = `${API_BASE}/queues/${encodeURIComponent(projectId)}/${encodeURIComponent(sceneId)}/${kind}`;
  const response = await fetch(url, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state),
    keepalive: true,
  });
  if (!response.ok) throw new Error(`Could not save scene queue (HTTP ${response.status})`);
  const payload = await response.json();
  return payload.state;
}

async function postSceneQueueAction(
  projectId: string,
  sceneId: string,
  kind: SceneQueueKind,
  action: "start" | "pause" | "resume" | "retry",
  body?: Record<string, any>,
): Promise<Record<string, any>> {
  const url = `${API_BASE}/queues/${encodeURIComponent(projectId)}/${encodeURIComponent(sceneId)}/${kind}/${action}`;
  const response = await fetch(url, {
    method: "POST",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail || `Scene queue ${action} failed (HTTP ${response.status})`);
  }
  const payload = await response.json();
  return payload.state;
}

export function startSceneQueue(projectId: string, sceneId: string, kind: SceneQueueKind, state: Record<string, any>) {
  return postSceneQueueAction(projectId, sceneId, kind, "start", state);
}

export function pauseSceneQueue(projectId: string, sceneId: string, kind: SceneQueueKind) {
  return postSceneQueueAction(projectId, sceneId, kind, "pause");
}

export function resumeSceneQueue(projectId: string, sceneId: string, kind: SceneQueueKind) {
  return postSceneQueueAction(projectId, sceneId, kind, "resume");
}

export function retrySceneQueue(
  projectId: string,
  sceneId: string,
  kind: SceneQueueKind,
  settings?: {
    modelId?: string;
    fallbackModelIds?: string[];
    modelCandidates?: string[];
    retryPolicy?: QueueRetryPolicy;
    rateLimitSeconds?: number;
    durationSeconds?: number;
    resolution?: "native" | "fast";
    shotIds?: string[];
  },
) {
  return postSceneQueueAction(projectId, sceneId, kind, "retry", settings);
}

export type ProjectQueueStatus = "running" | "paused" | "completed" | "failed";
export interface QueueRetryPolicy {
  maxAttempts: number;
  backoffSeconds: number;
  maxBackoffSeconds: number;
}
export interface QueueAttempt {
  attempt: number;
  modelId: string;
  status: "submitting" | "submitted" | "completed" | "failed";
  error?: string;
  startedAt?: string;
  finishedAt?: string;
}
export interface QueueFailureSummary {
  total: number;
  completed: number;
  failed: number;
  pending: number;
  attempts: number;
  retriedShots: number;
  fallbackShots: number;
  byModel: Record<string, number>;
}
export interface ProjectQueueScenePlan {
  sceneId: string;
  shotIds: string[];
}
export interface ProjectQueueSceneState extends ProjectQueueScenePlan {
  status: "pending" | "running" | "completed" | "failed";
  completedShotIds: string[];
  failedShots: { shotId: string; name: string; error: string }[];
  attempts?: Record<string, QueueAttempt[]>;
  retryShotIds?: string[];
  errorMessage?: string;
}
export interface ProjectQueueState {
  version: 1;
  batchId: string;
  projectId: string;
  kind: SceneQueueKind;
  modelId: string;
  modelCandidates?: string[];
  originalModelId?: string;
  retryPolicy?: QueueRetryPolicy;
  rateLimitSeconds?: number;
  durationSeconds?: number;
  resolution?: "native" | "fast";
  scenes: ProjectQueueSceneState[];
  completedSceneIds: string[];
  failedSceneIds: string[];
  currentSceneId: string | null;
  status: ProjectQueueStatus;
  updatedAt: string;
  errorMessage?: string;
  failureSummary?: QueueFailureSummary;
}
export interface ProjectQueueSnapshot {
  state: ProjectQueueState | null;
  currentQueue: {
    status: ProjectQueueStatus;
    shotIds: string[];
    completedShotIds: string[];
    failedShots: { shotId: string; name: string; error: string }[];
    activeShotId?: string;
    activeModelId?: string;
    retryShotId?: string;
    retryAt?: number;
    failureSummary?: QueueFailureSummary;
  } | null;
}

async function postProjectQueueAction(
  projectId: string,
  kind: SceneQueueKind,
  action: "start" | "pause" | "resume" | "retry",
  body?: Record<string, any>,
): Promise<ProjectQueueSnapshot> {
  const url = `${API_BASE}/queues/projects/${encodeURIComponent(projectId)}/batch/${kind}/${action}`;
  const response = await fetch(url, {
    method: "POST",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail || `Project queue ${action} failed (HTTP ${response.status})`);
  }
  return response.json();
}

export async function fetchProjectQueue(
  projectId: string,
  kind: SceneQueueKind,
): Promise<ProjectQueueSnapshot> {
  const url = `${API_BASE}/queues/projects/${encodeURIComponent(projectId)}/batch/${kind}`;
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) throw new Error(`Could not load project queue (HTTP ${response.status})`);
  return response.json();
}

export function startProjectQueue(
  projectId: string,
  kind: SceneQueueKind,
  request: {
    modelId: string;
    scenes: ProjectQueueScenePlan[];
    fallbackModelIds?: string[];
    modelCandidates?: string[];
    retryPolicy?: QueueRetryPolicy;
    rateLimitSeconds?: number;
    durationSeconds?: number;
    resolution?: "native" | "fast";
  },
): Promise<ProjectQueueSnapshot> {
  return postProjectQueueAction(projectId, kind, "start", request);
}

export function pauseProjectQueue(projectId: string, kind: SceneQueueKind): Promise<ProjectQueueSnapshot> {
  return postProjectQueueAction(projectId, kind, "pause");
}

export function resumeProjectQueue(projectId: string, kind: SceneQueueKind): Promise<ProjectQueueSnapshot> {
  return postProjectQueueAction(projectId, kind, "resume");
}

export function retryProjectQueue(
  projectId: string, kind: SceneQueueKind, target?: { sceneId: string; shotId: string },
): Promise<ProjectQueueSnapshot> {
  return postProjectQueueAction(projectId, kind, "retry", target);
}

export async function fetchRecoverableSceneQueue(projectId: string): Promise<RecoverableSceneQueue | null> {
  const response = await fetch(`${API_BASE}/queues/projects/${encodeURIComponent(projectId)}/recoverable`, { cache: "no-store" });
  if (!response.ok) throw new Error(`Could not find a recoverable scene queue (HTTP ${response.status})`);
  const payload = await response.json();
  return payload.queue || null;
}

// =============================================================================
// Types
// =============================================================================

export interface DriverInfo {
  driver_id: string;
  display_name: string;
  category: "local" | "cloud";
  description?: string;
  supported_features: string[];
  max_width?: number;
  max_height?: number;
  max_duration_seconds?: number;
  requires_api_key: boolean;
  api_key_env_var?: string;
  max_reference_images?: number;
  max_reference_videos?: number;
  max_reference_audio?: number;
  max_total_references?: number;
  resolution_tiers?: string[];
  supports_loras?: boolean;
  supports_megapixels?: boolean;
  supports_audio_input?: boolean;
}

export interface DriversList {
  image: DriverInfo[];
  video: DriverInfo[];
  audio: DriverInfo[];
}

export interface ModelCapabilityRequirements {
  minReferenceImages?: number;
  minReferenceVideos?: number;
  minReferenceAudio?: number;
  minTotalReferences?: number;
  minWidth?: number;
  minHeight?: number;
  minDurationSeconds?: number;
  requiresAudioInput?: boolean;
  requiresLoras?: boolean;
}

export interface ModelCapabilityDescriptor {
  supported_features?: string[];
  max_width?: number | null;
  max_height?: number | null;
  max_duration_seconds?: number | null;
  max_reference_images?: number | null;
  max_reference_videos?: number | null;
  max_reference_audio?: number | null;
  max_total_references?: number | null;
  supports_loras?: boolean;
  supports_audio_input?: boolean;
  estimated_vram_gb?: number | null;
  concurrency_limit?: number;
  compute_unit?: string;
  estimate_basis?: string;
  cost_estimate_available?: boolean;
  cost_currency?: string | null;
  cost_basis?: string;
}

export function supportsModelRequirements(
  model: ModelCapabilityDescriptor,
  requirements: ModelCapabilityRequirements = {},
): boolean {
  const features = model.supported_features || [];
  const maxImages = model.max_reference_images ?? 0;
  const maxVideos = model.max_reference_videos ?? 0;
  const maxAudio = model.max_reference_audio ?? 0;
  const maxTotal = model.max_total_references ?? 0;

  if ((requirements.minReferenceImages ?? 0) > maxImages) return false;
  if ((requirements.minReferenceVideos ?? 0) > maxVideos) return false;
  if ((requirements.minReferenceAudio ?? 0) > maxAudio) return false;
  if ((requirements.minTotalReferences ?? 0) > maxTotal) return false;
  if (requirements.minWidth !== undefined && (model.max_width == null || model.max_width < requirements.minWidth)) return false;
  if (requirements.minHeight !== undefined && (model.max_height == null || model.max_height < requirements.minHeight)) return false;
  if (requirements.minDurationSeconds !== undefined && (model.max_duration_seconds == null || model.max_duration_seconds < requirements.minDurationSeconds)) return false;
  if (requirements.requiresAudioInput && !(model.supports_audio_input || maxAudio > 0 || features.includes("audio_lock") || features.includes("image_audio_to_video") || features.includes("native_audio"))) return false;
  if (requirements.requiresLoras && !model.supports_loras) return false;
  return true;
}

export type ModelCatalogModality = "image" | "video" | "audio" | "text" | "analysis" | "editing";

export interface ModelCatalogEntry extends ModelCapabilityDescriptor {
  model_id: string;
  display_name: string;
  modality: ModelCatalogModality;
  entry_type: "driver" | "service";
  category: string;
  description: string;
  source_driver?: string | null;
  supported_features: string[];
  available: boolean;
  availability_reason?: string | null;
  requires_api_key: boolean;
  api_key_env_var?: string | null;
  resolution_tiers: string[];
}

export interface ModelCatalogResponse {
  version: number;
  models: ModelCatalogEntry[];
}

export type ResourceEstimateModality = "image" | "video" | "audio";

export interface ResourceEstimateRequest {
  model_id: string;
  modality: ResourceEstimateModality;
  count?: number;
  width?: number;
  height?: number;
  duration_seconds?: number;
  resolution_tier?: string;
  reference_count?: number;
  steps?: number;
}

export interface ResourceEstimate {
  model_id: string;
  display_name: string;
  modality: ResourceEstimateModality;
  count: number;
  width?: number | null;
  height?: number | null;
  duration_seconds?: number | null;
  resolution_tier?: string | null;
  reference_count: number;
  concurrency_limit: number;
  estimated_wall_seconds: number;
  estimated_compute_seconds: number;
  estimated_vram_gb?: number | null;
  compute_unit: string;
  estimated_cost?: number | null;
  cost_currency?: string | null;
  cost_basis: string;
  estimate_basis: string;
  warnings: string[];
}

export interface ModelCatalogQuery extends ModelCapabilityRequirements {
  modality?: ModelCatalogModality;
}

export interface PrimaryImageVersion {
  version: number;
  image_url: string;
  created_at?: string | null;
  generation_prompt?: string | null;
}

export interface AssetResponse {
  id: string;
  project_id: string;
  type: string;
  name: string;
  version: number;
  status: string;
  primary_image: string | null;
  primary_image_versions?: PrimaryImageVersion[];
  active_primary_version?: number | null;
  character_sheet_path?: string | null;
  use_character_sheet_for_generation?: boolean;
  thumbnail: string | null;
  folder_path: string | null;
  tags: string[];
  description: string | null;
  generation_prompt?: string | null;
  character_data?: any;
  location_data?: any;
  created_at: string;
  updated_at: string;
}

export type WorldCardKind = "character" | "location" | "prop" | "style" | "vehicle" | "effect";
export type WorldCardScope = "project" | "shared";

export interface WorldCardState {
  name: string;
  description: string;
}

export interface WorldCardRelationship {
  target_name: string;
  relation: string;
  target_card_id?: string | null;
}

export interface WorldCard {
  id: string;
  project_id: string;
  kind: WorldCardKind;
  name: string;
  scope: WorldCardScope;
  linked_asset_id: string | null;
  project_ids: string[];
  summary: string;
  traits: string[];
  wardrobe_states: WorldCardState[];
  relationships: WorldCardRelationship[];
  timeline_states: WorldCardState[];
  style_bible: Record<string, string>;
  notes: string;
  revision: number;
  history_count: number;
  updated_at: string;
}

export interface WorldCardsResponse {
  project_id: string;
  cards: WorldCard[];
}

export interface WorldCardWriteRequest {
  project_id?: string;
  kind?: WorldCardKind;
  name?: string;
  scope?: WorldCardScope;
  linked_asset_id?: string | null;
  project_ids?: string[];
  summary?: string;
  traits?: string[];
  wardrobe_states?: WorldCardState[];
  relationships?: WorldCardRelationship[];
  timeline_states?: WorldCardState[];
  style_bible?: Record<string, string>;
  notes?: string;
  expected_revision?: number;
}

export interface WorldCardHistory {
  project_id: string;
  card_id: string;
  revision: number;
  versions: { revision: number; updated_at: string; snapshot: Record<string, any> }[];
}

export type DesignSheetPurpose = "primary" | "turnaround" | "front" | "side" | "back" | "three_quarter" | "expression" | "wardrobe" | "location" | "prop" | "style" | "effect" | "other";
export type DesignSheetStatus = "draft" | "approved" | "rejected";

export interface DesignSheetRecord {
  id: string;
  asset_id: string;
  purpose: DesignSheetPurpose;
  path: string;
  version: number;
  revision: number;
  status: DesignSheetStatus;
  source: Record<string, any>;
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface DesignSheetsResponse {
  project_id: string;
  asset_id: string;
  sheets: DesignSheetRecord[];
}

export type AssetUsageTarget =
  | { kind: "scene"; sceneId: string }
  | { kind: "plan"; sceneId: string; index: number }
  | { kind: "shot"; sceneId: string | null; shotId: string };

export type AssetUsageSource =
  | "scene_default" | "scene_reference" | "heading_match"
  | "plan_selection" | "dialogue_match" | "scene_inherited" | "plan_synced"
  | "shot_manual" | "existing_binding";

export interface AssetUsage {
  scenes: { scene_id: string; name: string; sources: AssetUsageSource[] }[];
  plans: { scene_id: string; scene_name: string; plan_index: number; name: string; sources: AssetUsageSource[] }[];
  shots: {
    shot_id: string;
    scene_id: string | null;
    scene_name: string | null;
    name: string;
    sources: AssetUsageSource[];
    reference_kind: "pinned" | "current" | "sheet" | "snapshot" | "missing";
    reference_version: number | null;
    hidden: boolean;
  }[];
}

export interface GenerationResponse {
  job_id: string;
  status: string;
  image_urls?: string[];
  image_paths?: string[];
  video_url?: string;
  video_path?: string;
  audio_url?: string;
  audio_path?: string;
  error_message?: string;
  metadata?: any;
  sub_jobs?: { angle: string; sub_job_id: string; status?: string; error_message?: string | null }[];
}

export interface VideoTake {
  id: string;
  path: string;
  seed: number | null;
  prompt: string;
  negative_prompt: string | null;
  model_id: string;
  camera_movement: any;
  mode: string;
  created_at: string;
  selected: boolean;
  resolution?: "native" | "fast";
  approved_for_final?: boolean;
  source_draft_take_id?: string | null;
  reference_image_paths?: string[];
  retake_of?: string;
  retake_range?: [number, number];
}

export type VideoReviewMarkerCategory = "motion" | "identity" | "face" | "hands" | "background" | "lighting" | "audio" | "other";

export interface VideoReviewMarker {
  id?: string;
  frame_index: number;
  time_seconds: number;
  category: VideoReviewMarkerCategory;
  note: string;
  prompt?: string | null;
}

export interface VideoReviewRecord {
  id: string;
  project_id: string;
  shot_id: string;
  take_id: string;
  source_path: string;
  markers: VideoReviewMarker[];
  notes: string;
  retake_prompt?: string | null;
  retake_history: Array<{
    take_id: string;
    source_take_id: string;
    source_path: string;
    replacement_path: string;
    retake_range?: [number, number] | null;
    timeline_clip_ids: string[];
    committed_at: string;
  }>;
  status: string;
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface VideoReviewTakeSummary {
  id: string;
  path: string;
  selected: boolean;
  model_id?: string | null;
  prompt?: string | null;
  created_at?: string | null;
  retake_of?: string | null;
  retake_range?: [number, number] | null;
  review_id?: string | null;
}

export interface VideoReviewResponse {
  project_id: string;
  shot_id: string;
  shot_name: string;
  current_video_path: string | null;
  selected_take_id: string | null;
  takes: VideoReviewTakeSummary[];
  reviews: VideoReviewRecord[];
}

export interface VideoReviewCommitResponse {
  status: string;
  review: VideoReviewRecord;
  replacement_take_id: string;
  timeline: {
    updated_clip_ids: string[];
    preserved_clip_fields: Record<string, {
      startTime: number | null;
      trimInSeconds: number | null;
      trimOutSeconds: number | null;
      groupId?: string | null;
    }>;
  };
  source_relation: {
    source_take_id: string;
    replacement_take_id: string;
    source_path: string;
    replacement_path: string;
    retake_range?: [number, number] | null;
  };
}

export type VideoEditScope = "visual" | "story" | "environment" | "style" | "region";

export interface VideoEditRegion {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface VideoEditRequestInput {
  source_take_id: string;
  scope: VideoEditScope;
  instruction: string;
  start_seconds: number;
  end_seconds: number;
  model_id: string;
  seed?: number;
  region?: VideoEditRegion;
  extra_params?: Record<string, any>;
}

export interface VideoEditRequestRecord {
  id: string;
  project_id: string;
  shot_id: string;
  source_take_id: string;
  source_path: string;
  scope: VideoEditScope;
  instruction: string;
  start_seconds: number;
  end_seconds: number;
  model_id: string;
  seed?: number | null;
  region?: VideoEditRegion | null;
  extra_params?: Record<string, any>;
  compiled_prompt: string;
  status: string;
  created_at: string;
  updated_at: string;
  job_id?: string | null;
  replacement_take_id?: string | null;
  error?: string | null;
  accepted_at?: string | null;
  rejected_at?: string | null;
  rolled_back_at?: string | null;
  replace_timeline?: boolean;
  timeline_clip_ids?: string[];
  rollback_timeline_clip_ids?: string[];
  source_take?: VideoReviewTakeSummary | null;
  replacement_take?: VideoReviewTakeSummary | null;
}

export interface VideoEditListResponse {
  project_id: string;
  shot_id: string;
  requests: VideoEditRequestRecord[];
}

export interface VideoEditDecisionResponse extends VideoEditRequestRecord {
  timeline?: {
    updated_clip_ids: string[];
    preserved_clip_fields: Record<string, {
      startTime: number | null;
      trimInSeconds: number | null;
      trimOutSeconds: number | null;
      groupId?: string | null;
    }>;
  };
  source_relation?: {
    source_take_id: string;
    replacement_take_id: string;
    source_path: string;
    replacement_path: string;
    edit_range?: [number, number];
  };
  generation?: ShotVideoResponse;
}

export interface ShotResponse {
  id: string;
  project_id: string;
  scene_id: string | null;
  name: string;
  shot_type: string;
  status: string;
  description: string;
  notes: string | null;
  script_breakdown_index?: number | null;
  sequence_order: number;
  assets: any[];
  scene_asset_ids?: string[];
  shot_asset_ids?: string[];
  excluded_scene_asset_ids?: string[];
  frame_image_path: string | null;
  angle_images: Record<string, string>;
  view_variants?: ViewVariant[];
  panorama_path?: string | null;
  video_clip_path: string | null;
  video_takes: VideoTake[];
  audio_clip_path: string | null;
  last_frame_path: string | null;
  camera_params: any;
  camera_movement: any;
  planned_video_duration_seconds?: number | null;
  generation_recipe: any;
  created_at: string;
  updated_at: string;
  hidden?: boolean;
}

export type ViewVariantKind = "camera_angle" | "panorama";

export interface ViewVariant {
  id: string;
  kind: ViewVariantKind;
  label: string;
  path: string;
  source_shot_id: string;
  source_image_path: string;
  model_id: string;
  prompt: string;
  angle?: string | null;
  projection?: string | null;
  asset_id?: string | null;
  metadata?: Record<string, any>;
  registered_at?: string;
}

export type ShotRowColor = "none" | "red" | "amber" | "green" | "blue" | "purple";
export type ShotReviewStatus = "unreviewed" | "in_review" | "approved" | "needs_changes" | "rejected";

export interface ShotRow {
  shot: ShotResponse;
  prompt: string;
  color: ShotRowColor;
  review_status: ShotReviewStatus;
  source_version: number;
  source_hash: string | null;
  source_updated_at: string | null;
}

export interface ShotRowsResponse {
  project_id: string;
  rows: ShotRow[];
}

export type ReferenceKind = "character" | "location" | "prop" | "style" | "first_frame" | "last_frame" | "motion";
export type ReferenceOperation = "image" | "video";
export type ReferenceMediaType = "image" | "video";

export interface ReferencePackageEntry {
  id: string;
  kind: ReferenceKind;
  path: string;
  label: string;
  asset_id?: string | null;
  media_type: ReferenceMediaType;
}

export interface ReferencePackageValidation {
  valid: boolean;
  driver_id: string;
  driver_name: string;
  operation: ReferenceOperation;
  limits: { max_reference_images: number; max_reference_videos: number; max_total_references: number };
  counts: { image_references: number; video_references: number; total_references: number; first_frames: number; last_frames: number };
  errors: string[];
  warnings: string[];
}

export interface ReferencePackage {
  project_id: string;
  shot_id: string;
  revision: number;
  entries: ReferencePackageEntry[];
  updated_at: string | null;
  resolved: { image_paths: string[]; first_frame_path: string | null; last_frame_path: string | null; motion_paths: string[] };
  validation: ReferencePackageValidation | null;
}

export type ContinuityCheckKind = "image" | "video";
export type ContinuityCheckMode = "t2v" | "i2v" | "r2v" | "ia2v";

export interface ContinuityCheckItemRequest {
  shot_id: string;
  model_id: string;
  prompt: string;
  prompt_confirmed: boolean;
  width?: number;
  height?: number;
  duration_seconds?: number;
  resolution?: "native" | "fast";
  loras?: { name: string; strength: number }[];
  reference_image_paths?: string[];
  mode?: ContinuityCheckMode;
  first_frame_path?: string;
  last_frame_path?: string;
  reference_video_path?: string;
  reference_audio_path?: string;
}

export interface ContinuityIssue {
  code: string;
  severity: "error" | "warning";
  message: string;
  shot_id: string;
  shot_name: string;
  scene_id: string | null;
  scene_name: string | null;
  field?: string;
  asset_id?: string;
  path?: string;
}

export interface ContinuityCheckResult {
  shot_id: string;
  shot_name: string;
  scene_id: string | null;
  scene_name: string | null;
  valid: boolean;
  issues: ContinuityIssue[];
}

export interface ContinuityCheckResponse {
  project_id: string;
  kind: ContinuityCheckKind;
  valid: boolean;
  checked_count: number;
  summary: { errors: number; warnings: number };
  results: ContinuityCheckResult[];
  issues: ContinuityIssue[];
}

export type ShotContinuityCategory = "characters" | "wardrobe" | "location" | "lighting" | "gaze" | "motion" | "framing";

export interface ShotContinuityIssue {
  code: string;
  severity: "error" | "warning";
  category: ShotContinuityCategory;
  message: string;
  suggestions: string[];
  fields: string[];
  previous_shot_id: string;
  current_shot_id: string;
  previous_shot_name: string;
  current_shot_name: string;
}

export interface ShotContinuityEndpoint {
  shot_id: string;
  shot_name: string;
  scene_id: string | null;
  scene_name: string | null;
  sequence_order: number;
}

export interface ShotContinuityPair {
  previous: ShotContinuityEndpoint;
  current: ShotContinuityEndpoint;
  same_scene: boolean;
  valid: boolean;
  review_required: boolean;
  boundary_note?: string;
  comparison?: Record<string, any>;
  issues: ShotContinuityIssue[];
}

export interface ShotContinuityResponse {
  project_id: string;
  checked_count: number;
  pair_count: number;
  valid: boolean;
  review_required: boolean;
  summary: { errors: number; warnings: number; pairs_with_issues: number };
  pairs: ShotContinuityPair[];
  issues: ShotContinuityIssue[];
}

export type StoryboardLayoutSize = 9 | 25;

export interface StoryboardCell {
  slot_id: string;
  shot_id: string | null;
}

export interface StoryboardBoard {
  project_id: string;
  layout_size: StoryboardLayoutSize;
  revision: number;
  cells: StoryboardCell[];
  updated_at: string;
  can_undo: boolean;
}

export type ShotGroupSource = "shots" | "storyboard" | "images";

export interface ShotGroupItem {
  id: string;
  shot_id: string | null;
  image_path: string | null;
  name: string;
  scene_id: string | null;
  source_slot_id: string | null;
}

export interface ShotGroupSubmission {
  id: string;
  queue_batch_id: string;
  shot_ids: string[];
  item_ids: string[];
  model_id: string;
  duration_seconds: number;
  resolution: "native" | "fast";
  created_at: string;
}

export interface ShotGroup {
  id: string;
  project_id: string;
  name: string;
  source: ShotGroupSource;
  source_layout_size: StoryboardLayoutSize | null;
  items: ShotGroupItem[];
  submissions: ShotGroupSubmission[];
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface ShotGroupBatchVideoResponse {
  group: ShotGroup;
  queue: Record<string, unknown>;
  submission_id: string;
}

export interface ProjectResponse {
  id: string;
  name: string;
  description: string;
  created_at: string;
  asset_count: number;
  shot_count: number;
}

export interface ShotAssetRef {
  asset_id: string;
  asset_type: string;
  asset_name: string;
  image_path: string | null;
  primary_image_pin?: Pick<PrimaryImageVersion, "version" | "image_url"> | null;
  retention?: string;
}

export interface SceneAssetRef {
  asset_id: string;
  asset_type: string;
  asset_name: string;
  image_path: string | null;
  retention?: string;
}

export interface SceneScriptBreakdownShot {
  scene_index: number;
  shot_type: string;
  name: string;
  description: string;
  action: string;
  action_lines?: string[];
  dialogue: string;
  dialogue_blocks?: { character: string; parenthetical: string | null; text: string }[];
  transition: string | null;
  visual_direction?: string;
  camera_movement?: { preset: string; intensity: number } | null;
  duration_seconds?: number | null;
  character_asset_ids?: string[];
  prop_asset_ids?: string[];
  imported_source?: {
    action?: string;
    action_lines?: string[];
    dialogue?: string;
    dialogue_blocks?: { character: string; parenthetical: string | null; text: string }[];
    transition?: string | null;
    description?: string;
  };
}

export interface SceneResponse {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  screenplay_location?: string | null;
  sequence_order: number;
  time_of_day: string;
  mood: string;
  lighting: string;
  defaults: any;
  reference_assets: SceneAssetRef[];
  establishing_frame_path: string | null;
  shot_ids: string[];
  // Parsed screenplay breakdown (populated by screenplay import; consumed by
  // generateSceneShots). Absent on scenes not created from a screenplay.
  script_breakdown?: SceneScriptBreakdownShot[];
  created_at: string;
  updated_at: string;
}

export interface CanvasPosition {
  x: number;
  y: number;
}

export interface CanvasNote {
  id: string;
  text: string;
}

export interface CanvasManualEdge {
  id: string;
  source: string;
  target: string;
}

export interface CanvasViewport {
  x: number;
  y: number;
  zoom: number;
}

export interface CanvasGroup {
  id: string;
  title: string;
  node_ids: string[];
  collapsed: boolean;
}

export type ProductionPortType =
  | "text" | "screenplay" | "asset" | "image"
  | "video" | "audio" | "shot_plan" | "parameters";
export type ProductionNodeKind =
  | "text" | "screenplay" | "asset" | "image"
  | "video" | "audio" | "timeline" | "export";
export type ProductionRunStatus =
  | "queued" | "running" | "paused" | "succeeded" | "failed" | "cancelled" | "skipped";

export interface ProductionPort {
  id: string;
  name: string;
  type: ProductionPortType;
  required: boolean;
  multiple: boolean;
}

export interface ProductionNode {
  id: string;
  kind: ProductionNodeKind;
  title: string;
  config: Record<string, unknown>;
  inputs: ProductionPort[];
  outputs: ProductionPort[];
}

export interface ProductionConnection {
  id: string;
  source_node_id: string;
  source_port_id: string;
  target_node_id: string;
  target_port_id: string;
}

export interface ProductionRun {
  id: string;
  node_id: string;
  status: ProductionRunStatus;
  input_snapshot: Record<string, unknown>;
  input_references: string[];
  output_references: string[];
  error: string | null;
  created_at: string;
  updated_at: string;
  attempt: number;
  progress: number;
  duration_ms: number | null;
}

export interface ProductionMediaReference {
  id: string;
  kind: "asset" | "shot" | "image" | "video" | "audio" | "take" | "timeline_clip" | "node_output";
  source_id: string;
  version_id: string | null;
  url: string | null;
  snapshot: Record<string, unknown>;
  created_at: string;
}

export interface ProductionGraph {
  schema_version: number;
  nodes: ProductionNode[];
  connections: ProductionConnection[];
  runs: ProductionRun[];
  media_references: ProductionMediaReference[];
}

export interface ProjectCanvasState {
  graph: ProductionGraph;
  positions: Record<string, CanvasPosition>;
  notes: CanvasNote[];
  edges: CanvasManualEdge[];
  groups: CanvasGroup[];
  viewport: CanvasViewport;
}

// =============================================================================
// API Functions
// =============================================================================

// Drivers
export async function getDrivers(): Promise<DriversList> {
  const resp = await fetch(`${API_BASE}/generate/drivers`);
  return resp.json();
}

export async function getModelCatalog(query: ModelCatalogQuery = {}): Promise<ModelCatalogResponse> {
  const params = new URLSearchParams();
  const queryMap: Record<string, string | number | boolean | undefined> = {
    modality: query.modality,
    min_reference_images: query.minReferenceImages,
    min_reference_videos: query.minReferenceVideos,
    min_reference_audio: query.minReferenceAudio,
    min_width: query.minWidth,
    min_height: query.minHeight,
    min_duration_seconds: query.minDurationSeconds,
    requires_audio_input: query.requiresAudioInput,
    requires_loras: query.requiresLoras,
  };
  Object.entries(queryMap).forEach(([key, value]) => {
    if (value !== undefined) params.set(key, String(value));
  });
  const suffix = params.toString() ? `?${params.toString()}` : "";
  const resp = await fetch(`${API_BASE}/model-catalog${suffix}`, { cache: "no-store" });
  if (!resp.ok) throw new Error(`Could not load model catalog (HTTP ${resp.status})`);
  return resp.json();
}

export async function getResourceEstimate(request: ResourceEstimateRequest): Promise<ResourceEstimate> {
  const resp = await fetch(`${API_BASE}/model-catalog/estimate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
    cache: "no-store",
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : `Could not estimate resources (HTTP ${resp.status})`);
  }
  return resp.json();
}

export interface LoRAInfo {
  name: string;
}

export async function fetchLoras(): Promise<{ loras: LoRAInfo[]; comfy_url: string }> {
  const resp = await fetch(`${API_BASE}/generate/loras`);
  return resp.json();
}

export async function uploadLora(file: File, overwrite = false): Promise<{ name: string; size_bytes: number; path: string; overwritten?: boolean }> {
  const formData = new FormData();
  formData.append("file", file);
  const resp = await fetch(`${API_BASE}/generate/loras/upload?overwrite=${overwrite}`, {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Upload failed" }));
    throw new Error(err.detail || "Failed to upload LoRA");
  }
  return resp.json();
}

// Models (checkpoints)
export interface ModelInfo {
  name: string;
}

export async function fetchModels(): Promise<{ models: ModelInfo[]; comfy_url: string }> {
  const resp = await fetch(`${API_BASE}/generate/models`);
  return resp.json();
}

export async function uploadModel(file: File, overwrite = false): Promise<{ name: string; size_bytes: number; path: string; overwritten?: boolean }> {
  const formData = new FormData();
  formData.append("file", file);
  const resp = await fetch(`${API_BASE}/generate/models/upload?overwrite=${overwrite}`, {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Upload failed" }));
    throw new Error(err.detail || "Failed to upload model");
  }
  return resp.json();
}

// Settings / API Keys
export interface ApiKeyInfo {
  label: string;
  description: string;
  url: string;
  is_set: boolean;
  masked_value: string;
}

export async function getApiKeys(): Promise<Record<string, ApiKeyInfo>> {
  const resp = await fetch(`${API_BASE}/settings/api-keys`);
  return resp.json();
}

export async function saveApiKey(keyName: string, value: string): Promise<{ status: string }> {
  const resp = await fetch(`${API_BASE}/settings/api-keys`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key_name: keyName, value }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Save failed" }));
    throw new Error(err.detail || "Failed to save API key");
  }
  return resp.json();
}

export async function deleteApiKey(keyName: string): Promise<{ status: string }> {
  const resp = await fetch(`${API_BASE}/settings/api-keys/${keyName}`, {
    method: "DELETE",
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Delete failed" }));
    throw new Error(err.detail || "Failed to delete API key");
  }
  return resp.json();
}

// ComfyUI Server Config
export interface ComfyConfig {
  url: string;
  auth_token_configured: boolean;
  auth_token_masked?: string;
  is_remote: boolean;
  models_dir: string;
  loras_dir: string;
  checkpoints_dir: string;
  extra_model_dirs: string[];
  models_dir_auto_detected?: boolean;
}

export async function getComfyConfig(): Promise<ComfyConfig> {
  const resp = await fetch(`${API_BASE}/settings/comfy-config`);
  return resp.json();
}

export interface DriverConfigStatus {
  driver_id: string;
  display_name: string;
  kind: "comfyui" | "cloud" | "workflow" | "service";
  category: string;
  status: string;
  endpoint?: string | null;
  credential_ref?: string | null;
  credential_configured: boolean;
  credential_masked?: string | null;
  model_ids: string[];
  detail: string;
}

export interface DriverConfigResponse {
  version: number;
  generated_at: string;
  drivers: DriverConfigStatus[];
}

export async function getDriverConfig(): Promise<DriverConfigResponse> {
  const resp = await fetch(`${API_BASE}/driver-config`, { cache: "no-store" });
  if (!resp.ok) throw new Error(`Could not load driver config (HTTP ${resp.status})`);
  return resp.json();
}

export async function saveComfyConfig(url: string, authToken: string, isRemote: boolean, modelsDir: string, lorasDir: string = "", checkpointsDir: string = "", extraModelDirs: string[] = []): Promise<{ status: string }> {
  const resp = await fetch(`${API_BASE}/settings/comfy-config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url, auth_token: authToken, is_remote: isRemote, models_dir: modelsDir, loras_dir: lorasDir, checkpoints_dir: checkpointsDir, extra_model_dirs: extraModelDirs }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Save failed" }));
    throw new Error(err.detail || "Failed to save ComfyUI config");
  }
  return resp.json();
}

// Custom Workflows
export interface CustomWorkflow {
  driver_id: string;
  display_name: string;
  category: string;
  supported_features: string[];
  workflow_file: string;
  supports_loras: boolean;
}

export async function listWorkflows(): Promise<{ workflows: CustomWorkflow[] }> {
  const resp = await fetch(`${API_BASE}/settings/workflows`);
  return resp.json();
}

export async function registerWorkflow(
  driverId: string,
  displayName: string,
  category: string,
  workflowJson: Record<string, any>,
  supportedFeatures?: string[],
): Promise<{ status: string; driver_id: string }> {
  const resp = await fetch(`${API_BASE}/settings/workflows`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      driver_id: driverId,
      display_name: displayName,
      category,
      workflow_json: workflowJson,
      supported_features: supportedFeatures || ["text_to_image"],
    }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Registration failed" }));
    throw new Error(err.detail || "Failed to register workflow");
  }
  return resp.json();
}

export async function deleteWorkflow(driverId: string): Promise<{ status: string }> {
  const resp = await fetch(`${API_BASE}/settings/workflows/${driverId}`, {
    method: "DELETE",
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Delete failed" }));
    throw new Error(err.detail || "Failed to delete workflow");
  }
  return resp.json();
}

// Workflow Model Analysis
export interface WorkflowModelRef {
  node_type: string;
  field: string;
  filename: string;
  subdirectory: string;
  label: string;
}

export async function analyzeWorkflow(
  workflowJson: Record<string, any>,
): Promise<{ models: WorkflowModelRef[] }> {
  const resp = await fetch(`${API_BASE}/settings/workflows/analyze`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workflow_json: workflowJson }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Analysis failed" }));
    throw new Error(err.detail || "Failed to analyze workflow");
  }
  return resp.json();
}

export interface ModelCheckResult {
  filename: string;
  subdirectory: string;
  found: boolean;
}

export async function checkWorkflowModels(
  models: WorkflowModelRef[],
): Promise<{ results: ModelCheckResult[] }> {
  const resp = await fetch(`${API_BASE}/settings/workflows/check-models`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ models }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Check failed" }));
    throw new Error(err.detail || "Failed to check models");
  }
  return resp.json();
}

// Versioned workflow/template repository
export type WorkflowTemplateKind = "workflow" | "prompt" | "node_config" | "generator_group";

export interface WorkflowTemplateValidation {
  status: "valid" | "incomplete" | "invalid" | "unchecked";
  complete: boolean;
  errors: string[];
  warnings: string[];
  resource_inventory: { checked: boolean; source: string; error?: string | null };
  node_types: string[];
  model_references: WorkflowModelRef[];
  variables: string[];
  missing_nodes: string[];
  missing_models: WorkflowModelRef[];
  missing_generators: string[];
}

export interface WorkflowTemplateBinding {
  project_id: string;
  alias: string;
  bound_at: string;
  updated_at?: string;
}

export interface WorkflowTemplateSummary {
  id: string;
  name: string;
  kind: WorkflowTemplateKind;
  description: string;
  current_version: number;
  version_count: number;
  project_bindings: WorkflowTemplateBinding[];
  validation: WorkflowTemplateValidation;
  created_at: string;
  updated_at: string;
}

export interface WorkflowTemplateVersion {
  version: number;
  created_at: string;
  payload: unknown;
  validation: WorkflowTemplateValidation;
  source: string;
}

export interface WorkflowTemplate extends WorkflowTemplateSummary {
  schema_version: number;
  metadata: Record<string, unknown>;
  versions: WorkflowTemplateVersion[];
}

export interface WorkflowTemplateImportResult {
  created: boolean;
  template: WorkflowTemplate;
  summary: WorkflowTemplateSummary;
  validation: WorkflowTemplateValidation;
}

export interface WorkflowTemplateExport {
  format: "ai-movie-studio-template";
  schema_version: number;
  exported_at: string;
  template: {
    id: string;
    name: string;
    kind: WorkflowTemplateKind;
    description: string;
    metadata: Record<string, unknown>;
    version: number;
    payload: unknown;
    validation: WorkflowTemplateValidation;
  };
}

export interface WorkflowTemplateInventory {
  available_nodes: string[];
  available_models: Record<string, string[]>;
}

export async function listWorkflowTemplates(
  projectId?: string,
  kind?: WorkflowTemplateKind,
): Promise<{ templates: WorkflowTemplateSummary[] }> {
  const params = new URLSearchParams();
  if (projectId) params.set("project_id", projectId);
  if (kind) params.set("kind", kind);
  const query = params.toString();
  const resp = await fetch(`${API_BASE}/settings/templates${query ? `?${query}` : ""}`, { cache: "no-store" });
  if (!resp.ok) throw new Error(`Could not load workflow templates (HTTP ${resp.status})`);
  return resp.json();
}

export async function importWorkflowTemplate(request: {
  name: string;
  kind: WorkflowTemplateKind;
  description?: string;
  payload: unknown;
  template_id?: string;
  project_id?: string;
  metadata?: Record<string, unknown>;
}): Promise<WorkflowTemplateImportResult> {
  const resp = await fetch(`${API_BASE}/settings/templates/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Import failed" }));
    const detail = typeof err.detail === "string" ? err.detail : err.detail?.message || "Failed to import workflow template";
    throw new Error(detail);
  }
  return resp.json();
}

export async function validateWorkflowTemplate(
  kind: WorkflowTemplateKind,
  payload: unknown,
): Promise<WorkflowTemplateValidation> {
  const resp = await fetch(`${API_BASE}/settings/templates/validate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind, payload }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Validation failed" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to validate workflow template");
  }
  return resp.json();
}

export async function exportWorkflowTemplate(templateId: string): Promise<WorkflowTemplateExport> {
  const resp = await fetch(`${API_BASE}/settings/templates/${encodeURIComponent(templateId)}/export`);
  if (!resp.ok) throw new Error(`Could not export workflow template (HTTP ${resp.status})`);
  return resp.json();
}

export interface WorkflowSharePackage {
  format: "ai-movie-studio-workflow-share";
  schema_version: number;
  exported_at?: string;
  compatibility: {
    app_version?: string;
    min_app_version?: string;
    template_schema_version: number;
  };
  privacy: {
    media_included: false;
    credentials_redacted: true;
    paths_redacted: true;
  };
  template: {
    id?: string;
    name: string;
    kind: WorkflowTemplateKind;
    description?: string;
    version?: number;
    metadata?: Record<string, unknown>;
    payload: unknown;
  };
  dependencies: {
    node_types: string[];
    models: WorkflowModelRef[];
    generators: string[];
    media_files: string[];
    media_included: false;
  };
  redaction?: { paths: number; embedded_blobs: number };
  package_hash?: string;
}

export interface WorkflowSharePreview {
  status: "ready" | "incomplete" | "invalid";
  compatible: boolean;
  importable: boolean;
  errors: string[];
  warnings: string[];
  template: WorkflowSharePackage["template"];
  dependencies: WorkflowSharePackage["dependencies"];
  validation: WorkflowTemplateValidation;
  privacy: WorkflowSharePackage["privacy"];
  compatibility: WorkflowSharePackage["compatibility"];
  redaction: { paths: number; embedded_blobs: number };
  payload_bytes: number;
  package_hash: string;
}

export async function exportWorkflowSharePackage(templateId: string): Promise<WorkflowSharePackage> {
  const resp = await fetch(`${API_BASE}/settings/templates/${encodeURIComponent(templateId)}/share`);
  if (!resp.ok) throw new Error(`Could not export workflow share package (HTTP ${resp.status})`);
  return resp.json();
}

export async function previewWorkflowSharePackage(
  packageData: WorkflowSharePackage,
  inventory?: WorkflowTemplateInventory,
): Promise<WorkflowSharePreview> {
  const resp = await fetch(`${API_BASE}/settings/templates/share/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ package: packageData, ...(inventory ? { inventory } : {}) }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Share preview failed" }));
    throw new Error(typeof err.detail === "string" ? err.detail : err.detail?.message || "Failed to preview workflow share package");
  }
  return resp.json();
}

export async function importWorkflowSharePackage(
  packageData: WorkflowSharePackage,
  options: { name?: string; template_id?: string; project_id?: string } = {},
): Promise<WorkflowTemplateImportResult & { share_preview: WorkflowSharePreview }> {
  const resp = await fetch(`${API_BASE}/settings/templates/share/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ package: packageData, ...options }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Share import failed" }));
    throw new Error(typeof err.detail === "string" ? err.detail : err.detail?.message || "Failed to import workflow share package");
  }
  return resp.json();
}

export async function createWorkflowTemplateVersion(templateId: string, payload: unknown): Promise<{ template: WorkflowTemplate; version: number; validation: WorkflowTemplateValidation }> {
  const resp = await fetch(`${API_BASE}/settings/templates/${encodeURIComponent(templateId)}/versions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ payload }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Version creation failed" }));
    throw new Error(typeof err.detail === "string" ? err.detail : err.detail?.message || "Failed to create template version");
  }
  return resp.json();
}

export async function bindWorkflowTemplate(templateId: string, projectId: string, alias = ""): Promise<{ template: WorkflowTemplate; binding: WorkflowTemplateBinding }> {
  const resp = await fetch(`${API_BASE}/settings/templates/${encodeURIComponent(templateId)}/bindings`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_id: projectId, alias }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Binding failed" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to bind workflow template");
  }
  return resp.json();
}

export async function unbindWorkflowTemplate(templateId: string, projectId: string): Promise<{ template: WorkflowTemplate; project_id: string }> {
  const resp = await fetch(`${API_BASE}/settings/templates/${encodeURIComponent(templateId)}/bindings/${encodeURIComponent(projectId)}`, { method: "DELETE" });
  if (!resp.ok) throw new Error(`Could not remove template binding (HTTP ${resp.status})`);
  return resp.json();
}

export async function deleteWorkflowTemplate(templateId: string): Promise<{ status: string; template_id: string }> {
  const resp = await fetch(`${API_BASE}/settings/templates/${encodeURIComponent(templateId)}`, { method: "DELETE" });
  if (!resp.ok) throw new Error(`Could not delete workflow template (HTTP ${resp.status})`);
  return resp.json();
}

export async function uploadModelToSubdir(
  subdirectory: string,
  file: File,
): Promise<{ name: string; size_bytes: number; path: string; subdirectory: string }> {
  const formData = new FormData();
  formData.append("file", file);
  const resp = await fetch(
    `${API_BASE}/generate/models/upload-to?subdirectory=${encodeURIComponent(subdirectory)}`,
    { method: "POST", body: formData },
  );
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Upload failed" }));
    throw new Error(err.detail || "Failed to upload model");
  }
  return resp.json();
}

// Assets
export async function fetchAssets(projectId: string, type?: string): Promise<AssetResponse[]> {
  const url = type
    ? `${API_BASE}/assets/${projectId}?asset_type=${type}`
    : `${API_BASE}/assets/${projectId}`;
  const resp = await fetch(url);
  return resp.json();
}

export async function fetchWorldCards(projectId: string, kind?: WorldCardKind): Promise<WorldCardsResponse> {
  const query = kind ? `?kind=${encodeURIComponent(kind)}` : "";
  const resp = await fetch(`${API_BASE}/world-cards/${encodeURIComponent(projectId)}${query}`, { cache: "no-store" });
  if (!resp.ok) throw new Error(`Failed to load world cards (HTTP ${resp.status})`);
  return resp.json();
}

export async function createWorldCard(projectId: string, request: WorldCardWriteRequest): Promise<WorldCard> {
  const resp = await fetch(`${API_BASE}/world-cards/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...request, project_id: projectId }),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({ detail: "Failed to create world card" }));
    throw new Error(typeof error.detail === "string" ? error.detail : "Failed to create world card");
  }
  return resp.json();
}

export async function updateWorldCard(projectId: string, cardId: string, request: WorldCardWriteRequest): Promise<WorldCard> {
  const resp = await fetch(`${API_BASE}/world-cards/${encodeURIComponent(projectId)}/${encodeURIComponent(cardId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({ detail: "Failed to update world card" }));
    throw new Error(typeof error.detail === "string" ? error.detail : "Failed to update world card");
  }
  return resp.json();
}

export async function fetchWorldCardHistory(projectId: string, cardId: string): Promise<WorldCardHistory> {
  const resp = await fetch(`${API_BASE}/world-cards/${encodeURIComponent(projectId)}/${encodeURIComponent(cardId)}/history`, { cache: "no-store" });
  if (!resp.ok) throw new Error(`Failed to load world card history (HTTP ${resp.status})`);
  return resp.json();
}

export async function fetchDesignSheets(projectId: string, assetId: string): Promise<DesignSheetsResponse> {
  const resp = await fetch(`${API_BASE}/design-sheets/${encodeURIComponent(projectId)}/${encodeURIComponent(assetId)}`, { cache: "no-store" });
  if (!resp.ok) throw new Error(`Failed to load design sheets (HTTP ${resp.status})`);
  return resp.json();
}

export async function createDesignSheet(
  projectId: string,
  request: { asset_id: string; purpose: DesignSheetPurpose; path: string; source?: Record<string, any>; status?: DesignSheetStatus; notes?: string },
): Promise<DesignSheetRecord> {
  const resp = await fetch(`${API_BASE}/design-sheets/${encodeURIComponent(projectId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({ detail: "Failed to record design sheet" }));
    throw new Error(typeof error.detail === "string" ? error.detail : "Failed to record design sheet");
  }
  return resp.json();
}

export async function updateDesignSheet(
  projectId: string,
  assetId: string,
  sheetId: string,
  request: { expected_revision?: number; purpose?: DesignSheetPurpose; status?: DesignSheetStatus; notes?: string; source?: Record<string, any> },
): Promise<DesignSheetRecord> {
  const resp = await fetch(`${API_BASE}/design-sheets/${encodeURIComponent(projectId)}/${encodeURIComponent(assetId)}/${encodeURIComponent(sheetId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({ detail: "Failed to update design sheet" }));
    throw new Error(typeof error.detail === "string" ? error.detail : "Failed to update design sheet");
  }
  return resp.json();
}

export async function createAsset(projectId: string, type: string, name: string, description?: string): Promise<AssetResponse> {
  const resp = await fetch(`${API_BASE}/assets/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_id: projectId, type, name, description }),
  });
  return resp.json();
}

export async function deleteAsset(projectId: string, assetId: string): Promise<void> {
  const resp = await fetch(`${API_BASE}/assets/${projectId}/${assetId}`, { method: "DELETE" });
  if (!resp.ok) throw new Error(`Failed to delete asset: ${resp.statusText}`);
}

export async function updateAsset(projectId: string, assetId: string, updates: Record<string, any>): Promise<AssetResponse> {
  const resp = await fetch(`${API_BASE}/assets/${projectId}/${assetId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(updates),
  });
  return resp.json();
}

export async function saveGeneratedToAsset(
  projectId: string,
  imageUrl: string,
  name: string,
  assetType: string = "character",
  prompt?: string,
  description?: string,
  assetId?: string,
): Promise<AssetResponse> {
  const resp = await fetch(`${API_BASE}/assets/save-generated`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: projectId,
      image_url: imageUrl,
      name,
      asset_type: assetType,
      prompt,
      description,
      asset_id: assetId,
    }),
  });
  return resp.json();
}

async function postPrimaryImageVersion(
  projectId: string, assetId: string, action: string, body?: FormData,
): Promise<AssetResponse> {
  const prefix = `${API_BASE}/assets/${encodeURIComponent(projectId)}/${encodeURIComponent(assetId)}/primary-image/versions`;
  const response = await fetch(prefix + action, { method: "POST", body });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(typeof payload.detail === "string" ? payload.detail : `Could not update primary image (HTTP ${response.status})`);
  }
  return response.json();
}

export function uploadPrimaryImageVersion(projectId: string, assetId: string, file: File): Promise<AssetResponse> {
  const form = new FormData();
  form.append("file", file);
  return postPrimaryImageVersion(projectId, assetId, "", form);
}

export function activatePrimaryImageVersion(projectId: string, assetId: string, version: number): Promise<AssetResponse> {
  return postPrimaryImageVersion(projectId, assetId, `/${version}/activate`);
}

export async function fetchAssetUsage(projectId: string, assetId: string, signal?: AbortSignal): Promise<AssetUsage> {
  const url = `${API_BASE}/assets/${encodeURIComponent(projectId)}/${encodeURIComponent(assetId)}/usage`;
  const response = await fetch(url, { signal, cache: "no-store" });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(typeof payload.detail === "string" ? payload.detail : `Could not load asset usage (HTTP ${response.status})`);
  }
  return response.json();
}

export async function uploadAsset(projectId: string, name: string, type: string, file: File, description?: string): Promise<AssetResponse> {
  const formData = new FormData();
  formData.append("project_id", projectId);
  formData.append("name", name);
  formData.append("asset_type", type);
  formData.append("description", description || "");
  formData.append("file", file);
  const resp = await fetch(`${API_BASE}/assets/upload`, {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => null);
    throw new Error(error?.detail || `Failed to upload asset: ${resp.statusText}`);
  }
  return resp.json();
}

// Image Generation
export async function generateImage(
  prompt: string,
  modelId: string,
  negativePrompt?: string,
  width?: number,
  height?: number,
  seed?: number,
  referenceImagePaths?: string[],
  extraParams?: Record<string, any>,
): Promise<GenerationResponse> {
  const params = new URLSearchParams({ prompt, model_id: modelId });
  if (negativePrompt) params.set("negative_prompt", negativePrompt);
  if (width) params.set("width", String(width));
  if (height) params.set("height", String(height));
  if (seed !== undefined) params.set("seed", String(seed));
  if (referenceImagePaths?.length) {
    params.set("reference_image_paths", referenceImagePaths.join(","));
  }
  if (extraParams && Object.keys(extraParams).length > 0) {
    params.set("extra_params", JSON.stringify(extraParams));
  }
  const resp = await fetch(`${API_BASE}/generate/image?${params}`, { method: "POST" });
  return resp.json();
}

export async function checkGenerationStatus(jobId: string, modelId: string): Promise<GenerationResponse> {
  const resp = await fetch(`${API_BASE}/generate/status/${jobId}?model_id=${modelId}`);
  return resp.json();
}

export async function generateAssetSheet(
  projectId: string,
  assetId: string,
  prompt?: string,
  seed?: number,
  modelId?: string,
): Promise<GenerationResponse> {
  const resp = await fetch(`${API_BASE}/generate/asset-sheet`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: projectId,
      asset_id: assetId,
      prompt: prompt || null,
      seed: seed || null,
      model_id: modelId || null,
    }),
  });
  return resp.json();
}

export async function generateTurnaroundSheet(
  projectId: string,
  assetId: string,
  characterDescription?: string,
  prompt?: string,
  seed?: number,
): Promise<GenerationResponse> {
  const resp = await fetch(`${API_BASE}/generate/turnaround-sheet`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: projectId,
      asset_id: assetId,
      character_description: characterDescription || null,
      prompt: prompt || null,
      seed: seed || null,
    }),
  });
  return resp.json();
}

export async function analyzeCharacter(
  projectId: string,
  assetId: string,
): Promise<GenerationResponse> {
  const resp = await fetch(`${API_BASE}/generate/analyze-character`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: projectId,
      asset_id: assetId,
    }),
  });
  return resp.json();
}

export async function checkAnalysisStatus(jobId: string): Promise<GenerationResponse> {
  const resp = await fetch(`${API_BASE}/generate/analyze-status/${jobId}`);
  return resp.json();
}

// Shots
export type Shot = ShotResponse;

export async function listShots(projectId: string, sceneId?: string): Promise<ShotResponse[]> {
  return fetchShots(projectId, sceneId);
}

export async function fetchShots(projectId: string, sceneId?: string): Promise<ShotResponse[]> {
  const url = sceneId
    ? `${API_BASE}/shots/${projectId}?scene_id=${sceneId}`
    : `${API_BASE}/shots/${projectId}`;
  const resp = await fetch(url);
  return resp.json();
}

export async function fetchShotRows(projectId: string): Promise<ShotRowsResponse> {
  const resp = await fetch(`${API_BASE}/shot-rows/${encodeURIComponent(projectId)}`, { cache: "no-store" });
  if (!resp.ok) throw new Error(`Failed to load shot rows (HTTP ${resp.status})`);
  return resp.json();
}

export async function bulkUpdateShotRows(
  projectId: string,
  request: {
    shot_ids: string[];
    shot_type?: string;
    duration_seconds?: number;
    prompt?: string;
    color?: ShotRowColor;
    review_status?: ShotReviewStatus;
  },
): Promise<ShotRowsResponse> {
  const resp = await fetch(`${API_BASE}/shot-rows/${encodeURIComponent(projectId)}/bulk`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to update shot rows" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to update shot rows");
  }
  return resp.json();
}

export async function fetchReferencePackage(projectId: string, shotId: string): Promise<ReferencePackage> {
  const resp = await fetch(`${API_BASE}/reference-packages/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}`, { cache: "no-store" });
  if (!resp.ok) throw new Error(`Failed to load reference package (HTTP ${resp.status})`);
  return resp.json();
}

export async function saveReferencePackage(
  projectId: string,
  shotId: string,
  entries: ReferencePackageEntry[],
  expectedRevision: number,
): Promise<ReferencePackage> {
  const resp = await fetch(`${API_BASE}/reference-packages/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ entries, expected_revision: expectedRevision }),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({ detail: "Failed to save reference package" }));
    throw new Error(typeof error.detail === "string" ? error.detail : "Reference package changed in another session");
  }
  return resp.json();
}

export async function validateReferencePackage(
  projectId: string,
  shotId: string,
  driverId: string,
  operation: ReferenceOperation,
): Promise<ReferencePackage> {
  const resp = await fetch(`${API_BASE}/reference-packages/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/validate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ driver_id: driverId, operation }),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({ detail: "Reference package validation failed" }));
    throw new Error(typeof error.detail === "string" ? error.detail : "Reference package validation failed");
  }
  return resp.json();
}

export async function checkContinuity(
  projectId: string,
  kind: ContinuityCheckKind,
  items: ContinuityCheckItemRequest[],
): Promise<ContinuityCheckResponse> {
  const resp = await fetch(`${API_BASE}/continuity-checks/${encodeURIComponent(projectId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind, items }),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({ detail: "Continuity check failed" }));
    throw new Error(typeof error.detail === "string" ? error.detail : "Continuity check failed");
  }
  return resp.json();
}

export async function analyzeShotContinuity(
  projectId: string,
  shotIds?: string[],
  includeHidden = false,
): Promise<ShotContinuityResponse> {
  const resp = await fetch(`${API_BASE}/shot-continuity/${encodeURIComponent(projectId)}/analyze`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...(shotIds && shotIds.length > 0 ? { shot_ids: shotIds } : {}),
      include_hidden: includeHidden,
    }),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({ detail: "Shot continuity analysis failed" }));
    const detail = typeof error.detail === "string" ? error.detail : "Shot continuity analysis failed";
    throw new Error(detail);
  }
  return resp.json();
}

export async function fetchStoryboard(projectId: string, layoutSize: StoryboardLayoutSize = 9): Promise<StoryboardBoard> {
  const resp = await fetch(`${API_BASE}/storyboards/${encodeURIComponent(projectId)}?layout_size=${layoutSize}`);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to load storyboard" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to load storyboard");
  }
  return resp.json();
}

export async function saveStoryboard(
  projectId: string,
  layoutSize: StoryboardLayoutSize,
  cells: StoryboardCell[],
  expectedRevision: number,
): Promise<StoryboardBoard> {
  const resp = await fetch(`${API_BASE}/storyboards/${encodeURIComponent(projectId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ layout_size: layoutSize, cells, expected_revision: expectedRevision }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to save storyboard" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to save storyboard");
  }
  return resp.json();
}

export async function undoStoryboard(
  projectId: string,
  layoutSize: StoryboardLayoutSize,
  expectedRevision: number,
): Promise<StoryboardBoard> {
  const resp = await fetch(`${API_BASE}/storyboards/${encodeURIComponent(projectId)}/undo`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ layout_size: layoutSize, expected_revision: expectedRevision }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to undo storyboard" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to undo storyboard");
  }
  return resp.json();
}

export async function fetchShotGroups(projectId: string): Promise<ShotGroup[]> {
  const resp = await fetch(`${API_BASE}/shot-groups/${encodeURIComponent(projectId)}`);
  if (!resp.ok) throw new Error(`Failed to load shot groups (HTTP ${resp.status})`);
  return resp.json();
}

export async function createShotGroup(
  projectId: string,
  request: { name: string; items: Array<{ shot_id?: string; image_path?: string; name?: string }> },
): Promise<ShotGroup> {
  const resp = await fetch(`${API_BASE}/shot-groups/${encodeURIComponent(projectId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to create shot group" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to create shot group");
  }
  return resp.json();
}

export async function createShotGroupFromStoryboard(
  projectId: string,
  request: { name: string; layout_size: StoryboardLayoutSize },
): Promise<ShotGroup> {
  const resp = await fetch(`${API_BASE}/shot-groups/${encodeURIComponent(projectId)}/from-storyboard`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to split storyboard into a group" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to split storyboard into a group");
  }
  return resp.json();
}

export async function updateShotGroup(
  projectId: string,
  groupId: string,
  request: { name?: string; ordered_item_ids?: string[]; item_names?: Record<string, string> },
): Promise<ShotGroup> {
  const resp = await fetch(`${API_BASE}/shot-groups/${encodeURIComponent(projectId)}/${encodeURIComponent(groupId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to update shot group" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to update shot group");
  }
  return resp.json();
}

export async function sortShotGroup(projectId: string, groupId: string, mode: "scene" | "name"): Promise<ShotGroup> {
  const resp = await fetch(`${API_BASE}/shot-groups/${encodeURIComponent(projectId)}/${encodeURIComponent(groupId)}/sort`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode }),
  });
  if (!resp.ok) throw new Error(`Failed to sort shot group (HTTP ${resp.status})`);
  return resp.json();
}

export async function startShotGroupVideo(
  projectId: string,
  groupId: string,
  request: { model_id: string; duration_seconds: number; resolution: "native" | "fast" },
): Promise<ShotGroupBatchVideoResponse> {
  const resp = await fetch(`${API_BASE}/shot-groups/${encodeURIComponent(projectId)}/${encodeURIComponent(groupId)}/batch-video`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to start group video queue" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Failed to start group video queue");
  }
  return resp.json();
}

export async function createShot(projectId: string, name: string, description: string, sceneId?: string, shotType?: string, hidden?: boolean, assets?: ShotAssetRef[], scriptBreakdownIndex?: number, cameraMovement?: { preset: string; intensity?: number } | null, plannedVideoDurationSeconds?: number | null): Promise<ShotResponse> {
  const resp = await fetch(`${API_BASE}/shots/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: projectId,
      name,
      description,
      scene_id: sceneId,
      shot_type: shotType || "medium",
      hidden: hidden || false,
      assets: assets ?? [],
      ...(scriptBreakdownIndex !== undefined ? { script_breakdown_index: scriptBreakdownIndex } : {}),
      ...(cameraMovement !== undefined ? { camera_movement: cameraMovement } : {}),
      ...(plannedVideoDurationSeconds !== undefined ? { planned_video_duration_seconds: plannedVideoDurationSeconds } : {}),
    }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to create shot" }));
    throw new Error(err.detail || "Failed to create shot");
  }
  return resp.json();
}

export async function deleteShot(projectId: string, shotId: string): Promise<void> {
  await fetch(`${API_BASE}/shots/${projectId}/${shotId}`, { method: "DELETE" });
}

export async function reorderShots(projectId: string, shotIds: string[]): Promise<void> {
  await fetch(`${API_BASE}/shots/${projectId}/reorder`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(shotIds),
  });
}

export async function updateShot(projectId: string, shotId: string, updates: any): Promise<ShotResponse> {
  const resp = await fetch(API_BASE + "/shots/" + projectId + "/" + shotId, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(updates),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to update shot" }));
    throw new Error(err.detail || "Failed to update shot");
  }
  return resp.json();
}

export async function setShotAssetPrimaryVersion(
  projectId: string, shotId: string, assetId: string, version: number | null,
): Promise<ShotResponse> {
  const base = `${API_BASE}/shots/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}`;
  const response = await fetch(`${base}/assets/${encodeURIComponent(assetId)}/primary-version`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ version }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(typeof payload.detail === "string" ? payload.detail : `Could not set reference version (HTTP ${response.status})`);
  }
  return response.json();
}

export function getShotLinkedReferencePaths(
  recipe?: { params?: { linked_reference_paths?: string[] | null }; reference_paths?: string[] } | null,
): string[] {
  const params = recipe?.params;
  if (params && "linked_reference_paths" in params) return params.linked_reference_paths ?? [];
  return recipe?.reference_paths ?? [];
}

export async function syncShotScreenplayAssets(
  projectId: string, shotId: string, sceneId: string, index: number,
): Promise<{ linked: number; removed: number }> {
  const query = new URLSearchParams({ scene_id: sceneId, index: String(index) });
  const url = `${API_BASE}/shots/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/sync-screenplay-assets?${query}`;
  const resp = await fetch(url, { method: "POST" });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Could not sync screenplay references" }));
    throw new Error(err.detail || "Could not sync screenplay references");
  }
  return resp.json();
}

export async function generateShotFrame(
  shotId: string,
  prompt: string,
  modelId: string,
  negativePrompt?: string,
  width?: number,
  height?: number,
  seed?: number,
  referenceImagePaths?: string[],
  denoise?: number,
  cfg?: number,
  steps?: number,
  horizontalAngle?: number,
  verticalAngle?: number,
  zoom?: number,
  compositionPreset?: string,
  extraParams?: Record<string, any>,
  promptOverride?: string,
): Promise<GenerationResponse> {
  const resp = await fetch(`${API_BASE}/shots/frame`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      shot_id: shotId,
      prompt,
      model_id: modelId,
      negative_prompt: negativePrompt,
      width: width || 1024,
      height: height || 1024,
      seed,
      denoise,
      cfg,
      steps,
      reference_image_paths: referenceImagePaths || [],
      horizontal_angle: horizontalAngle,
      vertical_angle: verticalAngle,
      zoom,
      composition_preset: compositionPreset,
      extra_params: extraParams || {},
      prompt_override: promptOverride,
    }),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : `Shot frame generation failed (HTTP ${resp.status})`);
  }
  return resp.json();
}

export type TargetedEditScope = "full_frame" | "character" | "expression" | "wardrobe" | "region";

export interface TargetedEditRequest {
  project_id: string;
  shot_id: string;
  prompt: string;
  model_id?: string;
  negative_prompt?: string;
  edit_scope: TargetedEditScope;
  target_asset_id?: string;
  target_asset_name?: string;
  edit_region?: { x: number; y: number; width: number; height: number };
  source_frame_path?: string;
  source_frame_version?: number;
  width?: number;
  height?: number;
  seed?: number;
  denoise?: number;
  cfg?: number;
  steps?: number;
  reference_image_paths?: string[];
  extra_params?: Record<string, any>;
}

export async function generateTargetedShotEdit(req: TargetedEditRequest): Promise<GenerationResponse> {
  const resp = await fetch(`${API_BASE}/shots/targeted-edit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...req, model_id: req.model_id || "qwen_image_edit" }),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : `Targeted edit failed (HTTP ${resp.status})`);
  }
  return resp.json();
}

export type FrameCleanupKind = "subtitle" | "watermark" | "object" | "blemish" | "custom";

export interface FrameCleanupRegion {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface FrameCleanupRequestInput {
  kind: FrameCleanupKind;
  instruction?: string;
  auto_detect: boolean;
  region?: FrameCleanupRegion;
  model_id: string;
  source_frame_path?: string;
  source_frame_version?: number;
  negative_prompt?: string;
  width?: number;
  height?: number;
  seed?: number;
  denoise?: number;
  extra_params?: Record<string, any>;
}

export interface FrameCleanupRecord {
  id: string;
  project_id: string;
  shot_id: string;
  kind: FrameCleanupKind;
  instruction: string;
  auto_detect: boolean;
  region?: FrameCleanupRegion | null;
  model_id: string;
  source_frame_path: string;
  source_frame_version: number;
  negative_prompt?: string | null;
  width: number;
  height: number;
  seed?: number | null;
  denoise?: number | null;
  extra_params?: Record<string, any>;
  compiled_prompt: string;
  status: string;
  created_at: string;
  updated_at: string;
  job_id?: string | null;
  output_paths?: string[];
  preview_path?: string | null;
  error?: string | null;
  completed_at?: string | null;
  accepted_at?: string | null;
  accepted_frame_version?: number | null;
  previous_frame_path?: string | null;
  previous_frame_version?: number | null;
  rejected_at?: string | null;
  rolled_back_at?: string | null;
  replace_timeline?: boolean;
  timeline_clip_ids?: string[];
  rollback_timeline_clip_ids?: string[];
}

export interface FrameCleanupListResponse {
  project_id: string;
  shot_id: string;
  requests: FrameCleanupRecord[];
}

export interface FrameCleanupResponse {
  request: FrameCleanupRecord;
  generation?: GenerationResponse | null;
  timeline?: { updated_clip_ids: string[]; changes?: Record<string, any> };
}

export async function createFrameCleanupRequest(
  projectId: string,
  shotId: string,
  request: FrameCleanupRequestInput,
): Promise<FrameCleanupResponse> {
  const resp = await fetch(`${API_BASE}/frame-cleanup/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/cleanup-requests`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to submit frame cleanup");
  }
  return resp.json();
}

export async function listFrameCleanupRequests(projectId: string, shotId: string): Promise<FrameCleanupListResponse> {
  const resp = await fetch(`${API_BASE}/frame-cleanup/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/cleanup-requests`);
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to load frame cleanup requests");
  }
  return resp.json();
}

export async function pollFrameCleanupRequest(projectId: string, shotId: string, requestId: string): Promise<FrameCleanupResponse> {
  const resp = await fetch(`${API_BASE}/frame-cleanup/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/cleanup-requests/${encodeURIComponent(requestId)}`);
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to poll frame cleanup");
  }
  return resp.json();
}

export async function registerFrameCleanupPreview(projectId: string, shotId: string, requestId: string, previewPath: string): Promise<FrameCleanupRecord> {
  const resp = await fetch(`${API_BASE}/frame-cleanup/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/cleanup-requests/${encodeURIComponent(requestId)}/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ preview_path: previewPath }),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to register cleanup preview");
  }
  return resp.json();
}

export async function acceptFrameCleanupRequest(projectId: string, shotId: string, requestId: string, replaceTimeline = true): Promise<FrameCleanupResponse> {
  const resp = await fetch(`${API_BASE}/frame-cleanup/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/cleanup-requests/${encodeURIComponent(requestId)}/accept`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ replace_timeline: replaceTimeline }),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to accept frame cleanup");
  }
  return resp.json();
}

export async function rejectFrameCleanupRequest(projectId: string, shotId: string, requestId: string): Promise<FrameCleanupRecord> {
  const resp = await fetch(`${API_BASE}/frame-cleanup/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/cleanup-requests/${encodeURIComponent(requestId)}/reject`, { method: "POST" });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to reject frame cleanup");
  }
  return resp.json();
}

export async function rollbackFrameCleanupRequest(projectId: string, shotId: string, requestId: string): Promise<FrameCleanupResponse> {
  const resp = await fetch(`${API_BASE}/frame-cleanup/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/cleanup-requests/${encodeURIComponent(requestId)}/rollback`, { method: "POST" });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to roll back frame cleanup");
  }
  return resp.json();
}

export async function checkShotFrameStatus(jobId: string, modelId: string): Promise<GenerationResponse> {
  const resp = await fetch(`${API_BASE}/shots/status/${jobId}?model_id=${modelId}`);
  if (!resp.ok) throw new Error(`Shot frame status check failed (HTTP ${resp.status})`);
  return resp.json();
}

// Camera Angles
export const CAMERA_ANGLE_PRESETS = [
  { value: "front", label: "Front", icon: "👤" },
  { value: "three_quarter_left", label: "3/4 Left", icon: "↖️" },
  { value: "three_quarter_right", label: "3/4 Right", icon: "↗️" },
  { value: "side_left", label: "Side Left", icon: "⬅️" },
  { value: "side_right", label: "Side Right", icon: "➡️" },
  { value: "back", label: "Back", icon: "↩️" },
  { value: "back_left", label: "Back Left", icon: "↙️" },
  { value: "back_right", label: "Back Right", icon: "↘️" },
  { value: "overhead", label: "Overhead", icon: "⬇️" },
  { value: "low_angle", label: "Low Angle", icon: "⬆️" },
  { value: "high_angle", label: "High Angle", icon: "🔽" },
  { value: "close_up", label: "Close Up", icon: "🔍" },
  { value: "wide_shot", label: "Wide Shot", icon: "📐" },
  { value: "medium_shot", label: "Medium", icon: "📏" },
] as const;

export async function fetchViewVariants(projectId: string, shotId: string): Promise<{ project_id: string; shot_id: string; variants: ViewVariant[] }> {
  const resp = await fetch(`${API_BASE}/view-variants/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}`, { cache: "no-store" });
  if (!resp.ok) throw new Error(`Failed to load view variants (HTTP ${resp.status})`);
  return resp.json();
}

export async function registerViewVariants(
  projectId: string,
  shotId: string,
  variants: Array<Omit<ViewVariant, "id" | "registered_at"> & { id?: string }>,
): Promise<{ project_id: string; shot_id: string; variants: ViewVariant[] }> {
  const resp = await fetch(`${API_BASE}/view-variants/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ variants }),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : `Failed to register view variants (HTTP ${resp.status})`);
  }
  return resp.json();
}

export async function generateCameraAngles(
  sourceImagePath: string,
  angles?: string[],
  width?: number,
  height?: number,
  seed?: number,
  method?: string,
  basePrompt?: string,
  referenceImagePaths?: string[],
): Promise<GenerationResponse> {
  const resp = await fetch(`${API_BASE}/shots/angles`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source_image_path: sourceImagePath,
      angles: angles || ["three_quarter_left", "three_quarter_right", "side_left", "overhead"],
      width: width || 1024,
      height: height || 1024,
      seed,
      method: method || "qwen_multiangle",
      base_prompt: basePrompt,
      reference_image_paths: referenceImagePaths || [],
    }),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : `Camera-angle generation failed (HTTP ${resp.status})`);
  }
  return resp.json();
}

export async function checkAnglesStatus(jobId: string, modelId?: string): Promise<GenerationResponse> {
  const url = modelId
    ? `${API_BASE}/shots/angles/status/${jobId}?model_id=${modelId}`
    : `${API_BASE}/shots/angles/status/${jobId}`;
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`Camera-angle status check failed (HTTP ${resp.status})`);
  return resp.json();
}

// =============================================================================
// Shot Video Generation (multi-take, model-aware references)
// =============================================================================

export interface ShotVideoRequest {
  project_id?: string;
  shot_id: string;
  prompt: string;
  negative_prompt?: string;
  model_id: string;
  mode: "t2v" | "i2v" | "r2v" | "ia2v";
  duration_seconds?: number;
  resolution?: "native" | "fast";
  seed?: number;
  first_frame_path?: string;
  last_frame_path?: string;
  reference_image_paths?: string[];
  reference_video_path?: string;
  reference_audio_path?: string;
  camera_movement?: { preset: string; intensity: number; amplitude?: string; speed?: string };
  aspect_ratio?: string;
  soundscape?: string;
  music?: string;
  prompt_override?: string;
  skip_continuity?: boolean;
  extra_params?: Record<string, any>;
}

export interface ShotVideoResponse extends GenerationResponse {
  take_id?: string;
  shot_id?: string;
  continuity_warning?: string | null;
}

export async function generateShotVideo(req: ShotVideoRequest): Promise<ShotVideoResponse> {
  const resp = await fetch(`${API_BASE}/shots/video`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: req.project_id || "default",
      shot_id: req.shot_id,
      prompt: req.prompt,
      negative_prompt: req.negative_prompt,
      model_id: req.model_id,
      mode: req.mode,
      duration_seconds: req.duration_seconds ?? 5.0,
      resolution: req.resolution ?? "native",
      seed: req.seed,
      first_frame_path: req.first_frame_path,
      last_frame_path: req.last_frame_path,
      reference_image_paths: req.reference_image_paths || [],
      reference_video_path: req.reference_video_path,
      reference_audio_path: req.reference_audio_path,
      camera_movement: req.camera_movement,
      aspect_ratio: req.aspect_ratio || "16:9",
      soundscape: req.soundscape,
      music: req.music,
      prompt_override: req.prompt_override,
      skip_continuity: req.skip_continuity ?? false,
      extra_params: req.extra_params || {},
    }),
  });
  if (!resp.ok) {
    const text = await resp.text().catch(() => "Unknown error");
    let detail = text;
    try {
      const body = JSON.parse(text);
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // Keep the response body as the most useful available error detail.
    }
    throw new Error(detail || `Video generation failed (HTTP ${resp.status})`);
  }
  return resp.json();
}

export async function checkShotVideoStatus(jobId: string, modelId: string): Promise<ShotVideoResponse> {
  const resp = await fetch(`${API_BASE}/shots/video/status/${jobId}?model_id=${modelId}`);
  if (!resp.ok) {
    const text = await resp.text().catch(() => "Unknown error");
    throw new Error(`Status ${resp.status}: ${text}`);
  }
  return resp.json();
}

export async function selectVideoTake(projectId: string, shotId: string, takeId: string): Promise<{ status: string; take_id: string; video_clip_path: string }> {
  const params = new URLSearchParams({ project_id: projectId, shot_id: shotId, take_id: takeId });
  const resp = await fetch(`${API_BASE}/shots/video/take/select?${params}`, { method: "POST" });
  return resp.json();
}

export async function setVideoTakeApproval(projectId: string, shotId: string, takeId: string, approvedForFinal: boolean): Promise<{ status: string; take_id: string; approved_for_final: boolean }> {
  const params = new URLSearchParams({ project_id: projectId, shot_id: shotId, take_id: takeId, approved_for_final: String(approvedForFinal) });
  const resp = await fetch(`${API_BASE}/shots/video/take/approval?${params}`, { method: "POST" });
  if (!resp.ok) {
    const text = await resp.text().catch(() => "Unknown error");
    throw new Error(`Status ${resp.status}: ${text}`);
  }
  return resp.json();
}

export async function deleteVideoTake(projectId: string, shotId: string, takeId: string): Promise<{ status: string; take_id: string; remaining_takes: number }> {
  const params = new URLSearchParams({ project_id: projectId, shot_id: shotId, take_id: takeId });
  const resp = await fetch(`${API_BASE}/shots/video/take?${params}`, { method: "DELETE" });
  if (!resp.ok) {
    const text = await resp.text().catch(() => "Unknown error");
    throw new Error(`Status ${resp.status}: ${text}`);
  }
  return resp.json();
}

export async function cleanupStaleVideoRefs(projectId: string): Promise<{ status: string; cleaned: number }> {
  const params = new URLSearchParams({ project_id: projectId });
  const resp = await fetch(`${API_BASE}/shots/video/cleanup?${params}`, { method: "POST" });
  if (!resp.ok) {
    const text = await resp.text().catch(() => "Unknown error");
    throw new Error(`Status ${resp.status}: ${text}`);
  }
  return resp.json();
}

// =============================================================================
// Long Take — Keyframe interpolation for continuous shots >15s
// =============================================================================

export interface LongTakeRequest {
  project_id?: string;
  shot_id: string;
  prompt: string;
  negative_prompt?: string;
  model_id: string;
  keyframe_paths: string[];
  keyframe_prompts?: string[];
  segment_duration?: number;
  seed?: number;
  aspect_ratio?: string;
  camera_movement?: { preset: string; intensity: number };
  extra_params?: Record<string, any>;
  skip_continuity?: boolean;
  reference_image_paths?: string[];
}

export interface LongTakeResponse {
  job_id: string;
  take_id: string;
  shot_id: string;
  total_segments: number;
  total_duration: number;
  status: string;
}

export interface LongTakeStatusResponse {
  status: string;
  progress: { current: number; total: number };
  error?: string | null;
  video_url?: string;
  take_id?: string;
  shot_id?: string;
  t2i_progress?: { current: number; total: number };
}

export async function generateLongTake(req: LongTakeRequest): Promise<LongTakeResponse> {
  const resp = await fetch(`${API_BASE}/shots/long-take`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: req.project_id || "default",
      shot_id: req.shot_id,
      prompt: req.prompt,
      negative_prompt: req.negative_prompt,
      model_id: req.model_id,
      keyframe_paths: req.keyframe_paths,
      keyframe_prompts: req.keyframe_prompts || [],
      segment_duration: req.segment_duration ?? 5.0,
      seed: req.seed,
      aspect_ratio: req.aspect_ratio || "16:9",
      camera_movement: req.camera_movement,
      extra_params: req.extra_params || {},
      skip_continuity: req.skip_continuity ?? false,
      reference_image_paths: req.reference_image_paths || [],
    }),
  });
  if (!resp.ok) {
    const text = await resp.text().catch(() => "Unknown error");
    throw new Error(`Status ${resp.status}: ${text}`);
  }
  return resp.json();
}

export async function checkLongTakeStatus(jobId: string): Promise<LongTakeStatusResponse> {
  const resp = await fetch(`${API_BASE}/shots/long-take/status/${jobId}`);
  if (!resp.ok) {
    const text = await resp.text().catch(() => "Unknown error");
    throw new Error(`Status ${resp.status}: ${text}`);
  }
  return resp.json();
}

// Retake Mode
export async function retakeVideo(
  projectId: string,
  shotId: string,
  startSeconds: number,
  endSeconds: number,
  prompt: string,
  modelId: string,
  seed?: number,
  extraParams?: Record<string, any>,
): Promise<ShotVideoResponse> {
  const params = new URLSearchParams({
    project_id: projectId,
    shot_id: shotId,
    start_seconds: String(startSeconds),
    end_seconds: String(endSeconds),
    prompt,
    model_id: modelId,
  });
  if (seed !== undefined) params.set("seed", String(seed));
  if (extraParams && Object.keys(extraParams).length > 0) {
    params.set("extra_params", JSON.stringify(extraParams));
  }
  const resp = await fetch(`${API_BASE}/shots/retake?${params}`, { method: "POST" });
  return resp.json();
}

export async function fetchVideoReview(projectId: string, shotId: string): Promise<VideoReviewResponse> {
  const resp = await fetch(`${API_BASE}/video-reviews/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}`);
  if (!resp.ok) throw new Error(`Failed to load video review (HTTP ${resp.status})`);
  return resp.json();
}

export async function attachVideoReviewSource(
  projectId: string,
  shotId: string,
  sourcePath: string,
  name?: string,
): Promise<{ status: string; take_id: string; path: string }> {
  const resp = await fetch(`${API_BASE}/video-reviews/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/source`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_path: sourcePath, name }),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to attach video source");
  }
  return resp.json();
}

export async function saveVideoReview(
  projectId: string,
  shotId: string,
  request: {
    review_id?: string;
    take_id: string;
    source_path: string;
    markers: VideoReviewMarker[];
    notes?: string;
    expected_revision?: number;
  },
): Promise<VideoReviewRecord> {
  const resp = await fetch(`${API_BASE}/video-reviews/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/reviews`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to save video review");
  }
  return resp.json();
}

export async function buildVideoRetakePrompt(
  projectId: string,
  shotId: string,
  reviewId: string,
  instruction = "",
): Promise<{ review_id: string; revision: number; prompt: string }> {
  const resp = await fetch(`${API_BASE}/video-reviews/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/prompt`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ review_id: reviewId, instruction }),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to build retake prompt");
  }
  return resp.json();
}

export async function commitVideoReviewRetake(
  projectId: string,
  shotId: string,
  reviewId: string,
  takeId: string,
  replaceTimeline = true,
): Promise<VideoReviewCommitResponse> {
  const resp = await fetch(`${API_BASE}/video-reviews/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/commit-retake`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ review_id: reviewId, take_id: takeId, replace_timeline: replaceTimeline }),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to commit retake");
  }
  return resp.json();
}

export async function createVideoEditRequest(
  projectId: string,
  shotId: string,
  request: VideoEditRequestInput,
): Promise<VideoEditDecisionResponse> {
  const resp = await fetch(`${API_BASE}/video-edits/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/edit-requests`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to submit video edit");
  }
  return resp.json();
}

export async function listVideoEditRequests(projectId: string, shotId: string): Promise<VideoEditListResponse> {
  const resp = await fetch(`${API_BASE}/video-edits/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/edit-requests`);
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to load video edits");
  }
  return resp.json();
}

export async function acceptVideoEditRequest(
  projectId: string,
  shotId: string,
  requestId: string,
  replaceTimeline = true,
): Promise<VideoEditDecisionResponse> {
  const resp = await fetch(`${API_BASE}/video-edits/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/edit-requests/${encodeURIComponent(requestId)}/accept`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ replace_timeline: replaceTimeline }),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to accept video edit");
  }
  return resp.json();
}

export async function rejectVideoEditRequest(projectId: string, shotId: string, requestId: string): Promise<VideoEditRequestRecord> {
  const resp = await fetch(`${API_BASE}/video-edits/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/edit-requests/${encodeURIComponent(requestId)}/reject`, {
    method: "POST",
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to reject video edit");
  }
  return resp.json();
}

export async function rollbackVideoEditRequest(projectId: string, shotId: string, requestId: string): Promise<VideoEditDecisionResponse> {
  const resp = await fetch(`${API_BASE}/video-edits/${encodeURIComponent(projectId)}/${encodeURIComponent(shotId)}/edit-requests/${encodeURIComponent(requestId)}/rollback`, {
    method: "POST",
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to roll back video edit");
  }
  return resp.json();
}

// Video Render
export async function renderVideo(
  prompt: string,
  modelId: string,
  firstFramePath?: string,
  lastFramePath?: string,
  durationSeconds?: number,
  seed?: number,
): Promise<GenerationResponse> {
  const params = new URLSearchParams({ prompt, model_id: modelId });
  if (firstFramePath) params.set("first_frame_path", firstFramePath);
  if (lastFramePath) params.set("last_frame_path", lastFramePath);
  if (durationSeconds) params.set("duration_seconds", String(durationSeconds));
  if (seed !== undefined) params.set("seed", String(seed));
  const resp = await fetch(`${API_BASE}/render/video?${params}`, { method: "POST" });
  return resp.json();
}

export async function checkRenderStatus(jobId: string, modelId: string): Promise<GenerationResponse> {
  const resp = await fetch(`${API_BASE}/render/status/${jobId}?model_id=${modelId}`);
  return resp.json();
}

// Scenes
export async function fetchScenes(projectId: string): Promise<SceneResponse[]> {
  const resp = await fetch(`${API_BASE}/scenes/${projectId}`);
  return resp.json();
}

export async function createScene(projectId: string, name: string, description?: string): Promise<SceneResponse> {
  const resp = await fetch(`${API_BASE}/scenes/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_id: projectId, name, description }),
  });
  return resp.json();
}

export async function updateScene(projectId: string, sceneId: string, updates: any): Promise<SceneResponse> {
  const resp = await fetch(`${API_BASE}/scenes/${projectId}/${sceneId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(updates),
  });
  return resp.json();
}

export interface SceneBreakdownUpdateResponse {
  status: string;
  scene: SceneResponse;
  shots_synced: number;
  shot_overrides_preserved: number;
}

export async function updateSceneScriptBreakdown(
  projectId: string,
  sceneId: string,
  scriptBreakdown: SceneScriptBreakdownShot[],
): Promise<SceneBreakdownUpdateResponse> {
  const resp = await fetch(`${API_BASE}/scenes/${projectId}/${sceneId}/script-breakdown`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ script_breakdown: scriptBreakdown }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to update screenplay breakdown" }));
    throw new Error(err.detail || "Failed to update screenplay breakdown");
  }
  return resp.json();
}

export async function deleteScene(projectId: string, sceneId: string): Promise<void> {
  await fetch(`${API_BASE}/scenes/${projectId}/${sceneId}`, { method: "DELETE" });
}

export interface DeleteAllScenesResult {
  status: string;
  project_id: string;
  scenes_deleted: number;
  shots_deleted: number;
}

export async function deleteAllScenes(projectId: string): Promise<DeleteAllScenesResult> {
  const resp = await fetch(`${API_BASE}/scenes/${projectId}/all`, { method: "DELETE" });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Delete failed" }));
    throw new Error(err.detail || "Failed to delete all scenes");
  }
  return resp.json();
}

export async function addSceneReferenceAsset(projectId: string, sceneId: string, asset: SceneAssetRef): Promise<SceneResponse> {
  const resp = await fetch(`${API_BASE}/scenes/${projectId}/${sceneId}/reference-assets`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(asset),
  });
  return resp.json();
}

export async function removeSceneReferenceAsset(projectId: string, sceneId: string, assetId: string): Promise<SceneResponse> {
  const resp = await fetch(`${API_BASE}/scenes/${projectId}/${sceneId}/reference-assets/${assetId}`, {
    method: "DELETE",
  });
  return resp.json();
}

export async function updateSceneReferenceRetention(
  projectId: string, sceneId: string, assetId: string, retention: string,
): Promise<SceneResponse> {
  const resp = await fetch(`${API_BASE}/scenes/${projectId}/${sceneId}/reference-assets/${assetId}/retention`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ retention }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Unknown error" }));
    throw new Error(err.detail || "Failed to update retention");
  }
  return resp.json();
}

export interface SyncRecipeResult {
  status: string;
  scene_id: string;
  shots_synced: number;
  recipe_asset_count: number;
}

export async function syncSceneRecipeToShots(projectId: string, sceneId: string): Promise<SyncRecipeResult> {
  const resp = await fetch(`${API_BASE}/scenes/${projectId}/${sceneId}/sync-recipe`, {
    method: "POST",
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Unknown error" }));
    throw new Error(err.detail || "Failed to sync recipe to shots");
  }
  return resp.json();
}

export async function generateShotVariation(
  projectId: string,
  sourceShotId: string,
  name: string,
  prompt: string,
  shotType?: string,
  modelId?: string,
  negativePrompt?: string,
  seed?: number,
): Promise<{ shot: ShotResponse; generation: GenerationResponse }> {
  const resp = await fetch(`${API_BASE}/shots/variation`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: projectId,
      source_shot_id: sourceShotId,
      name,
      prompt,
      shot_type: shotType || "medium",
      model_id: modelId || "qwen_image_edit",
      negative_prompt: negativePrompt,
      seed,
    }),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : `Shot variation failed (HTTP ${resp.status})`);
  }
  return resp.json();
}

// =============================================================================
// Timeline Types & API
// =============================================================================

export type TimelineTrackType = "video" | "audio";
export type TransitionType = "fade_black" | "fade_white" | "dissolve" | "wipe_left" | "wipe_right";

export interface ClipTransition {
  type: TransitionType;
  durationSeconds: number;
}

export interface TimelineClip {
  id: string;
  sourceType: string;
  sourceId: string;
  name: string;
  sourceUrl: string;
  followShotTake?: boolean;
  trimInSeconds: number;
  trimOutSeconds: number | null;
  startTime: number;
  mediaDurationSeconds?: number | null;
  groupId?: string | null;
  transitionIn?: ClipTransition | null;
  transitionOut?: ClipTransition | null;
  speed?: number; // playback rate: 1 = normal, 0.5 = half speed, 2 = double speed
  volume?: number; // per-clip volume: 0-1
  fadeInSeconds?: number; // audio fade-in duration
  fadeOutSeconds?: number; // audio fade-out duration
}

export interface TimelineTrack {
  id: string;
  name: string;
  type: TimelineTrackType;
  clips: TimelineClip[];
  volume?: number;
  muted?: boolean;
}

export interface TimelineFormat {
  aspectRatio: string;
  width: number;
  height: number;
}

export interface SubtitleCue {
  id: string;
  startTime: number;
  endTime: number;
  text: string;
  speaker?: string | null;
  words?: Array<Record<string, unknown>>;
  order?: number;
}

export interface SubtitleTrack {
  id: string;
  name: string;
  language: string;
  source: string;
  enabled: boolean;
  cues: SubtitleCue[];
  createdAt?: string;
  updatedAt?: string;
}

export type SubtitleStyleTemplate = "classic" | "minimal" | "boxed" | "cinematic";
export type SubtitleStylePosition = "top" | "center" | "bottom";

export interface SubtitleStyle {
  template: SubtitleStyleTemplate;
  fontFamily: string;
  fontFile: string;
  fontSize: number;
  color: string;
  backgroundColor: string;
  backgroundOpacity: number;
  outlineColor: string;
  outlineWidth: number;
  shadowColor: string;
  shadowOpacity: number;
  shadowX: number;
  shadowY: number;
  position: SubtitleStylePosition;
  marginPercent: number;
  safeAreaPreview: boolean;
  offsetSeconds: number;
}

export const DEFAULT_SUBTITLE_STYLE: SubtitleStyle = {
  template: "classic",
  fontFamily: "DejaVu Sans",
  fontFile: "",
  fontSize: 48,
  color: "#FFFFFF",
  backgroundColor: "#000000",
  backgroundOpacity: 0.55,
  outlineColor: "#000000",
  outlineWidth: 3,
  shadowColor: "#000000",
  shadowOpacity: 0.75,
  shadowX: 1,
  shadowY: 1,
  position: "bottom",
  marginPercent: 5,
  safeAreaPreview: true,
  offsetSeconds: 0,
};

export interface TimelineState {
  projectId: string;
  fps: number;
  format?: TimelineFormat;
  videoTracks: TimelineTrack[];
  audioTracks: TimelineTrack[];
  subtitleTracks?: SubtitleTrack[];
  subtitleStyle?: SubtitleStyle;
}

export async function getTimeline(projectId: string): Promise<TimelineState> {
  const resp = await fetch(`${API_BASE}/timeline/${projectId}`);
  return resp.json();
}

export async function saveTimeline(projectId: string, timeline: TimelineState): Promise<TimelineState> {
  const resp = await fetch(`${API_BASE}/timeline/${projectId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(timeline),
  });
  return resp.json();
}

// =============================================================================
// Subtitle track API
// =============================================================================

export interface SubtitleTrackInput {
  name?: string;
  language?: string;
  source?: string;
  enabled?: boolean;
  cues?: Array<Partial<SubtitleCue> & Pick<SubtitleCue, "startTime" | "endTime" | "text">>;
}

async function subtitleResponse<T>(response: Response, fallback: string): Promise<T> {
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.detail || `${fallback} (HTTP ${response.status})`);
  }
  return response.json();
}

export async function listSubtitleTracks(projectId: string): Promise<{ project_id: string; schema_version: number; tracks: SubtitleTrack[]; style: SubtitleStyle }> {
  const response = await fetch(`${API_BASE}/subtitles/${encodeURIComponent(projectId)}`);
  return subtitleResponse(response, "Failed to load subtitle tracks");
}

export async function getSubtitleStyle(projectId: string): Promise<SubtitleStyle> {
  const response = await fetch(`${API_BASE}/subtitles/${encodeURIComponent(projectId)}/style`);
  return subtitleResponse(response, "Failed to load subtitle style");
}

export async function updateSubtitleStyle(projectId: string, style: Partial<SubtitleStyle>): Promise<SubtitleStyle> {
  const response = await fetch(`${API_BASE}/subtitles/${encodeURIComponent(projectId)}/style`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(style),
  });
  return subtitleResponse(response, "Failed to update subtitle style");
}

export async function createSubtitleTrack(projectId: string, input: SubtitleTrackInput = {}): Promise<SubtitleTrack> {
  const response = await fetch(`${API_BASE}/subtitles/${encodeURIComponent(projectId)}/tracks`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: "字幕", language: "und", source: "manual", enabled: true, cues: [], ...input }),
  });
  return subtitleResponse(response, "Failed to create subtitle track");
}

export async function updateSubtitleTrack(projectId: string, trackId: string, input: SubtitleTrackInput): Promise<SubtitleTrack> {
  const response = await fetch(`${API_BASE}/subtitles/${encodeURIComponent(projectId)}/tracks/${encodeURIComponent(trackId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return subtitleResponse(response, "Failed to update subtitle track");
}

export async function deleteSubtitleTrack(projectId: string, trackId: string): Promise<void> {
  const response = await fetch(`${API_BASE}/subtitles/${encodeURIComponent(projectId)}/tracks/${encodeURIComponent(trackId)}`, { method: "DELETE" });
  await subtitleResponse(response, "Failed to delete subtitle track");
}

export async function importSubtitleTrack(
  projectId: string,
  format: "srt" | "vtt",
  text: string,
  name = "导入字幕",
  language = "und",
  trackId?: string,
): Promise<SubtitleTrack> {
  const response = await fetch(`${API_BASE}/subtitles/${encodeURIComponent(projectId)}/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ format, text, name, language, track_id: trackId }),
  });
  return subtitleResponse(response, "Failed to import subtitles");
}

export function subtitleExportUrl(projectId: string, trackId: string, format: "srt" | "vtt"): string {
  return `${API_BASE}/subtitles/${encodeURIComponent(projectId)}/export?track_id=${encodeURIComponent(trackId)}&format=${format}`;
}

export async function correctSubtitleTiming(
  projectId: string,
  trackId: string,
  offsetSeconds: number,
  scale = 1,
): Promise<SubtitleTrack> {
  const response = await fetch(`${API_BASE}/subtitles/${encodeURIComponent(projectId)}/tracks/${encodeURIComponent(trackId)}/timing`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ offsetSeconds, scale }),
  });
  return subtitleResponse(response, "Failed to correct subtitle timing");
}

export async function transcribeSubtitles(
  projectId: string,
  sourceUrl: string,
  language?: string,
  model = "large-v3",
  name = "转写字幕",
): Promise<{ track: SubtitleTrack; model: string; source_url: string }> {
  const response = await fetch(`${API_BASE}/subtitles/${encodeURIComponent(projectId)}/transcribe`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sourceUrl, language: language || null, model, name }),
  });
  return subtitleResponse(response, "Failed to transcribe subtitles");
}

// =============================================================================
// Timeline suggestion API
// =============================================================================

export interface TimelineBeatMarker {
  time: number;
  strength?: number;
  label?: string | null;
}

export interface TimelineSuggestionOptions {
  maxShotDuration?: number;
  gapThreshold?: number;
  beatToleranceSeconds?: number;
  beatIntervalSeconds?: number | null;
  snapToBeat?: boolean;
  compactGaps?: boolean;
  maxOperations?: number;
}

export interface TimelineSuggestionOperation {
  id: string;
  type: "update_clip";
  trackType: "video";
  trackId: string;
  clipId: string;
  before: Record<string, unknown>;
  after: Record<string, unknown>;
  reason: string;
  category: string;
  confidence: number;
}

export interface TimelineSuggestionInsight {
  id: string;
  kind: string;
  clipId?: string;
  severity: "info" | "low" | "medium" | "high";
  message: string;
}

export interface TimelineSuggestion {
  id: string;
  project_id: string;
  status: "proposed" | "applied" | "rejected";
  created_at: string;
  base_hash: string;
  summary: string;
  metrics: Record<string, number>;
  options: Record<string, unknown>;
  operations: TimelineSuggestionOperation[];
  insights: TimelineSuggestionInsight[];
  applied_at?: string;
  rejected_at?: string;
  applied_operation_ids?: string[];
  result_hash?: string;
}

export async function analyzeTimelineSuggestions(
  projectId: string,
  timeline: TimelineState,
  beatMarkers: TimelineBeatMarker[] = [],
  options: TimelineSuggestionOptions = {},
): Promise<TimelineSuggestion> {
  const response = await fetch(`${API_BASE}/timeline-suggestions/${encodeURIComponent(projectId)}/analyze`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ timeline, beatMarkers, options }),
  });
  return subtitleResponse(response, "Failed to analyze timeline");
}

export async function listTimelineSuggestions(
  projectId: string,
  status?: TimelineSuggestion["status"],
): Promise<{ project_id: string; suggestions: TimelineSuggestion[] }> {
  const query = status ? `?status=${encodeURIComponent(status)}` : "";
  const response = await fetch(`${API_BASE}/timeline-suggestions/${encodeURIComponent(projectId)}${query}`);
  return subtitleResponse(response, "Failed to load timeline suggestions");
}

export async function applyTimelineSuggestion(
  projectId: string,
  suggestionId: string,
  operationIds?: string[],
  expectedBaseHash?: string,
): Promise<{ suggestion: TimelineSuggestion; timeline: TimelineState; applied_operation_ids: string[] }> {
  const response = await fetch(`${API_BASE}/timeline-suggestions/${encodeURIComponent(projectId)}/${encodeURIComponent(suggestionId)}/apply`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operationIds: operationIds ?? null, expectedBaseHash: expectedBaseHash ?? null }),
  });
  return subtitleResponse(response, "Failed to apply timeline suggestion");
}

export async function rejectTimelineSuggestion(projectId: string, suggestionId: string): Promise<TimelineSuggestion> {
  const response = await fetch(`${API_BASE}/timeline-suggestions/${encodeURIComponent(projectId)}/${encodeURIComponent(suggestionId)}/reject`, {
    method: "POST",
  });
  return subtitleResponse(response, "Failed to reject timeline suggestion");
}

// =============================================================================
// Timeline Render API
// =============================================================================

export interface TimelineRenderJob {
  job_id: string;
  project_id: string;
  status: "pending" | "processing" | "completed" | "failed";
  video_url: string | null;
  error_message: string | null;
  file_size?: number;
  created_at: string;
  updated_at: string;
  preset?: string;
  delivery_preset?: DeliveryPreset;
}

export interface DeliveryPreset {
  id: string;
  name: string;
  category: string;
  width: number | null;
  height: number | null;
  aspect_ratio: string;
  fps_mode: "source" | "fixed";
  fps: number;
  video_codec: string;
  video_preset: string;
  crf: number;
  video_bitrate?: string | null;
  audio_codec: string;
  audio_bitrate: string;
  audio_sample_rate: number;
  audio_channels: number;
  pixel_format: string;
  container: "mp4" | "mov" | "webm";
  subtitle_mode: "burn_in" | "none";
  notes?: string;
}

export interface DeliveryPresetInput extends Omit<DeliveryPreset, "id"> {
  preset_id?: string;
}

export interface TimelineRenderItem {
  filename: string;
  video_url: string;
  size_bytes: number;
  modified_at: string;
}

export async function startTimelineRender(
  projectId: string,
  preset: string,
  timeline: TimelineState,
): Promise<TimelineRenderJob> {
  const qs = preset && preset !== "source" ? `?preset=${encodeURIComponent(preset)}` : "";
  const resp = await fetch(`${API_BASE}/timeline/${encodeURIComponent(projectId)}/render${qs}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(timeline),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: resp.statusText }));
    throw new Error(err.detail || "Failed to start render");
  }
  return resp.json();
}

export async function getTimelineRenderStatus(projectId: string, jobId: string): Promise<TimelineRenderJob> {
  const resp = await fetch(`${API_BASE}/timeline/${encodeURIComponent(projectId)}/render/${encodeURIComponent(jobId)}`, {
    cache: "no-store",
  });
  if (!resp.ok) throw new Error("Failed to get render status");
  return resp.json();
}

export async function getLatestTimelineRender(projectId: string): Promise<TimelineRenderJob | null> {
  const resp = await fetch(`${API_BASE}/timeline/${encodeURIComponent(projectId)}/render`, { cache: "no-store" });
  if (!resp.ok) throw new Error("Failed to get render status");
  return resp.json();
}

export async function listTimelineRenders(projectId: string): Promise<{ project_id: string; renders: TimelineRenderItem[] }> {
  const resp = await fetch(`${API_BASE}/timeline/${projectId}/renders`);
  if (!resp.ok) throw new Error("Failed to list renders");
  return resp.json();
}

export async function getDeliveryPresets(projectId: string): Promise<{ project_id: string; presets: DeliveryPreset[] }> {
  const resp = await fetch(`${API_BASE}/delivery-presets/${encodeURIComponent(projectId)}`);
  if (!resp.ok) throw new Error("Failed to load delivery presets");
  return resp.json();
}

export async function createDeliveryPreset(projectId: string, preset: DeliveryPresetInput): Promise<DeliveryPreset> {
  const resp = await fetch(`${API_BASE}/delivery-presets/${encodeURIComponent(projectId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(preset),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to create delivery preset");
  }
  return resp.json();
}

export async function updateDeliveryPreset(projectId: string, presetId: string, preset: DeliveryPresetInput): Promise<DeliveryPreset> {
  const resp = await fetch(`${API_BASE}/delivery-presets/${encodeURIComponent(projectId)}/${encodeURIComponent(presetId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(preset),
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to update delivery preset");
  }
  return resp.json();
}

export async function deleteDeliveryPreset(projectId: string, presetId: string): Promise<{ status: string; preset_id: string }> {
  const resp = await fetch(`${API_BASE}/delivery-presets/${encodeURIComponent(projectId)}/${encodeURIComponent(presetId)}`, { method: "DELETE" });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to delete delivery preset");
  }
  return resp.json();
}

// Export
export function getExportUrl(projectId: string, format: "edl" | "xml"): string {
  return `${API_BASE}/export/${projectId}/${format}`;
}

// =============================================================================
// Audio Types & API
// =============================================================================

export interface AudioRenderRequest {
  project_id?: string;
  clip_name?: string;
  text: string;
  actor_id?: string;
  voice_id?: string;
  language?: string;
  speed?: number;
  generator?: "fish_speech" | "chatterbox_tts" | "stable_audio_music" | "hunyuan_foley" | "comfy_audio" | "minimax_music3" | "fal_music" | "fal_foley" | "replicate_foley" | "fal_elevenlabs" | "fal_chatterbox_hd" | "fal_chatterbox";
  duration_seconds?: number;
  reference_audio_filename?: string;
  input_video_filename?: string;
  input_video_url?: string;
  use_mock?: boolean;
  lyrics?: string;
  seed?: number;
  steps?: number;
  cfg?: number;
  negative_prompt?: string;
}

export interface AudioJobStatus {
  job_id: string;
  status: "pending" | "processing" | "completed" | "failed";
  audio_url?: string;
  video_url?: string;
  duration_seconds?: number;
  error_message?: string;
  created_at: string;
  updated_at: string;
}

export interface AudioFileItem {
  filename: string;
  audio_url: string;
  size_bytes: number;
  modified_at: string;
}

export interface AudioFileListResponse {
  project_id: string;
  files: AudioFileItem[];
}

export interface FoleyVideo {
  filename: string;
  size_bytes: number;
  modified_at: string;
}

export async function startAudioJob(request: AudioRenderRequest): Promise<{ job_id: string; status: string; message: string }> {
  const resp = await fetch(`${API_BASE}/audio/job`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!resp.ok) {
    const error = await resp.json().catch(() => ({ detail: resp.statusText }));
    throw new Error(error.detail || "Failed to start audio generation");
  }
  return resp.json();
}

export async function getAudioJobStatus(jobId: string): Promise<AudioJobStatus> {
  const resp = await fetch(`${API_BASE}/audio/status/${jobId}`);
  if (!resp.ok) throw new Error(`Failed to get audio status: ${resp.statusText}`);
  return resp.json();
}

export async function getAudioStatus(jobId: string): Promise<AudioJobStatus> {
  return getAudioJobStatus(jobId);
}

export function getAudioUrl(audioPath: string): string {
  if (audioPath.startsWith("http")) return audioPath;
  return audioPath;
}

export async function listAudioFiles(projectId: string = "default"): Promise<AudioFileListResponse> {
  const resp = await fetch(`${API_BASE}/audio/files/${projectId}`);
  if (!resp.ok) throw new Error(`Failed to list audio files: ${resp.statusText}`);
  const data = await resp.json();
  if (Array.isArray(data)) {
    return { project_id: projectId, files: data };
  }
  return data;
}

export async function deleteAudioFile(projectId: string, filename: string): Promise<{ deleted: boolean }> {
  const resp = await fetch(`${API_BASE}/audio/file/${projectId}/${encodeURIComponent(filename)}`, {
    method: "DELETE",
  });
  if (!resp.ok) throw new Error(`Failed to delete audio file: ${resp.statusText}`);
  return resp.json();
}

export async function uploadAudioFile(file: File, projectId: string = "default"): Promise<{ filename: string; audio_url: string }> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("project_id", projectId);
  const resp = await fetch(`${API_BASE}/audio/upload/${projectId}`, {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) throw new Error(`Failed to upload audio: ${resp.statusText}`);
  return resp.json();
}

// Audio reference voices (for TTS voice cloning)
export async function listAudioReferences(projectId: string = "default"): Promise<{ project_id: string; files: { filename: string }[] }> {
  const resp = await fetch(`${API_BASE}/audio/references/${projectId}`);
  if (!resp.ok) throw new Error(`Failed to list reference audio: ${resp.statusText}`);
  return resp.json();
}

export async function uploadAudioReference(projectId: string, file: File): Promise<{ filename: string }> {
  const formData = new FormData();
  formData.append("file", file);
  const resp = await fetch(`${API_BASE}/audio/references/${projectId}`, {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) throw new Error(`Failed to upload reference audio: ${resp.statusText}`);
  return resp.json();
}

export async function deleteAudioReference(projectId: string, filename: string): Promise<{ deleted: boolean }> {
  const resp = await fetch(`${API_BASE}/audio/references/${projectId}/${encodeURIComponent(filename)}`, {
    method: "DELETE",
  });
  if (!resp.ok) throw new Error(`Failed to delete reference audio: ${resp.statusText}`);
  return resp.json();
}

// Foley video upload
export async function uploadFoleyVideo(projectId: string, file: File): Promise<{ filename: string; path: string }> {
  const formData = new FormData();
  formData.append("file", file);
  const resp = await fetch(`${API_BASE}/audio/foley/video/${projectId}`, {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) throw new Error(`Failed to upload foley video: ${resp.statusText}`);
  return resp.json();
}

export async function listFoleyVideos(projectId: string = "default"): Promise<{ project_id: string; videos: FoleyVideo[] }> {
  const resp = await fetch(`${API_BASE}/audio/foley/videos/${projectId}`);
  if (!resp.ok) throw new Error(`Failed to list foley videos: ${resp.statusText}`);
  return resp.json();
}

// Legacy TTS (query-param based, kept for backward compat)
export async function generateTTS(text: string, language?: string, modelId?: string): Promise<GenerationResponse> {
  const params = new URLSearchParams({ text, model_id: modelId || "fish_speech" });
  if (language) params.set("language", language);
  const resp = await fetch(`${API_BASE}/audio/tts?${params}`, { method: "POST" });
  return resp.json();
}

export async function fetchAudioFiles(projectId: string): Promise<any[]> {
  const resp = await fetch(`${API_BASE}/audio/files/${projectId}`);
  return resp.json();
}

// =============================================================================
// Video Asset API
// =============================================================================

export interface VideoAsset {
  filename: string;
  video_url: string;
  size_bytes: number;
  modified_at: string;
  duration_seconds?: number | null;
}

export async function uploadVideoAsset(
  file: File,
  projectId: string = "default"
): Promise<{ filename: string; video_url: string; size_bytes: number; duration_seconds?: number | null }> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("project_id", projectId);
  const resp = await fetch(`${API_BASE}/assets/videos/upload`, {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) throw new Error(`Failed to upload video: ${resp.statusText}`);
  return resp.json();
}

export async function listVideoAssets(projectId: string = "default"): Promise<{ project_id: string; videos: VideoAsset[] }> {
  const resp = await fetch(`${API_BASE}/assets/videos/list?project_id=${projectId}`);
  if (!resp.ok) throw new Error(`Failed to list videos: ${resp.statusText}`);
  return resp.json();
}

export async function deleteVideoAsset(projectId: string, filename: string): Promise<{ deleted: boolean }> {
  const resp = await fetch(`${API_BASE}/assets/videos/${projectId}/${encodeURIComponent(filename)}`, {
    method: "DELETE",
  });
  if (!resp.ok) throw new Error(`Failed to delete video: ${resp.statusText}`);
  return resp.json();
}

export function getVideoAssetUrl(videoUrl: string): string {
  if (videoUrl.startsWith("http")) return videoUrl;
  return videoUrl;
}

// =============================================================================
// Image Assets (timeline library — plates, graphics, hold frames)
// =============================================================================

export interface ImageAssetItem {
  filename: string;
  image_url: string;
  size_bytes: number;
  modified_at: string;
}

export async function uploadImageAsset(
  file: File,
  projectId: string = "default"
): Promise<{ filename: string; image_url: string; size_bytes: number }> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("project_id", projectId);
  const resp = await fetch(`${API_BASE}/assets/images/upload`, {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) throw new Error(`Failed to upload image: ${resp.statusText}`);
  return resp.json();
}

export async function listImageAssets(projectId: string = "default"): Promise<{ project_id: string; images: ImageAssetItem[] }> {
  const resp = await fetch(`${API_BASE}/assets/images/list?project_id=${projectId}`);
  if (!resp.ok) throw new Error(`Failed to list images: ${resp.statusText}`);
  return resp.json();
}

export async function saveImageFromUrl(projectId: string, imageUrl: string, filename?: string): Promise<{ filename: string; image_url: string }> {
  const params = new URLSearchParams({ project_id: projectId, image_url: imageUrl });
  if (filename) params.set("filename", filename);
  const resp = await fetch(`${API_BASE}/assets/images/save-from-url?${params}`, { method: "POST" });
  if (!resp.ok) throw new Error(`Failed to save image: ${resp.statusText}`);
  return resp.json();
}

export async function deleteImageAsset(projectId: string, filename: string): Promise<{ deleted: boolean }> {
  const resp = await fetch(`${API_BASE}/assets/images/${projectId}/${encodeURIComponent(filename)}`, {
    method: "DELETE",
  });
  if (!resp.ok) throw new Error(`Failed to delete image: ${resp.statusText}`);
  return resp.json();
}

// Projects
export async function listProjects(): Promise<ProjectResponse[]> {
  const resp = await fetch(`${API_BASE}/projects/`);
  return resp.json();
}

export async function fetchProjects(): Promise<ProjectResponse[]> {
  return listProjects();
}

export async function createProject(name: string, description?: string): Promise<ProjectResponse> {
  const resp = await fetch(`${API_BASE}/projects/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, description }),
  });
  return resp.json();
}

export async function deleteProject(projectId: string): Promise<void> {
  await fetch(`${API_BASE}/projects/${projectId}`, { method: "DELETE" });
}

// Utility
export function getAssetImageUrl(asset: AssetResponse): string {
  return asset.primary_image || "";
}

export function getAssetThumbnailUrl(asset: AssetResponse): string {
  return asset.thumbnail || asset.primary_image || "";
}

// =============================================================================
// Waveform & Thumbnail API
// =============================================================================

export interface WaveformResponse {
  peaks: number[];
  duration_seconds: number;
}

export interface ThumbnailResponse {
  thumbnails: string[];
  duration_seconds: number;
}

export async function getWaveform(projectId: string, filename: string): Promise<WaveformResponse> {
  const resp = await fetch(`${API_BASE}/assets/waveform/${projectId}/${encodeURIComponent(filename)}`);
  if (!resp.ok) throw new Error(`Waveform fetch failed: ${resp.status}`);
  return resp.json();
}

export async function getVideoThumbnails(projectId: string, filename: string, count: number = 6): Promise<ThumbnailResponse> {
  const resp = await fetch(`${API_BASE}/assets/thumbnails/${projectId}/${encodeURIComponent(filename)}?count=${count}`);
  if (!resp.ok) throw new Error(`Thumbnail fetch failed: ${resp.status}`);
  return resp.json();
}

// =============================================================================
// Screenplay Import (Fountain format)
// =============================================================================

export interface ScreenplayPreviewScene {
  name: string;
  description: string;
  time_of_day: string;
  mood: string;
  lighting: string;
  int_ext: string;
  location: string;
}

export interface ScreenplayPreviewShot {
  scene_index: number;
  shot_type: string;
  name: string;
  description: string;
  action: string;
  dialogue: string;
  transition: string | null;
}

export interface ScreenplayPreview {
  title: string;
  author: string;
  characters: string[];
  locations: string[];
  scene_count: number;
  shot_count: number;
  scenes: ScreenplayPreviewScene[];
  shots: ScreenplayPreviewShot[];
  already_imported?: boolean;
  existing_scene_count?: number;
}

export interface ScreenplayImportResult {
  status: string;
  project_id: string;
  scenes_created: number;
  shots_created: number;
  character_assets_created: number;
  location_assets_created: number;
  location_scenes_linked: number;
  location_links_ambiguous: number;
  existing_scene_count?: number;
  scene_ids: string[];
  shot_ids: string[];
  preview: ScreenplayPreview | null;
}

export async function previewScreenplay(projectId: string, text: string): Promise<ScreenplayPreview> {
  const resp = await fetch(`${API_BASE}/screenplay/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_id: projectId, text }),
  });
  if (!resp.ok) {
    const err = await resp.text().catch(() => "Unknown error");
    throw new Error(`Screenplay preview failed: ${err}`);
  }
  return resp.json();
}

export async function importScreenplay(projectId: string, text: string, createCharacterAssets = false, createLocationAssets = false, allowDuplicate = false): Promise<ScreenplayImportResult> {
  const resp = await fetch(`${API_BASE}/screenplay/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_id: projectId, text, dry_run: false, create_character_assets: createCharacterAssets, create_location_assets: createLocationAssets, allow_duplicate: allowDuplicate }),
  });
  if (!resp.ok) {
    const err = await resp.text().catch(() => "Unknown error");
    throw new Error(`Screenplay import failed: ${err}`);
  }
  return resp.json();
}

export async function uploadScreenplay(projectId: string, file: File, allowDuplicate = false): Promise<ScreenplayImportResult> {
  const formData = new FormData();
  formData.append("project_id", projectId);
  formData.append("dry_run", "false");
  formData.append("allow_duplicate", String(allowDuplicate));
  formData.append("file", file);
  const resp = await fetch(`${API_BASE}/screenplay/upload`, {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) {
    const err = await resp.text().catch(() => "Unknown error");
    throw new Error(`Screenplay upload failed: ${err}`);
  }
  return resp.json();
}

// =============================================================================
// Novel / source text library
// =============================================================================

export interface SourceTextChapter {
  chapter_id: string;
  title: string;
  start_char: number;
  end_char: number;
  char_count: number;
}

export interface SourceTextRecord {
  source_id: string;
  title: string;
  filename: string;
  format: "txt" | "md" | "fountain" | "text" | string;
  sha256: string;
  byte_count: number;
  char_count: number;
  chapter_count: number;
  chapters: SourceTextChapter[];
  created_at: string;
  updated_at: string;
  storage_path?: string;
}

export interface SourceTextContentResponse {
  project_id: string;
  source: SourceTextRecord;
  chapter: SourceTextChapter | null;
  text: string;
  char_count: number;
}

const sourceTextUrl = (projectId: string, suffix = "") =>
  `${API_BASE}/source-text/${encodeURIComponent(projectId)}${suffix}`;

async function sourceTextError(response: Response, fallback: string): Promise<Error> {
  const payload = await response.json().catch(() => null) as { detail?: unknown } | null;
  const detail = payload?.detail;
  if (typeof detail === "string") return new Error(detail);
  if (detail && typeof detail === "object" && "message" in detail && typeof detail.message === "string") {
    return new Error(detail.message);
  }
  return new Error(`${fallback} (HTTP ${response.status})`);
}

export async function fetchSourceTexts(projectId: string): Promise<{ project_id: string; sources: SourceTextRecord[] }> {
  const response = await fetch(sourceTextUrl(projectId), { cache: "no-store" });
  if (!response.ok) throw await sourceTextError(response, "无法加载原文源库");
  return response.json();
}

export async function fetchSourceTextContent(
  projectId: string,
  sourceId: string,
  chapterId?: string,
): Promise<SourceTextContentResponse> {
  const params = chapterId ? `?chapter_id=${encodeURIComponent(chapterId)}` : "";
  const response = await fetch(sourceTextUrl(projectId, `/${encodeURIComponent(sourceId)}/content${params}`), { cache: "no-store" });
  if (!response.ok) throw await sourceTextError(response, "无法读取原文");
  return response.json();
}

export async function createSourceText(
  projectId: string,
  input: { title?: string; filename?: string; text: string; allow_duplicate?: boolean },
): Promise<{ project_id: string; source: SourceTextRecord }> {
  const response = await fetch(sourceTextUrl(projectId), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) throw await sourceTextError(response, "无法保存原文");
  return response.json();
}

export async function uploadSourceText(
  projectId: string,
  file: File,
  options: { title?: string; allowDuplicate?: boolean } = {},
): Promise<{ project_id: string; source: SourceTextRecord }> {
  const formData = new FormData();
  formData.append("file", file);
  if (options.title) formData.append("title", options.title);
  formData.append("allow_duplicate", String(options.allowDuplicate ?? false));
  const response = await fetch(sourceTextUrl(projectId, "/upload"), { method: "POST", body: formData });
  if (!response.ok) throw await sourceTextError(response, "无法上传原文");
  return response.json();
}

export async function deleteSourceText(
  projectId: string,
  sourceId: string,
  expectedUpdatedAt?: string,
): Promise<{ status: string; project_id: string; source_id: string }> {
  const response = await fetch(sourceTextUrl(projectId, `/${encodeURIComponent(sourceId)}`), {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: expectedUpdatedAt ? JSON.stringify({ expected_updated_at: expectedUpdatedAt }) : undefined,
  });
  if (!response.ok) throw await sourceTextError(response, "无法删除原文");
  return response.json();
}

// =============================================================================
// Novel creation conversations
// =============================================================================

export interface CreationMessage {
  message_id: string;
  role: "user" | "assistant";
  content: string;
  source_id?: string | null;
  chapter_id?: string | null;
  provider?: string;
  model?: string;
  usage?: Record<string, unknown>;
  created_at: string;
}

export interface CreationSession {
  session_id: string;
  project_id: string;
  title: string;
  source_id: string | null;
  chapter_id: string | null;
  system_instruction: string;
  messages: CreationMessage[];
  created_at: string;
  updated_at: string;
}

export interface CreationConfig {
  provider: string;
  base_url: string;
  model: string;
  configured: boolean;
  available: boolean | null;
  status: string;
  context_limit_chars: number;
  local_first: boolean;
}

const creationUrl = (projectId: string, suffix = "") =>
  `${API_BASE}/creation/${encodeURIComponent(projectId)}${suffix}`;

async function creationError(response: Response, fallback: string): Promise<Error> {
  const payload = await response.json().catch(() => null) as { detail?: unknown } | null;
  const detail = payload?.detail;
  if (detail && typeof detail === "object" && "message" in detail && typeof detail.message === "string") return new Error(detail.message);
  if (typeof detail === "string") return new Error(detail);
  return new Error(`${fallback} (HTTP ${response.status})`);
}

export async function fetchCreationConfig(projectId: string): Promise<{ project_id: string; llm: CreationConfig }> {
  const response = await fetch(creationUrl(projectId, "/config"), { cache: "no-store" });
  if (!response.ok) throw await creationError(response, "无法读取创作模型配置");
  return response.json();
}

export async function fetchCreationSessions(projectId: string): Promise<{ project_id: string; sessions: CreationSession[] }> {
  const response = await fetch(creationUrl(projectId, "/sessions"), { cache: "no-store" });
  if (!response.ok) throw await creationError(response, "无法读取创作对话");
  return response.json();
}

export async function createCreationSession(
  projectId: string,
  input: { title?: string; source_id?: string; chapter_id?: string; system_instruction?: string } = {},
): Promise<{ project_id: string; session: CreationSession }> {
  const response = await fetch(creationUrl(projectId, "/sessions"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) throw await creationError(response, "无法创建创作对话");
  return response.json();
}

export async function sendCreationMessage(
  projectId: string,
  sessionId: string,
  input: { content: string; source_id?: string; chapter_id?: string; context_chars?: number },
): Promise<{ project_id: string; session: CreationSession; message: CreationMessage; context: { source_id: string; chapter_id: string | null; char_count: number } | null }> {
  const response = await fetch(creationUrl(projectId, `/sessions/${encodeURIComponent(sessionId)}/messages`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) throw await creationError(response, "创作模型调用失败");
  return response.json();
}

export interface ScreenplayDraftShot {
  shot_number: number;
  shot_type: string;
  description: string;
  action: string;
  dialogue: { character: string; parenthetical: string; text: string }[];
  transition: string;
  source_quote: string;
}

export interface ScreenplayDraftScene {
  scene_number: number;
  heading: string;
  location: string;
  time_of_day: string;
  action: string;
  source_quote: string;
  characters: string[];
  shots: ScreenplayDraftShot[];
}

export interface ScreenplayDraft {
  draft_id: string;
  project_id: string;
  session_id: string;
  source_id: string | null;
  chapter_id: string | null;
  status: "pending" | "approved" | "partially_applied" | "applied" | "rejected";
  instruction: string;
  provider: string;
  model: string;
  usage: Record<string, unknown>;
  revision?: number;
  applications?: { application_id: string; application_key: string; revision: number; scene_number: number; scene_id: string; shot_ids: string[]; status: "applied" | "undone"; applied_at: string; undone_at?: string }[];
  content: { title: string; logline: string; source: { source_id: string | null; chapter_id: string | null }; scenes: ScreenplayDraftScene[] };
  created_at: string;
  updated_at: string;
}

export async function fetchCreationDrafts(projectId: string, sessionId?: string): Promise<{ project_id: string; drafts: ScreenplayDraft[] }> {
  const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
  const response = await fetch(creationUrl(projectId, `/drafts${query}`), { cache: "no-store" });
  if (!response.ok) throw await creationError(response, "无法读取剧本草稿");
  return response.json();
}

export async function createScreenplayDraft(
  projectId: string,
  sessionId: string,
  input: { source_id?: string; chapter_id?: string; instruction?: string; scene_count?: number; shots_per_scene?: number; context_chars?: number } = {},
): Promise<{ project_id: string; draft: ScreenplayDraft }> {
  const response = await fetch(creationUrl(projectId, `/sessions/${encodeURIComponent(sessionId)}/screenplay-drafts`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) throw await creationError(response, "无法生成剧本草稿");
  return response.json();
}

export async function regenerateScreenplayScene(
  projectId: string,
  draftId: string,
  sceneNumber: number,
  input: { source_id?: string; chapter_id?: string; instruction?: string; shots_per_scene?: number; context_chars?: number } = {},
): Promise<{ project_id: string; draft: ScreenplayDraft }> {
  const response = await fetch(creationUrl(projectId, `/drafts/${encodeURIComponent(draftId)}/scenes/${sceneNumber}/regenerate`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) throw await creationError(response, "无法重新生成场景");
  return response.json();
}

export interface ScreenplayDraftDiff {
  project_id: string;
  draft_id: string;
  from_revision: number;
  to_revision: number;
  changes: { scene_number: number | null; before: unknown; after: unknown }[];
}

export async function fetchScreenplayDraftDiff(projectId: string, draftId: string, fromRevision: number, toRevision?: number): Promise<ScreenplayDraftDiff> {
  const params = new URLSearchParams({ from_revision: String(fromRevision) });
  if (toRevision !== undefined) params.set("to_revision", String(toRevision));
  const response = await fetch(creationUrl(projectId, `/drafts/${encodeURIComponent(draftId)}/diff?${params.toString()}`), { cache: "no-store" });
  if (!response.ok) throw await creationError(response, "无法读取剧本草稿差异");
  return response.json();
}

export async function approveScreenplayDraft(projectId: string, draftId: string, expectedRevision?: number): Promise<{ project_id: string; draft: ScreenplayDraft }> {
  const response = await fetch(creationUrl(projectId, `/drafts/${encodeURIComponent(draftId)}/approve`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(expectedRevision ? { expected_revision: expectedRevision } : {}),
  });
  if (!response.ok) throw await creationError(response, "无法批准剧本草稿");
  return response.json();
}

export async function applyScreenplayDraft(projectId: string, draftId: string, sceneNumbers?: number[], expectedRevision?: number): Promise<{ project_id: string; draft: ScreenplayDraft; applied: unknown[]; skipped: unknown[]; idempotent: boolean }> {
  const response = await fetch(creationUrl(projectId, `/drafts/${encodeURIComponent(draftId)}/apply`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...(sceneNumbers ? { scene_numbers: sceneNumbers } : {}), ...(expectedRevision ? { expected_revision: expectedRevision } : {}) }),
  });
  if (!response.ok) throw await creationError(response, "无法应用剧本草稿");
  return response.json();
}

export async function undoScreenplayApplication(projectId: string, draftId: string, applicationId: string): Promise<{ project_id: string; draft: ScreenplayDraft; application: unknown; idempotent: boolean }> {
  const response = await fetch(creationUrl(projectId, `/drafts/${encodeURIComponent(draftId)}/applications/${encodeURIComponent(applicationId)}/undo`), { method: "POST" });
  if (!response.ok) throw await creationError(response, "无法撤销剧本应用");
  return response.json();
}

/**
 * Render a recorded previs WebM clip to MP4 on the backend using the bundled
 * ffmpeg. The MP4 is stored in the project's video library and can be used as
 * a reference clip or motion reference. Does NOT require ComfyUI or any AI
 * model — this is a pure video transcode.
 *
 * @param blob    Recorded WebM blob from the viewfinder canvas.
 * @param projectId   Project ID for library storage.
 * @param resolution  Target resolution ("480p" | "720p" | "1080p"). ffmpeg
 *                    scales the WebM to this height while preserving aspect
 *                    ratio. Default "720p".
 * @param aspectRatio Target aspect ratio ("16:9" | "2.39:1"). ffmpeg pads/
 *                    crops to this ratio. Default "16:9".
 */
export async function renderPrevisToMp4(
  blob: Blob,
  projectId: string = "default",
  resolution: string = "720p",
  aspectRatio: string = "16:9",
): Promise<{ filename: string; video_url: string; size_bytes: number; duration_seconds: number | null; format: string }> {
  const formData = new FormData();
  const ext = blob.type.includes("mp4") ? "mp4" : "webm";
  formData.append("file", blob, `previs_recording.${ext}`);
  formData.append("project_id", projectId);
  formData.append("resolution", resolution);
  formData.append("aspect_ratio", aspectRatio);
  const resp = await fetch(`${API_BASE}/generate/previs/render`, {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to render previs" }));
    throw new Error(err.detail || "Failed to render previs to MP4");
  }
  return resp.json();
}

/**
 * Load the saved previs scene for a project (null when never saved).
 * The document schema is owned by usePrevisStore (versioned).
 */
export async function fetchPrevisScene(
  projectId: string = "default",
): Promise<{ scene: import("./usePrevisStore").PrevisScenePayload | null }> {
  const resp = await fetch(`${API_BASE}/previs/${projectId}`);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to load previs scene" }));
    throw new Error(err.detail || "Failed to load previs scene");
  }
  return resp.json();
}

/** Persist the previs scene (proxies, camera channels, timeline settings) to the Vault. */
export async function savePrevisScene(
  projectId: string,
  scene: import("./usePrevisStore").PrevisScenePayload,
): Promise<{ status: string; bytes: number }> {
  const resp = await fetch(`${API_BASE}/previs/${projectId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(scene),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to save previs scene" }));
    throw new Error(err.detail || "Failed to save previs scene");
  }
  return resp.json();
}

/** Apply a saved previs snapshot to a shot's generation recipe. */
export async function applyPrevisToShot(
  projectId: string,
  shotId: string,
  request: {
    scene: import("./usePrevisStore").PrevisScenePayload;
    motion_reference_path?: string | null;
  },
): Promise<{
  status: string;
  project_id: string;
  shot_id: string;
  previs_scene_version: number;
  motion_reference_path: string | null;
  camera_movement: Record<string, unknown>;
}> {
  const resp = await fetch(`${API_BASE}/previs/${projectId}/apply`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shot_id: shotId, ...request }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Failed to apply previs to shot" }));
    throw new Error(err.detail || "Failed to apply previs to shot");
  }
  return resp.json();
}

// Project AI director sessions. The director API returns proposals only;
// applying a card to project data is intentionally a separate workflow.
export type DirectorScope = "project" | "screenplay" | "scene" | "shot";
export type DirectorCardKind = "brief" | "character" | "scene" | "shot" | "prompt" | "question" | "checklist";
export type DirectorCardStatus = "proposed" | "accepted" | "rejected" | "superseded";

export interface DirectorContext {
  scope: DirectorScope;
  focus: string;
  scene_ids: string[];
  shot_ids: string[];
  asset_ids: string[];
}

export interface DirectorMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  card_ids: string[];
  created_at: string;
}

export interface DirectorCard {
  id: string;
  kind: DirectorCardKind;
  title: string;
  payload: Record<string, unknown>;
  status: DirectorCardStatus;
  source_message_id: string;
  created_at: string;
  updated_at: string;
}

export type CreativeBlockKind = "theme" | "characters" | "world" | "scene_outline" | "screenplay";
export type CreativeBlockStatus = "proposed" | "accepted" | "rejected";

export interface CreativeRevision {
  id: string;
  content: unknown;
  created_at: string;
}

export interface CreativeBlock {
  id: string;
  kind: CreativeBlockKind;
  title: string;
  status: CreativeBlockStatus;
  content: unknown;
  revisions: CreativeRevision[];
  current_revision_id: string;
  created_at: string;
  updated_at: string;
}

export interface CreativePlan {
  id: string;
  idea: string;
  blocks: CreativeBlock[];
  created_at: string;
  updated_at: string;
}

export type ScreenplayPlanStatus = "draft" | "applied";

export interface ScreenplayShotPlan {
  id: string;
  scene_index: number;
  shot_type: string;
  name: string;
  description: string;
  action: string;
  action_lines: string[];
  dialogue: string;
  dialogue_blocks: Array<Record<string, unknown>>;
  transition: string | null;
  visual_direction: string;
  camera_movement: Record<string, unknown> | null;
  duration_seconds: number | null;
  character_asset_ids: string[];
  prop_asset_ids: string[];
}

export interface ScreenplayScenePlan {
  id: string;
  scene_index: number;
  scene_number: number;
  heading: string;
  name: string;
  description: string;
  screenplay_location: string;
  time_of_day: string;
  mood: string;
  lighting: string;
  shots: ScreenplayShotPlan[];
}

export interface ScreenplayPlan {
  id: string;
  creative_plan_id: string;
  status: ScreenplayPlanStatus;
  scenes: ScreenplayScenePlan[];
  applied_scene_ids: string[];
  applied_shot_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface ScreenplayPlanApplyResponse {
  session: DirectorSession;
  scenes_created: number;
  shots_created: number;
  scene_ids: string[];
  shot_ids: string[];
}

export type AssetEntityKind = "character" | "location" | "prop" | "wardrobe" | "style";
export type AssetMatchType = "exact" | "candidate" | "new";
export type AssetDecision = "pending" | "accepted" | "rejected";

export interface AssetMatchCandidate {
  asset_id: string;
  asset_type: string;
  asset_name: string;
  score: number;
  reason: string;
  conflicts: string[];
}

export interface AssetPlanItem {
  id: string;
  kind: AssetEntityKind;
  name: string;
  description: string;
  source_refs: string[];
  match_type: AssetMatchType;
  candidates: AssetMatchCandidate[];
  proposed_asset: Record<string, unknown>;
  reasons: string[];
  conflicts: string[];
  needs_confirmation: boolean;
  decision: AssetDecision;
}

export interface AssetPlan {
  id: string;
  screenplay_plan_id: string;
  items: AssetPlanItem[];
  created_at: string;
  updated_at: string;
}

export interface PromptReference {
  asset_id: string;
  asset_type: string;
  asset_name: string;
  role: string;
  image_path: string | null;
  reason: string;
  order: number;
}

export interface PromptPlanEntry {
  id: string;
  scene_plan_id: string;
  shot_plan_id: string;
  scene_number: number;
  shot_name: string;
  positive_prompt: string;
  negative_prompt: string;
  reference_order: PromptReference[];
  model_id: string;
  model_capabilities: Record<string, unknown>;
  driver_request: Record<string, unknown>;
}

export interface PromptPlan {
  id: string;
  screenplay_plan_id: string;
  model_id: string;
  model_capabilities: Record<string, unknown>;
  entries: PromptPlanEntry[];
  created_at: string;
  updated_at: string;
}

export type ChangeEntityType = "scene" | "shot" | "asset" | "timeline";
export type ChangeStatus = "pending" | "accepted" | "rejected" | "applied";
export type ChangeSetStatus = "draft" | "partially_applied" | "applied" | "undone";

export interface ChangeOperation {
  id: string;
  entity_type: ChangeEntityType;
  entity_id: string;
  field_path: string;
  before: unknown;
  after: unknown;
  reason: string;
  status: ChangeStatus;
  updated_at: string;
}

export interface ChangeSet {
  id: string;
  title: string;
  source: string;
  changes: ChangeOperation[];
  status: ChangeSetStatus;
  created_at: string;
  updated_at: string;
}

export interface ChangeSetMutationResponse {
  session: DirectorSession;
  changed_ids: string[];
}

export interface DirectorSession {
  id: string;
  project_id: string;
  title: string;
  context: DirectorContext;
  messages: DirectorMessage[];
  cards: DirectorCard[];
  creative_plans: CreativePlan[];
  screenplay_plans: ScreenplayPlan[];
  asset_plans: AssetPlan[];
  prompt_plans: PromptPlan[];
  change_sets: ChangeSet[];
  created_at: string;
  updated_at: string;
}

const directorUrl = (projectId: string, suffix = "") =>
  `${API_BASE}/director/${encodeURIComponent(projectId)}/sessions${suffix}`;

export async function fetchDirectorSessions(projectId: string): Promise<DirectorSession[]> {
  const response = await fetch(directorUrl(projectId), { cache: "no-store" });
  if (!response.ok) throw new Error(`Failed to load director sessions: ${response.status}`);
  return response.json();
}

export async function createDirectorSession(
  projectId: string,
  input: { title?: string; context?: Partial<DirectorContext> } = {},
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to create director session: ${response.status}`);
  }
  return response.json();
}

export async function updateDirectorSession(
  projectId: string,
  sessionId: string,
  input: { title?: string; context?: DirectorContext },
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}`), {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to update director session: ${response.status}`);
  }
  return response.json();
}

export async function sendDirectorMessage(
  projectId: string,
  sessionId: string,
  content: string,
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/messages`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to send director message: ${response.status}`);
  }
  return response.json();
}

export async function decideDirectorCard(
  projectId: string,
  sessionId: string,
  cardId: string,
  status: "accepted" | "rejected",
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/cards/${encodeURIComponent(cardId)}/decision`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to decide director card: ${response.status}`);
  }
  return response.json();
}

export async function createCreativePlan(
  projectId: string,
  sessionId: string,
  idea: string,
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/creative-plans`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ idea }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to create creative plan: ${response.status}`);
  }
  return response.json();
}

export async function decideCreativeBlock(
  projectId: string,
  sessionId: string,
  planId: string,
  blockId: string,
  status: "accepted" | "rejected",
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/creative-plans/${encodeURIComponent(planId)}/blocks/${encodeURIComponent(blockId)}/decision`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to decide creative block: ${response.status}`);
  }
  return response.json();
}

export async function rewriteCreativeBlock(
  projectId: string,
  sessionId: string,
  planId: string,
  blockId: string,
  instruction: string,
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/creative-plans/${encodeURIComponent(planId)}/blocks/${encodeURIComponent(blockId)}/rewrite`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ instruction }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to rewrite creative block: ${response.status}`);
  }
  return response.json();
}

export async function rollbackCreativeBlock(
  projectId: string,
  sessionId: string,
  planId: string,
  blockId: string,
  revisionId?: string,
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/creative-plans/${encodeURIComponent(planId)}/blocks/${encodeURIComponent(blockId)}/rollback`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(revisionId ? { revision_id: revisionId } : {}),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to rollback creative block: ${response.status}`);
  }
  return response.json();
}

export async function createScreenplayPlan(
  projectId: string,
  sessionId: string,
  creativePlanId: string,
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/creative-plans/${encodeURIComponent(creativePlanId)}/screenplay-plans`), {
    method: "POST",
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to create screenplay plan: ${response.status}`);
  }
  return response.json();
}

export async function createAssetPlan(
  projectId: string,
  sessionId: string,
  screenplayPlanId: string,
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/screenplay-plans/${encodeURIComponent(screenplayPlanId)}/asset-plans`), {
    method: "POST",
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to create asset plan: ${response.status}`);
  }
  return response.json();
}

export async function createPromptPlan(
  projectId: string,
  sessionId: string,
  screenplayPlanId: string,
  input: { model_id?: string; model_capabilities?: Record<string, unknown>; negative_prompt?: string } = {},
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/screenplay-plans/${encodeURIComponent(screenplayPlanId)}/prompt-plans`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to create prompt plan: ${response.status}`);
  }
  return response.json();
}

export async function updatePromptPlan(
  projectId: string,
  sessionId: string,
  promptPlanId: string,
  entries: PromptPlanEntry[],
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/prompt-plans/${encodeURIComponent(promptPlanId)}`), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ entries }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to update prompt plan: ${response.status}`);
  }
  return response.json();
}

export async function createChangeSet(
  projectId: string,
  sessionId: string,
  input: { title?: string; source?: string; changes: Array<{ entity_type: ChangeEntityType; entity_id: string; field_path: string; before: unknown; after: unknown; reason?: string }> },
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/change-sets`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to create change set: ${response.status}`);
  }
  return response.json();
}

export async function decideChange(
  projectId: string,
  sessionId: string,
  changeSetId: string,
  changeId: string,
  status: "accepted" | "rejected",
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/change-sets/${encodeURIComponent(changeSetId)}/changes/${encodeURIComponent(changeId)}/decision`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to decide change: ${response.status}`);
  }
  return response.json();
}

export async function applyChangeSet(
  projectId: string,
  sessionId: string,
  changeSetId: string,
  changeIds?: string[],
): Promise<ChangeSetMutationResponse> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/change-sets/${encodeURIComponent(changeSetId)}/apply`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ confirm: true, ...(changeIds ? { change_ids: changeIds } : {}) }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(typeof error.detail === "string" ? error.detail : `Failed to apply change set: ${response.status}`);
  }
  return response.json();
}

export async function undoChangeSet(
  projectId: string,
  sessionId: string,
  changeSetId: string,
  changeIds?: string[],
): Promise<ChangeSetMutationResponse> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/change-sets/${encodeURIComponent(changeSetId)}/undo`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ confirm: true, ...(changeIds ? { change_ids: changeIds } : {}) }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(typeof error.detail === "string" ? error.detail : `Failed to undo change set: ${response.status}`);
  }
  return response.json();
}

export async function updateScreenplayPlan(
  projectId: string,
  sessionId: string,
  screenplayPlanId: string,
  scenes: ScreenplayScenePlan[],
): Promise<DirectorSession> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/screenplay-plans/${encodeURIComponent(screenplayPlanId)}`), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scenes }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to update screenplay plan: ${response.status}`);
  }
  return response.json();
}

export async function applyScreenplayPlan(
  projectId: string,
  sessionId: string,
  screenplayPlanId: string,
): Promise<ScreenplayPlanApplyResponse> {
  const response = await fetch(directorUrl(projectId, `/${encodeURIComponent(sessionId)}/screenplay-plans/${encodeURIComponent(screenplayPlanId)}/apply`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ confirm: true }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to apply screenplay plan: ${response.status}`);
  }
  return response.json();
}


// Project production canvas
export async function fetchCanvasState(projectId: string): Promise<ProjectCanvasState> {
  const response = await fetch(`${API_BASE}/canvas/${encodeURIComponent(projectId)}`);
  if (!response.ok) {
    throw new Error(`Failed to load project canvas: ${response.status} ${response.statusText}`);
  }
  return response.json();
}

export async function saveCanvasState(
  projectId: string,
  state: ProjectCanvasState,
): Promise<ProjectCanvasState> {
  const response = await fetch(`${API_BASE}/canvas/${encodeURIComponent(projectId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to save project canvas: ${response.status}`);
  }
  return response.json();
}

// Reusable director templates. Templates are snapshots; instantiation creates
// new graph/reference ids in the target project and never links live state.
export interface DirectorTemplateSummary {
  id: string;
  name: string;
  description: string;
  current_version: number;
  version_count: number;
  source_project_id: string;
  asset_reference_count: number;
  created_at: string;
  updated_at: string;
}

export interface DirectorTemplateAssetReference {
  template_ref_id: string;
  source_asset_id: string;
  asset: Record<string, unknown>;
}

export interface DirectorTemplateVersion {
  version: number;
  created_at: string;
  source_project_id: string;
  snapshot: {
    source_project_id: string;
    source_project_name: string;
    canvas: ProjectCanvasState;
    asset_references: DirectorTemplateAssetReference[];
    created_at: string;
  };
}

export interface DirectorTemplate extends DirectorTemplateSummary {
  schema_version: number;
  versions: DirectorTemplateVersion[];
}

export interface DirectorTemplateInstance {
  id: string;
  template_id: string;
  template_version: number;
  target_project_id: string;
  created_at: string;
  asset_mapping: Record<string, string>;
  shot_mapping: Record<string, string>;
  unresolved_references: Array<{ kind: string; source_id: string; placeholder: string; reason: string }>;
  node_ids: string[];
}

export async function listDirectorTemplates(): Promise<{ templates: DirectorTemplateSummary[] }> {
  const response = await fetch(`${API_BASE}/director-templates`, { cache: "no-store" });
  if (!response.ok) throw new Error(`Failed to load director templates: ${response.status}`);
  return response.json();
}

export async function createDirectorTemplate(
  name: string,
  sourceProjectId: string,
  description = "",
  nodeIds: string[] = [],
  assetIds: string[] = [],
): Promise<{ template: DirectorTemplate; summary: DirectorTemplateSummary }> {
  const response = await fetch(`${API_BASE}/director-templates`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, description, source_project_id: sourceProjectId, node_ids: nodeIds, asset_ids: assetIds }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(typeof error.detail === "string" ? error.detail : `Failed to create director template: ${response.status}`);
  }
  return response.json();
}

export async function addDirectorTemplateVersion(
  templateId: string,
  sourceProjectId: string,
  description?: string,
  nodeIds: string[] = [],
  assetIds: string[] = [],
): Promise<{ template: DirectorTemplate; summary: DirectorTemplateSummary; version: number }> {
  const response = await fetch(`${API_BASE}/director-templates/${encodeURIComponent(templateId)}/versions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_project_id: sourceProjectId, description, node_ids: nodeIds, asset_ids: assetIds }),
  });
  if (!response.ok) throw new Error(`Failed to create director template version: ${response.status}`);
  return response.json();
}

export async function instantiateDirectorTemplate(
  templateId: string,
  targetProjectId: string,
  assetMapping: Record<string, string> = {},
  shotMapping: Record<string, string> = {},
  version?: number,
): Promise<{ instance: DirectorTemplateInstance; canvas: ProjectCanvasState; summary: { nodes_added: number; connections_added: number; unresolved_references: number } }> {
  const response = await fetch(`${API_BASE}/director-templates/${encodeURIComponent(templateId)}/instantiate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ target_project_id: targetProjectId, asset_mapping: assetMapping, shot_mapping: shotMapping, ...(version ? { version } : {}) }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(typeof error.detail === "string" ? error.detail : `Failed to instantiate director template: ${response.status}`);
  }
  return response.json();
}

export type ProductionNodeRunScope = "single" | "downstream";
export type ProductionNodeRunAction = "pause" | "resume" | "stop" | "retry" | "skip";

export interface ProductionNodeRunResponse {
  runs: ProductionRun[];
  jobs: Array<Record<string, unknown>>;
}

export async function fetchProductionNodeRuns(projectId: string): Promise<ProductionNodeRunResponse> {
  const response = await fetch(`${API_BASE}/canvas/${encodeURIComponent(projectId)}/runs`, { cache: "no-store" });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to load production node runs: ${response.status}`);
  }
  return response.json();
}

export type MediaReferenceKind = ProductionMediaReference["kind"];

export interface MediaReferenceInput {
  id?: string;
  kind: MediaReferenceKind;
  source_id: string;
  version_id?: string | null;
  url?: string | null;
  snapshot?: Record<string, unknown>;
}

export async function fetchMediaReferences(projectId: string): Promise<ProductionMediaReference[]> {
  const response = await fetch(`${API_BASE}/canvas/${encodeURIComponent(projectId)}/media-references`, { cache: "no-store" });
  if (!response.ok) throw new Error(`Failed to load media references: ${response.status}`);
  return response.json();
}

export async function registerMediaReference(
  projectId: string,
  reference: MediaReferenceInput,
): Promise<ProductionMediaReference> {
  const response = await fetch(`${API_BASE}/canvas/${encodeURIComponent(projectId)}/media-references`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(reference),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to register media reference: ${response.status}`);
  }
  return response.json();
}

export async function runProductionNode(
  projectId: string,
  nodeId: string,
  scope: ProductionNodeRunScope = "single",
  inputSnapshot: Record<string, unknown> = {},
  inputReferences: string[] = [],
): Promise<ProductionNodeRunResponse> {
  const response = await fetch(`${API_BASE}/canvas/${encodeURIComponent(projectId)}/nodes/${encodeURIComponent(nodeId)}/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scope, input_snapshot: inputSnapshot, input_references: inputReferences }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to run production node: ${response.status}`);
  }
  return response.json();
}

export async function controlProductionNodeRun(
  projectId: string,
  runId: string,
  action: ProductionNodeRunAction,
): Promise<ProductionNodeRunResponse> {
  const response = await fetch(`${API_BASE}/canvas/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(runId)}/${action}`, {
    method: "POST",
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to ${action} production node run: ${response.status}`);
  }
  return response.json();
}

// Unified project task center. The server returns ledger-backed summaries and
// only exposes controls that the underlying task type actually supports.
export type TaskControlAction = "pause" | "resume" | "retry" | "cancel";

export interface TaskSource {
  stage: string;
  scene_id: string | null;
  shot_id: string | null;
  node_id: string | null;
}

export interface ProjectTask {
  task_id: string;
  job_type: string;
  label: string;
  status: string;
  progress: number | null;
  model_id: string | null;
  scene_id: string | null;
  shot_id: string | null;
  created_at: string;
  updated_at: string;
  error: string | null;
  actions: TaskControlAction[];
  source: TaskSource;
  metadata: Record<string, unknown>;
}

export interface ProjectTaskResponse {
  project_id: string;
  total: number;
  active_count: number;
  tasks: ProjectTask[];
}

export interface ProjectTaskFilters {
  status?: string;
  jobType?: string;
  sceneId?: string;
  shotId?: string;
  updatedAfter?: string;
  limit?: number;
}

export async function fetchProjectTasks(projectId: string, filters: ProjectTaskFilters = {}): Promise<ProjectTaskResponse> {
  const params = new URLSearchParams();
  if (filters.status) params.set("status", filters.status);
  if (filters.jobType) params.set("job_type", filters.jobType);
  if (filters.sceneId) params.set("scene_id", filters.sceneId);
  if (filters.shotId) params.set("shot_id", filters.shotId);
  if (filters.updatedAfter) params.set("updated_after", filters.updatedAfter);
  if (filters.limit) params.set("limit", String(filters.limit));
  const query = params.toString();
  const response = await fetch(`${API_BASE}/tasks/${encodeURIComponent(projectId)}${query ? `?${query}` : ""}`, { cache: "no-store" });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to load project tasks: ${response.status}`);
  }
  return response.json();
}

export async function controlProjectTask(
  projectId: string,
  task: ProjectTask,
  action: TaskControlAction,
): Promise<{ action: TaskControlAction; task: ProjectTask; result: unknown }> {
  const [jobType, ...jobIdParts] = task.task_id.split(":");
  const jobId = jobIdParts.join(":");
  const response = await fetch(`${API_BASE}/tasks/${encodeURIComponent(projectId)}/${encodeURIComponent(jobType)}/${encodeURIComponent(jobId)}/control`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || `Failed to ${action} project task: ${response.status}`);
  }
  return response.json();
}

// Project-local discovery across assets, world cards, workflow templates, and
// explicitly configured local/NAS mappings. Search responses contain metadata
// and traceable references; media files are not opened by the discovery API.
export type DiscoveryKind = "asset" | "world_card" | "workflow_template" | "mapping" | "file";

export interface DiscoveryResult {
  id: string;
  kind: DiscoveryKind | string;
  title: string;
  subtitle: string;
  description: string;
  project_id: string;
  path: string | null;
  size_bytes: number | null;
  updated_at: string | null;
  recent_at: string | null;
  reference: Record<string, unknown>;
  actions: string[];
  metadata: Record<string, unknown>;
}

export interface DiscoveryResponse {
  project_id: string;
  query: string;
  kind: string | null;
  recent_only: boolean;
  total: number;
  results: DiscoveryResult[];
}

export async function fetchProjectDiscovery(
  projectId: string,
  options: { query?: string; kind?: string; recentOnly?: boolean; limit?: number } = {},
): Promise<DiscoveryResponse> {
  const params = new URLSearchParams();
  if (options.query) params.set("q", options.query);
  if (options.kind) params.set("kind", options.kind);
  if (options.recentOnly) params.set("recent_only", "true");
  if (options.limit) params.set("limit", String(options.limit));
  const query = params.toString();
  const response = await fetch(`${API_BASE}/discovery/${encodeURIComponent(projectId)}${query ? `?${query}` : ""}`, { cache: "no-store" });
  if (!response.ok) throw new Error(`Failed to search local materials: ${response.status}`);
  return response.json();
}

export async function markDiscoveryRecent(
  projectId: string,
  referenceId: string,
  kind: string,
  action = "open",
): Promise<{ status: string; project_id: string; recent: { reference_id: string; kind: string; action: string; used_at: string } }> {
  const response = await fetch(`${API_BASE}/discovery/${encodeURIComponent(projectId)}/recent`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reference_id: referenceId, kind, action }),
  });
  if (!response.ok) throw new Error(`Failed to record recent material: ${response.status}`);
  return response.json();
}

export async function bindDiscoveryReference(
  projectId: string,
  referenceId: string,
  targetType: "scene" | "shot",
  targetId: string,
  retention = "fully_preserved",
): Promise<Record<string, unknown>> {
  const response = await fetch(`${API_BASE}/discovery/${encodeURIComponent(projectId)}/references`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reference_id: referenceId, target_type: targetType, target_id: targetId, retention }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(typeof error.detail === "string" ? error.detail : `Failed to bind material: ${response.status}`);
  }
  return response.json();
}

export async function importDiscoveredTemplate(
  projectId: string,
  referenceId: string,
  options: { name?: string; kind?: WorkflowTemplateKind } = {},
): Promise<Record<string, unknown>> {
  const response = await fetch(`${API_BASE}/discovery/${encodeURIComponent(projectId)}/templates/import-file`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reference_id: referenceId, ...options }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(typeof error.detail === "string" ? error.detail : `Failed to import discovered template: ${response.status}`);
  }
  return response.json();
}

// ---------------------------------------------------------------------------
// Local workstation authentication and project membership
// ---------------------------------------------------------------------------

export interface AuthUser {
  id: string;
  username: string;
  email: string;
  created_at: string;
  disabled?: boolean;
  role?: string;
}

export interface AuthStatus {
  enabled: boolean;
  bootstrap_required: boolean;
  token_ttl_seconds: number;
}

export interface AuthSession {
  token: string;
  expires_at: string;
  user: AuthUser;
}

export interface ProjectMember extends AuthUser {
  role: "owner" | "editor" | "generator" | "reviewer" | "viewer";
}

async function authJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { ...init, credentials: "include" });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(payload.detail || `Authentication request failed (HTTP ${response.status})`);
  }
  return response.json();
}

export function getAuthStatus(): Promise<AuthStatus> {
  return authJson<AuthStatus>(`${API_BASE}/auth/status`, { cache: "no-store" });
}

export function bootstrapAuth(username: string, password: string, email = ""): Promise<AuthSession> {
  return authJson<AuthSession>(`${API_BASE}/auth/bootstrap`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password, email }),
  });
}

export function loginAuth(identifier: string, password: string): Promise<AuthSession> {
  return authJson<AuthSession>(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ identifier, password }),
  });
}

export function logoutAuth(): Promise<{ status: string }> {
  return authJson<{ status: string }>(`${API_BASE}/auth/logout`, { method: "POST" });
}

export function getAuthMe(): Promise<{ user: AuthUser }> {
  return authJson<{ user: AuthUser }>(`${API_BASE}/auth/me`, { cache: "no-store" });
}

export function listAuthUsers(): Promise<{ users: AuthUser[] }> {
  return authJson<{ users: AuthUser[] }>(`${API_BASE}/auth/users`, { cache: "no-store" });
}

export function createAuthUser(username: string, password: string, email = ""): Promise<{ user: AuthUser }> {
  return authJson<{ user: AuthUser }>(`${API_BASE}/auth/users`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password, email }),
  });
}

export function listProjectMembers(projectId: string): Promise<{ project_id: string; members: ProjectMember[]; roles: string[] }> {
  return authJson(`${API_BASE}/projects/${encodeURIComponent(projectId)}/members`, { cache: "no-store" });
}

export function addProjectMember(projectId: string, username: string, role: ProjectMember["role"]) {
  return authJson<{ project_id: string; member: ProjectMember }>(`${API_BASE}/projects/${encodeURIComponent(projectId)}/members`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, role }),
  });
}

export function updateProjectMember(projectId: string, userId: string, role: ProjectMember["role"]) {
  return authJson<{ project_id: string; member: ProjectMember }>(`${API_BASE}/projects/${encodeURIComponent(projectId)}/members/${encodeURIComponent(userId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ role }),
  });
}

export function removeProjectMember(projectId: string, userId: string) {
  return authJson<{ project_id: string; user_id: string; status: string }>(`${API_BASE}/projects/${encodeURIComponent(projectId)}/members/${encodeURIComponent(userId)}`, {
    method: "DELETE",
  });
}

export type CommentTargetType = "scene" | "shot" | "asset" | "take" | "timeline_clip";
export type CommentStatus = "open" | "in_progress" | "resolved" | "reopened" | "wont_fix";

export interface CommentReference {
  target_type: CommentTargetType;
  target_id: string;
  version?: string | null;
  label?: string;
}

export interface ProjectComment {
  id: string;
  project_id: string;
  thread_id: string;
  parent_id?: string | null;
  target: {
    target_type: CommentTargetType;
    target_id: string;
    version: string;
    snapshot: Record<string, any>;
  };
  target_state: {
    state: "current" | "stale" | "missing";
    current_version: string | null;
    current_snapshot: Record<string, any> | null;
  };
  body: string;
  author: { id: string; username: string };
  assignee_id?: string | null;
  references: CommentReference[];
  status: CommentStatus;
  revision: number;
  reply_count: number;
  created_at: string;
  updated_at: string;
  resolved_at?: string | null;
  resolved_by?: { id: string; username: string } | null;
}

export interface ProjectCommentsResponse {
  project_id: string;
  comments: ProjectComment[];
}

export async function listProjectComments(
  projectId: string,
  filters: { targetType?: CommentTargetType; targetId?: string; status?: CommentStatus; assignedTo?: string; includeResolved?: boolean } = {},
): Promise<ProjectCommentsResponse> {
  const params = new URLSearchParams();
  if (filters.targetType) params.set("target_type", filters.targetType);
  if (filters.targetId) params.set("target_id", filters.targetId);
  if (filters.status) params.set("status", filters.status);
  if (filters.assignedTo) params.set("assigned_to", filters.assignedTo);
  if (filters.includeResolved !== undefined) params.set("include_resolved", String(filters.includeResolved));
  const query = params.toString();
  const response = await fetch(`${API_BASE}/comments/${encodeURIComponent(projectId)}${query ? `?${query}` : ""}`, { cache: "no-store" });
  if (!response.ok) throw new Error(`Failed to load comments: ${response.status}`);
  return response.json();
}

export async function createProjectComment(
  projectId: string,
  input: {
    target_type: CommentTargetType;
    target_id: string;
    target_version?: string;
    body: string;
    parent_id?: string;
    assignee_id?: string;
    references?: CommentReference[];
  },
): Promise<ProjectComment> {
  const response = await fetch(`${API_BASE}/comments/${encodeURIComponent(projectId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(payload.detail || `Failed to create comment: ${response.status}`);
  }
  return response.json();
}

export async function updateProjectComment(
  projectId: string,
  commentId: string,
  input: { body?: string; status?: CommentStatus; assignee_id?: string | null; references?: CommentReference[]; expected_revision?: number },
): Promise<ProjectComment> {
  const response = await fetch(`${API_BASE}/comments/${encodeURIComponent(projectId)}/${encodeURIComponent(commentId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(payload.detail || `Failed to update comment: ${response.status}`);
  }
  return response.json();
}

export function resolveProjectComment(projectId: string, commentId: string): Promise<ProjectComment> {
  return updateCommentStatus(projectId, commentId, "resolve");
}

export function reopenProjectComment(projectId: string, commentId: string): Promise<ProjectComment> {
  return updateCommentStatus(projectId, commentId, "reopen");
}

async function updateCommentStatus(projectId: string, commentId: string, action: "resolve" | "reopen"): Promise<ProjectComment> {
  const response = await fetch(`${API_BASE}/comments/${encodeURIComponent(projectId)}/${encodeURIComponent(commentId)}/${action}`, { method: "POST" });
  if (!response.ok) throw new Error(`Failed to ${action} comment: ${response.status}`);
  return response.json();
}

export interface ProjectSnapshot {
  schema_version: number;
  id: string;
  label: string;
  note: string;
  created_at: string;
  actor: { id: string; username: string };
  state_hash: string;
  files: Array<{ path: string; sha256: string; bytes: number }>;
  media_policy: "metadata_only";
}

export interface SnapshotCompareResponse {
  snapshot_id: string;
  snapshot_state_hash: string;
  current_state_hash: string;
  matches: boolean;
  added: string[];
  removed: string[];
  changed: string[];
  media_policy: "metadata_only";
}

export interface ProjectAuditEvent {
  id: string;
  created_at: string;
  action: string;
  method: string;
  path: string;
  resource_type?: string | null;
  resource_id?: string | null;
  status_code?: number | null;
  actor: { id: string; username: string };
  metadata: Record<string, any>;
}

export interface ProjectCostResponse {
  project_id: string;
  totals: {
    jobs: number;
    completed: number;
    failed: number;
    wall_clock_seconds: number;
    compute_seconds: number;
  };
  jobs: Array<{
    job_type: string;
    job_id: string;
    status: string;
    created_at?: string;
    updated_at?: string;
    estimate?: Record<string, any> | null;
    actual?: Record<string, any> | null;
    wall_clock_seconds?: number | null;
    compute_seconds?: number | null;
    cost?: Record<string, any> | null;
  }>;
}

async function projectHistoryJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { ...init, credentials: "include" });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(payload.detail || `Project history request failed (HTTP ${response.status})`);
  }
  return response.json();
}

export function listProjectSnapshots(projectId: string): Promise<{ project_id: string; snapshots: ProjectSnapshot[]; current_state_hash: string; media_policy: "metadata_only" }> {
  return projectHistoryJson<{ project_id: string; snapshots: ProjectSnapshot[]; current_state_hash: string; media_policy: "metadata_only" }>(`${API_BASE}/project-history/${encodeURIComponent(projectId)}/snapshots`, { cache: "no-store" });
}

export function createProjectSnapshot(projectId: string, label = "", note = ""): Promise<ProjectSnapshot> {
  return projectHistoryJson<ProjectSnapshot>(`${API_BASE}/project-history/${encodeURIComponent(projectId)}/snapshots`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ label, note }),
  });
}

export function compareProjectSnapshot(projectId: string, snapshotId: string): Promise<SnapshotCompareResponse> {
  return projectHistoryJson<SnapshotCompareResponse>(`${API_BASE}/project-history/${encodeURIComponent(projectId)}/snapshots/${encodeURIComponent(snapshotId)}/compare`, { cache: "no-store" });
}

export function restoreProjectSnapshot(projectId: string, snapshotId: string, expectedStateHash?: string): Promise<Record<string, any>> {
  return projectHistoryJson<Record<string, any>>(`${API_BASE}/project-history/${encodeURIComponent(projectId)}/snapshots/${encodeURIComponent(snapshotId)}/restore`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expected_state_hash: expectedStateHash }),
  });
}

export function listProjectAudit(projectId: string, limit = 50): Promise<{ project_id: string; events: ProjectAuditEvent[] }> {
  return projectHistoryJson<{ project_id: string; events: ProjectAuditEvent[] }>(`${API_BASE}/project-history/${encodeURIComponent(projectId)}/audit?limit=${limit}`, { cache: "no-store" });
}

export function fetchProjectCosts(projectId: string): Promise<ProjectCostResponse> {
  return projectHistoryJson<ProjectCostResponse>(`${API_BASE}/project-history/${encodeURIComponent(projectId)}/costs`, { cache: "no-store" });
}

export type SyncDirection = "source_to_target" | "target_to_source" | "bidirectional";
export type SyncResolution = "source_to_target" | "target_to_source" | "skip";
export type SyncRecordStatus = "identical" | "source_only" | "target_only" | "source_changed" | "target_changed" | "conflict" | "missing";

export interface SyncMapping {
  id: string;
  project_id: string;
  name: string;
  source_root: string;
  target_root: string;
  direction: SyncDirection;
  include_globs: string[];
  exclude_globs: string[];
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface SyncFingerprint {
  size: number;
  mtime_ns: number;
  sha256: string;
}

export interface SyncScanRecord {
  relative_path: string;
  source: SyncFingerprint | null;
  target: SyncFingerprint | null;
  status: SyncRecordStatus;
  recommended: SyncResolution | null;
}

export interface SyncScan {
  version: number;
  scan_id: string;
  mapping_id: string;
  created_at: string;
  source_root: string;
  target_root: string;
  direction: SyncDirection;
  counts: Record<string, number>;
  records: SyncScanRecord[];
  delete_policy: "never";
}

async function syncJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { ...init, credentials: "include" });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(payload.detail || `Sync request failed (HTTP ${response.status})`);
  }
  return response.json();
}

export function listSyncMappings(projectId: string): Promise<{ project_id: string; mappings: SyncMapping[]; delete_policy: "never" }> {
  return syncJson(`${API_BASE}/sync/${encodeURIComponent(projectId)}/mappings`, { cache: "no-store" });
}

export function createSyncMapping(
  projectId: string,
  input: Pick<SyncMapping, "name" | "source_root" | "target_root" | "direction"> & Partial<Pick<SyncMapping, "include_globs" | "exclude_globs" | "enabled">>,
): Promise<SyncMapping> {
  return syncJson<SyncMapping>(`${API_BASE}/sync/${encodeURIComponent(projectId)}/mappings`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export function updateSyncMapping(projectId: string, mappingId: string, input: Partial<Pick<SyncMapping, "name" | "direction" | "include_globs" | "exclude_globs" | "enabled">>): Promise<SyncMapping> {
  return syncJson<SyncMapping>(`${API_BASE}/sync/${encodeURIComponent(projectId)}/mappings/${encodeURIComponent(mappingId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export function deleteSyncMapping(projectId: string, mappingId: string): Promise<{ status: string; mapping_id: string; files_deleted: number }> {
  return syncJson(`${API_BASE}/sync/${encodeURIComponent(projectId)}/mappings/${encodeURIComponent(mappingId)}`, { method: "DELETE" });
}

export function scanSyncMapping(projectId: string, mappingId: string): Promise<SyncScan> {
  return syncJson<SyncScan>(`${API_BASE}/sync/${encodeURIComponent(projectId)}/mappings/${encodeURIComponent(mappingId)}/scan`, { method: "POST" });
}

export function getSyncScan(projectId: string, mappingId: string, scanId: string): Promise<SyncScan> {
  return syncJson<SyncScan>(`${API_BASE}/sync/${encodeURIComponent(projectId)}/mappings/${encodeURIComponent(mappingId)}/scans/${encodeURIComponent(scanId)}`, { cache: "no-store" });
}

export function applySyncMapping(
  projectId: string,
  mappingId: string,
  scanId: string,
  resolutions: Array<{ relative_path: string; resolution: SyncResolution }>,
): Promise<{ mapping_id: string; scan_id: string; applied: Array<{ relative_path: string; resolution: SyncResolution }>; skipped: string[]; files_deleted: number; delete_policy: "never" }> {
  return syncJson(`${API_BASE}/sync/${encodeURIComponent(projectId)}/mappings/${encodeURIComponent(mappingId)}/apply`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scan_id: scanId, resolutions }),
  });
}

export interface UsageMetric {
  jobs: number;
  completed: number;
  failed: number;
  running: number;
  estimated_wall_seconds: number;
  actual_wall_seconds: number;
  estimated_compute_seconds: number;
  actual_compute_seconds: number;
  estimated_cost: number;
  actual_cost: number;
  estimated_cost_available: number;
  actual_cost_available: number;
}

export interface ProjectUsageTask {
  task_id: string;
  job_type: string;
  job_id: string;
  status: string;
  created_at?: string | null;
  updated_at?: string | null;
  model_id: string;
  modality: string;
  user: { id: string; username: string };
  scene_id?: string | null;
  scene_name: string;
  shot_id?: string | null;
  estimated_wall_seconds?: number | null;
  actual_wall_seconds?: number | null;
  estimated_compute_seconds?: number | null;
  actual_compute_seconds?: number | null;
  estimated_vram_gb?: number | null;
  actual_vram_gb?: number | null;
  estimated_cost?: number | null;
  actual_cost?: number | null;
  cost_currency?: string | null;
  output_count?: number | null;
}

export interface ProjectStorageUsage {
  files: number;
  bytes: number;
  by_extension: Array<{ extension: string; files: number; bytes: number }>;
  by_category: Array<{ category: string; files: number; bytes: number }>;
  media_content_policy: "metadata_only_stat";
}

export interface ProjectUsageResponse {
  project_id: string;
  generated_at: string;
  source: string;
  totals: UsageMetric;
  by_model: Array<UsageMetric & { id: string; label: string; modality: string }>;
  by_user: Array<UsageMetric & { id: string; label: string; username: string }>;
  by_scene: Array<UsageMetric & { id: string; label: string }>;
  by_shot: Array<UsageMetric & { id: string; label: string }>;
  tasks: ProjectUsageTask[];
  task_count: number;
  storage?: ProjectStorageUsage;
}

export function fetchProjectUsage(projectId: string, options: { taskLimit?: number; includeStorage?: boolean } = {}): Promise<ProjectUsageResponse> {
  const params = new URLSearchParams();
  if (options.taskLimit !== undefined) params.set("task_limit", String(options.taskLimit));
  if (options.includeStorage !== undefined) params.set("include_storage", String(options.includeStorage));
  const query = params.toString();
  return syncJson<ProjectUsageResponse>(`${API_BASE}/usage/${encodeURIComponent(projectId)}${query ? `?${query}` : ""}`, { cache: "no-store" });
}

export interface ProjectSyncTask {
  task_id: string;
  job_type: string;
  status: string;
  model_id?: string | null;
  scene_id?: string | null;
  shot_id?: string | null;
  progress?: number | null;
  updated_at?: string | null;
}

export interface ProjectSyncSession {
  session_id: string;
  client_id: string;
  device_name: string;
  platform: string;
  actor: { id: string; username: string };
  created_at: string;
  last_seen_at: string;
}

export interface ProjectSyncState {
  project_id: string;
  project_state_hash: string;
  task_state_hash: string;
  state_hash: string;
  generated_at: string;
  metadata_file_count: number;
  active_tasks: ProjectSyncTask[];
  recent_tasks: ProjectSyncTask[];
  sessions: ProjectSyncSession[];
}

export function getProjectSyncState(projectId: string): Promise<ProjectSyncState> {
  return syncJson<ProjectSyncState>(`${API_BASE}/project-sync/${encodeURIComponent(projectId)}/state`, { cache: "no-store" });
}

export function registerProjectSyncSession(
  projectId: string,
  input: { client_id: string; device_name: string; platform: string },
): Promise<{ session: ProjectSyncSession; state: ProjectSyncState }> {
  return syncJson(`${API_BASE}/project-sync/${encodeURIComponent(projectId)}/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export function heartbeatProjectSyncSession(projectId: string, sessionId: string): Promise<{ session: ProjectSyncSession; state: ProjectSyncState }> {
  return syncJson(`${API_BASE}/project-sync/${encodeURIComponent(projectId)}/sessions/${encodeURIComponent(sessionId)}/heartbeat`, { method: "POST" });
}

export function deleteProjectSyncSession(projectId: string, sessionId: string): Promise<{ status: string; session_id: string }> {
  return syncJson(`${API_BASE}/project-sync/${encodeURIComponent(projectId)}/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" });
}

export interface ProjectBackupSummary {
  backup_id: string;
  project_id: string;
  label: string;
  created_at: string;
  archive_bytes: number;
  file_count: number;
  media_policy: "included_as_bytes" | "metadata_only";
  task_ledger_count: number;
  state_hash?: string;
}

export interface ProjectBackupManifest {
  format: "ai-movie-studio-project-backup";
  schema_version: number;
  backup_id: string;
  source_project_id: string;
  label: string;
  created_at: string;
  actor: { id: string; username: string };
  project_state_hash: string;
  media_policy: "included_as_bytes" | "metadata_only";
  task_ledger_policy: "included" | "excluded";
  files: Array<{ path: string; archive_path: string; sha256: string; bytes: number; kind: "media" | "metadata" }>;
  task_ledger: Array<{ job_type: string; job_id: string; archive_path: string; sha256: string; bytes: number }>;
  credential_policy: string;
  restore_policy: string;
}

async function projectBackupJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { ...init, credentials: "include" });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(payload.detail || `Project backup request failed (HTTP ${response.status})`);
  }
  return response.json();
}

export function listProjectBackups(projectId: string): Promise<{ project_id: string; backups: ProjectBackupSummary[] }> {
  return projectBackupJson(`${API_BASE}/project-backups/${encodeURIComponent(projectId)}`, { cache: "no-store" });
}

export function createProjectBackup(
  projectId: string,
  input: { label?: string; include_media: boolean; include_task_ledger: boolean },
): Promise<ProjectBackupSummary> {
  return projectBackupJson<ProjectBackupSummary>(`${API_BASE}/project-backups/${encodeURIComponent(projectId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export function getProjectBackup(projectId: string, backupId: string): Promise<{ manifest: ProjectBackupManifest; summary: ProjectBackupSummary }> {
  return projectBackupJson(`${API_BASE}/project-backups/${encodeURIComponent(projectId)}/${encodeURIComponent(backupId)}`, { cache: "no-store" });
}

export function projectBackupDownloadUrl(projectId: string, backupId: string): string {
  return `${API_BASE}/project-backups/${encodeURIComponent(projectId)}/${encodeURIComponent(backupId)}/download`;
}

export async function downloadProjectBackup(projectId: string, backupId: string): Promise<Blob> {
  const response = await fetch(projectBackupDownloadUrl(projectId, backupId), { credentials: "include" });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(payload.detail || `Project backup download failed (HTTP ${response.status})`);
  }
  return response.blob();
}

export function restoreProjectBackup(
  projectId: string,
  backupId: string,
  input: { target_project_id: string; overwrite: boolean; restore_task_ledger: boolean },
): Promise<Record<string, any>> {
  return projectBackupJson<Record<string, any>>(`${API_BASE}/project-backups/${encodeURIComponent(projectId)}/${encodeURIComponent(backupId)}/restore`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}
