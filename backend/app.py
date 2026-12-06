"""
AI Movie Studio 2 - FastAPI Application

Main web server for the AI Movie Studio 2 backend.
Provides REST API endpoints for asset management, generation, rendering, and export.

Usage:
    uvicorn app:app --reload --port 8001

    Or via main.py:
    python main.py serve
"""

from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from dotenv import load_dotenv
from core.auth_middleware import AuthMiddleware
from core.audit_middleware import AuditMiddleware
from core.resource_limits import ResourceGuardMiddleware, build_resource_status

load_dotenv()

VAULT_DIR = Path(__file__).parent / "assets"
VAULT_DIR.mkdir(parents=True, exist_ok=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("[*] AI Movie Studio 2 - Starting up...")
    print(f"    Time: {datetime.utcnow().isoformat()}")
    print(f"    Vault: {VAULT_DIR}")
    from api.routes_queues import resume_saved_scene_queues, shutdown_scene_queue_workers
    from api.routes_timeline import resume_saved_timeline_renders, shutdown_timeline_renders
    try:
        await resume_saved_scene_queues()
        await resume_saved_timeline_renders()
        yield
    finally:
        print("[*] AI Movie Studio 2 - Shutting down...")
        await shutdown_timeline_renders()
        await shutdown_scene_queue_workers()
        # Close shared driver HTTP sessions so pooled connections don't leak warnings
        from core.drivers import close_cached_drivers
        await close_cached_drivers()


app = FastAPI(
    title="AI Movie Studio 2",
    description="Professional AI Filmmaking Workstation API",
    version="2.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)
app.add_middleware(AuthMiddleware)
app.add_middleware(AuditMiddleware)
app.add_middleware(ResourceGuardMiddleware)

# Serve static asset files (images, videos, audio)
app.mount("/assets", StaticFiles(directory=str(VAULT_DIR)), name="assets")


@app.get("/health", tags=["System"])
async def health_check():
    return {
        "status": "healthy",
        "service": "AI Movie Studio 2",
        "version": "2.0.0",
        "timestamp": datetime.utcnow().isoformat(),
    }


@app.get("/api/resource-status", tags=["System"])
async def resource_status_check():
    """Return non-media resource headroom for the local operator UI."""
    return build_resource_status()


@app.get("/", tags=["System"])
async def root():
    return {
        "message": "Welcome to AI Movie Studio 2 API",
        "docs": "/docs",
        "health": "/health",
    }


# API Routers
from api.routes_assets import router as assets_router
from api.routes_scenes import router as scenes_router
from api.routes_shots import router as shots_router
from api.routes_view_variants import router as view_variants_router
from api.routes_generate import router as generate_router
from api.routes_render import router as render_router
from api.routes_audio import router as audio_router
from api.routes_timeline import router as timeline_router
from api.routes_subtitles import router as subtitles_router
from api.routes_timeline_suggestions import router as timeline_suggestions_router
from api.routes_export import router as export_router
from api.routes_projects import router as projects_router
from api.routes_settings import router as settings_router, load_api_keys_into_env
from api.routes_screenplay import router as screenplay_router
from api.routes_previs import router as previs_router
from api.routes_canvas import router as canvas_router
from api.routes_queues import router as queues_router
from api.routes_director import router as director_router
from api.routes_director_skill import router as director_skill_router
from api.routes_storyboards import router as storyboards_router
from api.routes_shot_groups import router as shot_groups_router
from api.routes_shot_rows import router as shot_rows_router
from api.routes_reference_packages import router as reference_packages_router
from api.routes_continuity import router as continuity_router
from api.routes_world_cards import router as world_cards_router
from api.routes_design_sheets import router as design_sheets_router
from api.routes_shot_continuity import router as shot_continuity_router
from api.routes_video_reviews import router as video_reviews_router
from api.routes_video_edits import router as video_edits_router
from api.routes_frame_cleanup import router as frame_cleanup_router
from api.routes_delivery_presets import router as delivery_presets_router
from api.routes_model_catalog import router as model_catalog_router
from api.routes_driver_config import router as driver_config_router
from api.routes_workflow_templates import router as workflow_templates_router
from api.routes_director_templates import router as director_templates_router
from api.routes_auth import router as auth_router
from api.routes_comments import router as comments_router
from api.routes_project_history import router as project_history_router
from api.routes_sync import router as sync_router
from api.routes_usage import router as usage_router
from api.routes_project_sync import router as project_sync_router
from api.routes_project_backups import router as project_backups_router
from api.routes_tasks import router as tasks_router
from api.routes_discovery import router as discovery_router
from api.routes_source_text import router as source_text_router
from api.routes_creation import router as creation_router

# Load saved API keys into env before drivers are initialized
load_api_keys_into_env()

app.include_router(projects_router, prefix="/api/projects", tags=["Projects"])
app.include_router(assets_router, prefix="/api/assets", tags=["Assets"])
app.include_router(scenes_router, prefix="/api/scenes", tags=["Scenes"])
app.include_router(shots_router, prefix="/api/shots", tags=["Shots"])
app.include_router(view_variants_router, prefix="/api/view-variants", tags=["View Variants"])
app.include_router(generate_router, prefix="/api/generate", tags=["Generate"])
app.include_router(render_router, prefix="/api/render", tags=["Render"])
app.include_router(audio_router, prefix="/api/audio", tags=["Audio"])
app.include_router(timeline_router, prefix="/api/timeline", tags=["Timeline"])
app.include_router(subtitles_router, prefix="/api/subtitles", tags=["Subtitles"])
app.include_router(timeline_suggestions_router, prefix="/api/timeline-suggestions", tags=["Timeline Suggestions"])
app.include_router(export_router, prefix="/api/export", tags=["Export"])
app.include_router(settings_router, prefix="/api/settings", tags=["Settings"])
app.include_router(screenplay_router, prefix="/api/screenplay", tags=["Screenplay"])
app.include_router(previs_router, prefix="/api/previs", tags=["Previs"])
app.include_router(canvas_router, prefix="/api/canvas", tags=["Canvas"])
app.include_router(queues_router, prefix="/api/queues", tags=["Queues"])
app.include_router(director_router, prefix="/api/director", tags=["Director"])
app.include_router(director_skill_router, prefix="/api/director-skill", tags=["Director Skill"])
app.include_router(storyboards_router, prefix="/api/storyboards", tags=["Storyboards"])
app.include_router(shot_groups_router, prefix="/api/shot-groups", tags=["Shot Groups"])
app.include_router(shot_rows_router, prefix="/api/shot-rows", tags=["Shot Rows"])
app.include_router(reference_packages_router, prefix="/api/reference-packages", tags=["Reference Packages"])
app.include_router(continuity_router, prefix="/api/continuity-checks", tags=["Continuity Checks"])
app.include_router(world_cards_router, prefix="/api/world-cards", tags=["World Cards"])
app.include_router(design_sheets_router, prefix="/api/design-sheets", tags=["Design Sheets"])
app.include_router(shot_continuity_router, prefix="/api/shot-continuity", tags=["Shot Continuity"])
app.include_router(video_reviews_router, prefix="/api/video-reviews", tags=["Video Reviews"])
app.include_router(video_edits_router, prefix="/api/video-edits", tags=["Video Edits"])
app.include_router(frame_cleanup_router, prefix="/api/frame-cleanup", tags=["Frame Cleanup"])
app.include_router(delivery_presets_router, prefix="/api/delivery-presets", tags=["Delivery Presets"])
app.include_router(model_catalog_router, prefix="/api/model-catalog", tags=["Model Catalog"])
app.include_router(driver_config_router, prefix="/api/driver-config", tags=["Driver Config"])
app.include_router(workflow_templates_router, prefix="/api/settings", tags=["Workflow Templates"])
app.include_router(director_templates_router, prefix="/api/director-templates", tags=["Director Templates"])
app.include_router(auth_router, prefix="/api", tags=["Auth"])
app.include_router(comments_router, prefix="/api/comments", tags=["Comments"])
app.include_router(project_history_router, prefix="/api/project-history", tags=["Project History"])
app.include_router(sync_router, prefix="/api/sync", tags=["Sync"])
app.include_router(usage_router, prefix="/api/usage", tags=["Usage"])
app.include_router(project_sync_router, prefix="/api/project-sync", tags=["Project Sync"])
app.include_router(project_backups_router, prefix="/api/project-backups", tags=["Project Backups"])
app.include_router(tasks_router, prefix="/api/tasks", tags=["Tasks"])
app.include_router(discovery_router, prefix="/api/discovery", tags=["Discovery"])
app.include_router(source_text_router, prefix="/api/source-text", tags=["Source Text"])
app.include_router(creation_router, prefix="/api/creation", tags=["Creation"])
