"""The ``/api`` route list the frontend tests share (``data/api/routes.json``).

The frontend is tested against mocks. Its request mock (``frontend/src/test/api.ts``)
and a static check of ``frontend/src/api/*.ts`` compare every path and method the
frontend calls with this list, so the list has to match the app. This test fails when
it does not; regenerate the file from the repository root with::

    PYTHONPATH=. .venv/bin/python -m backend.tests.test_api_route_list
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Final

from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts

from backend.settings import Settings, build_settings
from backend.tests.conftest import app_environ

ROUTES_FILE: Final = Path(__file__).parent / "data" / "api" / "routes.json"
REGENERATE_COMMAND: Final = (
    "PYTHONPATH=. .venv/bin/python -m backend.tests.test_api_route_list"
)
API_PREFIX: Final = "/api/"

Route = dict[str, str]


def app_route_list(app: FastAPI) -> list[Route]:
    """Sorted ``{method, path}`` of every declared ``/api`` route, included routers too.

    Only FastAPI routes count: the ``/api/{rest:path}`` 404 fallback of
    ``install_frontend_routes`` is a plain Starlette route and is left out. Path
    parameters stay as the backend declares them (``/api/jobs/{job_id}``).
    """
    found: set[tuple[str, str]] = set()
    for context in iter_route_contexts(app.routes):
        path = context.path or ""
        if not isinstance(context.original_route, APIRoute):
            continue
        if not path.startswith(API_PREFIX):
            continue
        for method in context.methods or ():
            found.add((path, method))
    return [{"method": method, "path": path} for path, method in sorted(found)]


def render_route_list(routes: list[Route]) -> str:
    return json.dumps(routes, indent=2) + "\n"


def _build_app(settings: Settings) -> FastAPI:
    from backend.main import create_app

    return create_app(settings)


def test_route_list_file_matches_app_routes(app_settings: Settings) -> None:
    expected = render_route_list(app_route_list(_build_app(app_settings)))
    current = ROUTES_FILE.read_text(encoding="utf-8") if ROUTES_FILE.exists() else ""

    assert current == expected, (
        f"{ROUTES_FILE} does not match the app's /api routes. The frontend tests "
        f"check their requests against it. Regenerate it from the repository root "
        f"with: {REGENERATE_COMMAND}"
    )


def test_route_list_without_fallback_and_parameters_as_declared(
    app_settings: Settings,
) -> None:
    routes = app_route_list(_build_app(app_settings))
    paths = {route["path"] for route in routes}

    assert "/api/{rest:path}" not in paths
    assert {"method": "GET", "path": "/api/jobs/{job_id}"} in routes
    assert all(route["path"].startswith(API_PREFIX) for route in routes)
    assert routes == sorted(routes, key=lambda route: (route["path"], route["method"]))


def regenerate() -> None:
    """Write ROUTES_FILE from an app built over temporary folders (no lifespan runs)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        folders = [root / name for name in ("vault", "state", "user_profiles")]
        for folder in folders:
            folder.mkdir()
        settings = build_settings(app_environ(*folders))
        routes = app_route_list(_build_app(settings))
    ROUTES_FILE.parent.mkdir(parents=True, exist_ok=True)
    ROUTES_FILE.write_text(render_route_list(routes), encoding="utf-8")
    sys.stdout.write(f"wrote {len(routes)} routes to {ROUTES_FILE}\n")


if __name__ == "__main__":
    regenerate()
