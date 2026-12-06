"""``GET /api/settings`` (docs 05 3.14): what the settings screen shows.

Only the listed values leave the server (05 2.5): the Claude status, the MCP
connection snippets, ``TZ``, ``WATCH_MODE``, ``ALLOWED_HOSTS`` and the four
host-side display paths. Nothing here changes a setting.
"""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter

from backend.api.deps import Ctx
from backend.app_context import AppContext

router = APIRouter(prefix="/api/settings", tags=["settings"])

MCP_HTTP_PATH: Final = "/mcp"
ORIGIN_PLACEHOLDER: Final = "{origin}"
"""The screen replaces it with ``window.location.origin`` (docs 04 5.5)."""
CONTAINER_NAME: Final = "lab-second-brain"
STDIO_MODULE: Final = "backend.mcp_server.server"

MCP_SNIPPETS: Final = (
    {
        "id": "claude_code_http",
        "language": "console",
        "text": (
            f"claude mcp add --transport http {CONTAINER_NAME} "
            f"{ORIGIN_PLACEHOLDER}{MCP_HTTP_PATH}"
        ),
    },
    {
        "id": "claude_code_stdio",
        "language": "console",
        "text": (
            f"claude mcp add {CONTAINER_NAME}-stdio -- docker exec -i "
            f"{CONTAINER_NAME} python -m {STDIO_MODULE}"
        ),
    },
    {
        "id": "claude_desktop_json",
        "language": "json",
        "text": (
            f'{{"mcpServers": {{"{CONTAINER_NAME}": {{\n'
            '  "command": "/usr/local/bin/docker",\n'
            f'  "args": ["exec", "-i", "{CONTAINER_NAME}", "python", "-m", '
            f'"{STDIO_MODULE}"]}}}}}}'
        ),
    },
)


def settings_payload(ctx: AppContext) -> dict[str, object]:
    settings = ctx.settings
    host = settings.host_paths
    return {
        "claude": ctx.claude.status().model_dump(mode="json"),
        "mcp": {
            "http_path": MCP_HTTP_PATH,
            "snippets": [dict(snippet) for snippet in MCP_SNIPPETS],
        },
        "env": {
            "tz": settings.timezone,
            "watch_mode": settings.watch_mode,
            "allowed_hosts": list(settings.allowed_hosts),
        },
        "paths": {
            "vault": host.vault,
            "raw": host.raw,
            "ppt_watch": host.ppt_watch,
            "user_profiles": host.user_profiles,
        },
    }


@router.get("")
def get_settings(ctx: Ctx) -> dict[str, object]:
    """Answers in every vault state (docs 05 1.7)."""
    return settings_payload(ctx)
