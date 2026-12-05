#!/usr/bin/env python3
"""Check the stable API surface used by the production workbench.

This is intentionally a schema-only check.  It imports the application and
does not start a server, read project media, or call a generation provider.
"""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from app import app  # noqa: E402


REQUIRED_PATHS = {
    "/health",
    "/api/projects/",
    "/api/assets/{project_id}",
    "/api/scenes/{project_id}",
    "/api/shots/{project_id}",
    "/api/timeline/{project_id}",
    "/api/screenplay/import",
    "/api/generate/image",
    "/api/render/video",
    "/api/export/{project_id}/edl",
    "/api/export/{project_id}/xml",
    "/api/project-history/{project_id}/snapshots",
    "/api/project-history/{project_id}/audit",
    "/api/project-sync/{project_id}/state",
    "/api/project-backups/{project_id}",
    "/api/usage/{project_id}",
    "/api/settings/templates",
    "/api/resource-status",
    "/api/tasks/{project_id}",
    "/api/discovery/{project_id}",
}


REQUIRED_METHODS = {
    "/health": {"get"},
    "/api/projects/": {"get", "post"},
    "/api/project-history/{project_id}/snapshots": {"get", "post"},
    "/api/project-history/{project_id}/audit": {"get"},
    "/api/project-sync/{project_id}/state": {"get"},
    "/api/project-backups/{project_id}": {"get", "post"},
    "/api/usage/{project_id}": {"get"},
    "/api/settings/templates": {"get"},
    "/api/resource-status": {"get"},
    "/api/tasks/{project_id}": {"get"},
    "/api/discovery/{project_id}": {"get"},
}


def main() -> int:
    schema = app.openapi()
    paths = schema.get("paths", {})
    missing = sorted(REQUIRED_PATHS - set(paths))
    if missing:
        print("OpenAPI contract failed: missing paths", file=sys.stderr)
        for path in missing:
            print(f"  - {path}", file=sys.stderr)
        return 1

    method_errors: list[str] = []
    for path, expected in REQUIRED_METHODS.items():
        actual = {method.lower() for method in paths[path]}
        absent = sorted(expected - actual)
        if absent:
            method_errors.append(f"{path}: missing {', '.join(absent)}")
    if method_errors:
        print("OpenAPI contract failed: missing methods", file=sys.stderr)
        for error in method_errors:
            print(f"  - {error}", file=sys.stderr)
        return 1

    info = schema.get("info", {})
    print(
        "OpenAPI contract OK: "
        f"version={info.get('version', 'unknown')} "
        f"paths={len(paths)} required={len(REQUIRED_PATHS)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
