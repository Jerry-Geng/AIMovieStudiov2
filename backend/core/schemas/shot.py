"""
Shot Schema - Individual storyboard shots with generation recipes.

Each shot stores its full generation recipe for reproducibility,
including model, seed, prompts, references, and camera parameters.
"""

from datetime import datetime
from enum import Enum
from typing import Optional, List, Dict, Any, Literal
from pydantic import BaseModel, Field, model_validator

from core.security import redact_sensitive
from .camera import CameraParams, CameraMovement


class ShotType(str, Enum):
    WIDE = "wide"
    MEDIUM = "medium"
    CLOSE_UP = "close_up"
    EXTREME_CLOSE_UP = "extreme_close_up"
    OVER_THE_SHOULDER = "over_the_shoulder"
    ESTABLISHING = "establishing"
    SUBSEQUENT = "subsequent"
    INSERT = "insert"
    POV = "pov"
    AERIAL = "aerial"
    TWO_SHOT = "two_shot"


class ShotStatus(str, Enum):
    DRAFT = "draft"
    PLANNED = "planned"
    FRAME_GENERATED = "frame_generated"
    ANGLES_GENERATED = "angles_generated"
    VIDEO_GENERATED = "video_generated"
    AUDIO_GENERATED = "audio_generated"
    COMPLETE = "complete"
    ERROR = "error"


class RetentionLevel(str, Enum):
    """How closely the AI should follow a reference asset."""
    FULLY_PRESERVED = "fully_preserved"
    PARTIALLY_PRESERVED = "partially_preserved"
    ATTRIBUTE_TRANSFER = "attribute_transfer"
    WEAK_REFERENCE = "weak_reference"


class ShotPrimaryImagePin(BaseModel):
    version: int = Field(gt=0, strict=True)
    image_url: str


class ShotPrimaryImagePinRequest(BaseModel):
    version: Optional[int] = Field(gt=0, strict=True)


class ShotAssetRef(BaseModel):
    """Reference to an asset attached to a shot."""
    asset_id: str
    asset_type: str
    asset_name: str
    image_path: Optional[str] = None
    primary_image_pin: Optional[ShotPrimaryImagePin] = None
    retention: RetentionLevel = RetentionLevel.FULLY_PRESERVED


class GenerationRecipe(BaseModel):
    """Stored generation settings for reproducibility."""
    resolved_prompt: str = ""
    resolved_negative_prompt: Optional[str] = None
    seed: Optional[int] = None
    model_id: str = ""
    params: Dict[str, Any] = Field(default_factory=dict)
    workflow_hash: Optional[str] = None
    reference_paths: List[str] = Field(default_factory=list)
    denoise: Optional[float] = None

    @model_validator(mode="before")
    @classmethod
    def redact_credential_fields(cls, value):
        if isinstance(value, dict) and isinstance(value.get("params"), dict):
            value = dict(value)
            value["params"] = redact_sensitive(value["params"])
        return value


class Shot(BaseModel):
    """A single storyboard shot."""
    id: str
    project_id: str = Field(default="default")
    scene_id: Optional[str] = None
    name: str
    shot_type: ShotType = ShotType.MEDIUM
    status: ShotStatus = ShotStatus.DRAFT
    description: str = ""
    notes: Optional[str] = None
    script_breakdown_index: Optional[int] = Field(default=None, ge=0)
    sequence_order: int = Field(default=0)
    
    # Asset bindings
    assets: List[ShotAssetRef] = Field(default_factory=list)
    scene_asset_ids: List[str] = Field(default_factory=list)
    shot_asset_ids: List[str] = Field(default_factory=list)
    excluded_scene_asset_ids: List[str] = Field(default_factory=list)
    screenplay_assets: List[ShotAssetRef] = Field(default_factory=list)
    excluded_screenplay_asset_ids: List[str] = Field(default_factory=list)
    
    # Generated content
    frame_image_path: Optional[str] = None
    angle_images: Dict[str, str] = Field(default_factory=dict)
    video_clip_path: Optional[str] = None
    video_takes: List[Dict[str, Any]] = Field(default_factory=list, description="All generated takes; each: {id, path, seed, prompt, negative_prompt, model_id, camera_movement, created_at, selected}")
    audio_clip_path: Optional[str] = None
    last_frame_path: Optional[str] = None
    
    # Camera direction
    camera_params: Optional[CameraParams] = None
    camera_movement: Optional[CameraMovement] = None
    planned_video_duration_seconds: Optional[float] = Field(
        default=None, ge=1.0, le=30.0,
        description="Optional per-shot override for queued video generation",
    )
    
    # Generation recipe
    generation_recipe: Optional[GenerationRecipe] = None
    
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class ShotCreateRequest(BaseModel):
    project_id: str = Field(default="default")
    scene_id: Optional[str] = None
    name: str
    shot_type: ShotType = ShotType.MEDIUM
    description: str = ""
    notes: Optional[str] = None
    script_breakdown_index: Optional[int] = Field(default=None, ge=0, description="Scene-local source index for an imported screenplay shot")
    camera_movement: Optional[CameraMovement] = None
    planned_video_duration_seconds: Optional[float] = Field(
        default=None, ge=1.0, le=30.0,
        description="Optional per-shot override for queued video generation",
    )
    assets: List[ShotAssetRef] = Field(default_factory=list)
    hidden: bool = Field(default=False, description="Hidden from storyboard (scratch/freestyle shots)")


TargetedEditScope = Literal["full_frame", "character", "expression", "wardrobe", "region"]


class ShotFrameGenerateRequest(BaseModel):
    """Request to generate a storyboard frame for a shot."""
    shot_id: str
    prompt: str
    negative_prompt: Optional[str] = None
    model_id: str = Field(default="qwen_image")
    width: int = Field(default=1024)
    height: int = Field(default=1024)
    seed: Optional[int] = None
    denoise: Optional[float] = None
    cfg: Optional[float] = None
    steps: Optional[int] = None
    reference_image_paths: List[str] = Field(default_factory=list)
    composition_preset: Optional[str] = None
    horizontal_angle: Optional[int] = None
    vertical_angle: Optional[int] = None
    zoom: Optional[float] = None
    prompt_override: Optional[str] = None
    extra_params: Dict[str, Any] = Field(default_factory=dict, description="Model-specific extra params (e.g. loras, cfg, steps)")
    edit_scope: Optional[TargetedEditScope] = Field(default=None, description="Optional targeted edit scope; keeps the source frame and selected subject/region in the recipe")
    target_asset_id: Optional[str] = Field(default=None, max_length=128)
    target_asset_name: Optional[str] = Field(default=None, max_length=200)
    edit_region: Optional[Dict[str, float]] = Field(default=None, description="Normalized x/y/width/height region for a local edit")
    source_frame_path: Optional[str] = Field(default=None, max_length=2048)
    source_frame_version: Optional[int] = Field(default=None, ge=1)


class TargetedEditRequest(BaseModel):
    """Edit the current frame while recording exactly what was targeted."""
    project_id: str = Field(default="default")
    shot_id: str
    prompt: str = Field(min_length=1, max_length=4000)
    model_id: str = Field(default="qwen_image_edit")
    negative_prompt: Optional[str] = Field(default=None, max_length=2000)
    edit_scope: TargetedEditScope = "full_frame"
    target_asset_id: Optional[str] = Field(default=None, max_length=128)
    target_asset_name: Optional[str] = Field(default=None, max_length=200)
    edit_region: Optional[Dict[str, float]] = None
    source_frame_path: Optional[str] = Field(default=None, max_length=2048)
    source_frame_version: Optional[int] = Field(default=None, ge=1)
    width: Optional[int] = Field(default=None, ge=256, le=4096)
    height: Optional[int] = Field(default=None, ge=256, le=4096)
    seed: Optional[int] = Field(default=None, ge=0)
    denoise: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    cfg: Optional[float] = None
    steps: Optional[int] = Field(default=None, ge=1, le=200)
    reference_image_paths: List[str] = Field(default_factory=list)
    extra_params: Dict[str, Any] = Field(default_factory=dict)


class ShotVariationRequest(BaseModel):
    """Request to generate a variation of an existing shot frame."""
    project_id: str = Field(default="default")
    source_shot_id: str
    scene_id: Optional[str] = None
    name: str
    prompt: str
    negative_prompt: Optional[str] = None
    model_id: str = Field(default="qwen_image_edit")
    width: Optional[int] = Field(default=None, ge=256, le=4096)
    height: Optional[int] = Field(default=None, ge=256, le=4096)
    seed: Optional[int] = Field(default=None, ge=0)
    denoise: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    reference_image_paths: Optional[List[str]] = None
    extra_params: Dict[str, Any] = Field(default_factory=dict)
    shot_type: ShotType = ShotType.MEDIUM


class ShotVideoGenerateRequest(BaseModel):
    """Request to generate a video clip (take) for a shot.

    Reference slots are all optional and model-aware:
    - first_frame_path / last_frame_path: storyboard frames (same-scene shots)
    - reference_image_paths: additional subject/scene/style lock images (r2v)
    - reference_video_path: motion/camera lock video (r2v)
    - reference_audio_path: voice lock audio (r2v/ia2v, e.g. MiniMax H3 or LTX IA2V)
    """
    project_id: str = Field(default="default")
    shot_id: str
    prompt: str
    negative_prompt: Optional[str] = None
    model_id: str = Field(default="fal_seedance_2_5")
    mode: str = Field(default="t2v", description="t2v | i2v | r2v | ia2v")
    duration_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    resolution: str = Field(default="native", pattern="^(native|fast)$", description="Output tier: native or fast draft")
    seed: Optional[int] = None
    first_frame_path: Optional[str] = Field(None, description="Storyboard frame (start) — same-scene shot frame_image_path")
    last_frame_path: Optional[str] = Field(None, description="Storyboard frame (end) — same-scene shot frame_image_path")
    reference_image_paths: List[str] = Field(default_factory=list)
    reference_video_path: Optional[str] = Field(None, description="Same-scene shot video_clip_path for motion lock")
    reference_audio_path: Optional[str] = Field(None, description="Project audio library file for voice lock / IA2V lip-sync")
    camera_movement: Optional[Dict[str, Any]] = Field(None, description="Camera movement preset + intensity")
    aspect_ratio: str = Field(default="16:9")
    soundscape: Optional[str] = Field(None, description="Ambient/non-diegetic sound description for models with joint audio (e.g. H3)")
    music: Optional[str] = Field(None, description="Non-diegetic music description for models with joint audio")
    prompt_override: Optional[str] = Field(None, description="Manual override of the auto-compiled prompt")
    source_draft_take_id: Optional[str] = Field(default=None, description="Approved draft whose generation settings are reused")
    skip_continuity: bool = Field(default=False, description="If True, do not auto-inject previous shot's last frame as first frame")
    extra_params: Dict[str, Any] = Field(default_factory=dict, description="Model-specific extra params (e.g. enhance_prompt for LTX IA2V)")


class LongTakeRequest(BaseModel):
    """Request to generate a long take via keyframe interpolation.

    Multiple keyframes are interpolated pairwise using FLF2V,
    then stitched together with ffmpeg into a single continuous video.

    Each keyframe can be defined by an image, a prompt, or both:
    - Image only: FLF2V interpolates between the images
    - Prompt only: An image is generated via T2I from the prompt, then FLF2V
    - Both: FLF2V uses the image, prompt enriches the segment description

    Per-keyframe prompts follow the MiniMax H3 Director Chain pattern:
    - `prompt` is the global prompt (scene context, overall action)
    - `keyframe_prompts[i]` describes what happens *by* keyframe i
    - Segment between KF[i] and KF[i+1] uses: global_prompt + keyframe_prompts[i+1]
    """
    project_id: str = Field(default="default")
    shot_id: str
    prompt: str = Field(..., description="Global prompt: scene context + overall action, prepended to every segment")
    negative_prompt: Optional[str] = None
    model_id: str = Field(default="ltx_video_2_3", description="Must support first+last frame (FLF2V)")
    keyframe_paths: List[str] = Field(default_factory=list, description="Ordered keyframe image paths. Use empty string for prompt-only keyframes.")
    keyframe_prompts: List[str] = Field(default_factory=list, description="Per-keyframe action prompts. keyframe_prompts[i] describes what happens by keyframe i.")
    segment_duration: float = Field(default=5.0, ge=1.0, description="Duration per segment in seconds. Capped by model's max duration.")
    seed: Optional[int] = None
    aspect_ratio: str = Field(default="16:9")
    camera_movement: Optional[Dict[str, Any]] = Field(None, description="Camera movement preset applied to each segment")
    extra_params: Dict[str, Any] = Field(default_factory=dict, description="Model-specific extra params (e.g. steps, cfg)")
    skip_continuity: bool = Field(default=False)
    reference_image_paths: List[str] = Field(default_factory=list, description="Additional reference images (subject/scene/style lock) passed to every segment")

    @model_validator(mode="after")
    def validate_keyframes(self):
        """Ensure at least 2 keyframes total, each with either an image or prompt."""
        n_paths = len(self.keyframe_paths)
        n_prompts = len(self.keyframe_prompts)
        n_keyframes = max(n_paths, n_prompts)
        if n_keyframes < 2:
            raise ValueError("At least 2 keyframes are required (image or prompt)")
        for i in range(n_keyframes):
            has_image = i < n_paths and self.keyframe_paths[i]
            has_prompt = i < n_prompts and self.keyframe_prompts[i]
            if not has_image and not has_prompt:
                raise ValueError(f"Keyframe {i} has neither an image nor a prompt")
        return self


class ShotResponse(BaseModel):
    id: str
    project_id: str
    scene_id: Optional[str] = None
    name: str
    shot_type: ShotType
    status: ShotStatus
    description: str
    notes: Optional[str] = None
    sequence_order: int
    assets: List[ShotAssetRef] = Field(default_factory=list)
    scene_asset_ids: List[str] = Field(default_factory=list)
    shot_asset_ids: List[str] = Field(default_factory=list)
    excluded_scene_asset_ids: List[str] = Field(default_factory=list)
    screenplay_assets: List[ShotAssetRef] = Field(default_factory=list)
    excluded_screenplay_asset_ids: List[str] = Field(default_factory=list)
    frame_image_path: Optional[str] = None
    angle_images: Dict[str, str] = Field(default_factory=dict)
    video_clip_path: Optional[str] = None
    video_takes: List[Dict[str, Any]] = Field(default_factory=list)
    audio_clip_path: Optional[str] = None
    last_frame_path: Optional[str] = None
    camera_params: Optional[CameraParams] = None
    camera_movement: Optional[CameraMovement] = None
    generation_recipe: Optional[GenerationRecipe] = None
    created_at: datetime
    updated_at: datetime
