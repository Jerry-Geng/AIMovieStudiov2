"""Restore approved draft settings for native-resolution video generation."""

from core.schemas.shot import ShotVideoGenerateRequest


def restore_draft_request(request: ShotVideoGenerateRequest, shot: dict) -> ShotVideoGenerateRequest:
    if not request.source_draft_take_id:
        return request
    draft = next(
        (take for take in shot.get("video_takes", []) if take.get("id") == request.source_draft_take_id),
        None,
    )
    if not draft or draft.get("resolution") != "fast" or not draft.get("approved_for_final"):
        raise ValueError("The source draft must be approved before native rendering")
    if request.resolution != "native" or draft.get("model_id") != request.model_id:
        raise ValueError("Use the approved draft's model and native resolution to promote it")

    saved = draft.get("generation_request")
    if isinstance(saved, dict):
        data = dict(saved)
    else:
        # Older takes only recorded these fields. Keep request defaults for the rest.
        data = request.model_dump(mode="json")
        for field in ("seed", "prompt", "negative_prompt", "camera_movement", "mode", "reference_image_paths"):
            if field in draft:
                data[field] = draft[field]
    data.update(
        project_id=request.project_id,
        shot_id=request.shot_id,
        model_id=request.model_id,
        resolution="native",
        source_draft_take_id=draft["id"],
    )
    if isinstance(saved, dict):
        # Resolved inputs already include scene context and references.
        data["skip_continuity"] = True
        data["prompt_override"] = data.get("prompt")
    return ShotVideoGenerateRequest.model_validate(data)
