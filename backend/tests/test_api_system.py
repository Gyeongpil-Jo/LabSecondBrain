"""The assembled app: system, settings and guardrail routes, deps, lifespan."""

from __future__ import annotations

import contextlib
import copy
import logging
import logging.config
import os
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import pytest
import uvicorn.config
from fastapi import APIRouter, Depends, FastAPI

from backend.api.deps import (
    ActiveProfile,
    Page,
    RequestModel,
    WriteSource,
    paged,
    parse_if_match,
    require_index_ready,
    write_source,
)
from backend.api.errors import ApiError
from backend.app_context import NOTIFICATIONS, ToolCapabilities
from backend.core.claude_client import ApiKeyMaskingFilter
from backend.core.guardrails import WriteOrigin
from backend.main import create_app
from backend.settings import Settings, build_settings
from backend.tests.conftest import (
    BUILTIN_PROFILE_ID,
    CLONE_PROFILE_ID,
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    api_routes,
    app_environ,
    clone_builtin_profile,
    open_api_client,
)

SENTINEL_KEY = "sk-ant-test-SENTINEL"
SHA = "a" * 64
FIXED_TOOLS = ToolCapabilities(
    knap=True, clip_bridge=False, ppt_render=False, reasons={"ppt_render": "x"}
)
PROBE_SOURCE = WriteSource(WriteOrigin.HUMAN_TRIGGERED, "api:probe.run")


def _code(response: object) -> str:
    return response.json()["error"]["code"]  # type: ignore[attr-defined]


def _fixed_probe(_: object) -> ToolCapabilities:
    return FIXED_TOOLS


@dataclass
class _Notifications:
    count: int

    def open_count(self) -> int:
        return self.count


class _ProbeBody(RequestModel):
    note: str


def _install_probe_routes(app: FastAPI) -> None:
    router = APIRouter(prefix="/api/probe")

    @router.get("/active")
    def active(profile: ActiveProfile) -> dict[str, str]:
        return {"id": profile.id}

    @router.post("/write")
    def write(
        body: _ProbeBody,
        source: Annotated[
            WriteSource,
            Depends(write_source(PROBE_SOURCE.origin, PROBE_SOURCE.origin_detail)),
        ],
    ) -> dict[str, str]:
        return {"origin": source.origin.value, "detail": source.origin_detail}

    app.include_router(router)


def _settings(tmp_path: Path, **overrides: str) -> Settings:
    vault, state, profiles = (tmp_path / n for n in ("vault", "state", "profiles"))
    for folder in (vault, state, profiles):
        folder.mkdir(exist_ok=True)
    return build_settings(app_environ(vault, state, profiles, **overrides))


@pytest.fixture
def foreign_client(tmp_path: Path) -> Iterator[ApiTestClient]:
    """The app over a folder that is not a vault yet (adoption required)."""
    settings = _settings(tmp_path)
    (settings.vault_path / "Existing.md").write_text("# mine\n", encoding="utf-8")
    app = create_app(settings, route_installers=[_install_probe_routes])
    with open_api_client(app) as client:
        yield client


# --- system (docs 05 3.1) -----------------------------------------------------------


def test_health_is_ok(api_client: ApiTestClient) -> None:
    response = api_client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_status_has_vault_fields_and_app_fields(api_client: ApiTestClient) -> None:
    body = api_client.get("/api/status").json()

    assert body["vault"] == "initialized"
    assert body["index"] == "ready"
    assert body["git"] == "ok"
    assert body["active_profile"] == BUILTIN_PROFILE_ID
    assert body["claude"]["enabled"] is False
    assert body["claude"]["reason"] == "no_api_key"
    assert body["workers"] == []
    assert body["open_notifications"] == 0


def test_capabilities_report_tools_roots_and_limits(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path), tool_probe=_fixed_probe)
    with open_api_client(app) as client:
        body = client.get("/api/capabilities").json()

    assert body["dev"] is False
    assert isinstance(body["version"], str)
    assert body["tools"] == {
        "knap": True,
        "clip_bridge": False,
        "ppt_render": False,
        "reasons": {"ppt_render": "x"},
    }
    assert body["roots"]["raw"]["mounted"] is True
    assert body["roots"]["raw"]["host_display"].endswith("sample_raw_data")
    assert body["roots"]["ppt_watch"]["mounted"] is True
    assert body["limits"] == {
        "max_note_bytes": 5242880,
        "max_attachment_bytes": 20971520,
        "batch_max_rows": 2000,
        "batch_max_bytes": 5 * 1024 * 1024,
        "question_max_chars": 4000,
    }


def test_capabilities_unmounted_root_is_not_mounted(tmp_path: Path) -> None:
    settings = _settings(tmp_path, RAW_DATA_PATH=str(tmp_path / "no-raw"))
    app = create_app(settings, tool_probe=_fixed_probe)
    with open_api_client(app) as client:
        body = client.get("/api/capabilities").json()

    assert body["roots"]["raw"]["mounted"] is False


def test_adoption_preview_of_initialized_vault_is_409(
    api_client: ApiTestClient,
) -> None:
    response = api_client.get("/api/vault/adoption")

    assert response.status_code == 409
    assert _code(response) == "vault_not_adoptable"


def test_adoption_preview_lists_counts_and_profiles(
    foreign_client: ApiTestClient,
) -> None:
    clone_builtin_profile(foreign_client.ctx.registry)

    response = foreign_client.get("/api/vault/adoption")

    assert response.status_code == 200
    body = response.json()
    assert body["preview"]["md_count"] == 1
    ids = [item["id"] for item in body["profiles"]]
    assert ids == [BUILTIN_PROFILE_ID, CLONE_PROFILE_ID]
    first, clone = body["profiles"]
    assert first["source"] == "builtin"
    assert first["valid"] is True
    assert first["active"] is False
    assert first["editable"] is False
    assert first["trust"] == "not_required"
    assert clone["source"] == "user"
    assert clone["valid"] is True
    assert clone["active"] is False
    assert clone["editable"] is True


def test_adopt_unknown_profile_is_404_and_writes_nothing(
    foreign_client: ApiTestClient,
) -> None:
    response = foreign_client.post(
        "/api/vault/adoption", json={"profile_id": "no-such-profile"}
    )

    assert response.status_code == 404
    assert _code(response) == "profile_not_found"
    vault = foreign_client.ctx.settings.vault_path
    assert sorted(p.name for p in vault.iterdir()) == ["Existing.md"]


def test_adopt_initializes_vault_and_returns_status(
    foreign_client: ApiTestClient,
) -> None:
    response = foreign_client.post(
        "/api/vault/adoption", json={"profile_id": "computational-sim"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["vault"] == "initialized"
    assert body["active_profile"] == "computational-sim"
    assert foreign_client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
    assert foreign_client.get("/api/guardrails/rules").status_code == 200


def test_adopt_body_with_origin_key_is_422(foreign_client: ApiTestClient) -> None:
    response = foreign_client.post(
        "/api/vault/adoption",
        json={"profile_id": BUILTIN_PROFILE_ID, "origin": "agent"},
    )

    assert response.status_code == 422
    assert _code(response) == "validation_error"


def test_adopt_dirty_repository_is_409_with_paths(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    vault = settings.vault_path
    (vault / "Tracked.md").write_text("# one\n", encoding="utf-8")
    git = ["git", "-C", str(vault), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    (vault / "Tracked.md").write_text("# two\n", encoding="utf-8")

    with open_api_client(create_app(settings)) as client:
        response = client.post(
            "/api/vault/adoption", json={"profile_id": BUILTIN_PROFILE_ID}
        )

    assert response.status_code == 409
    assert _code(response) == "adoption_dirty_worktree"
    assert response.json()["error"]["details"]["paths"] == ["Tracked.md"]


# --- state preconditions (docs 05 1.7) ----------------------------------------------


def test_vault_routes_answer_503_until_adopted(foreign_client: ApiTestClient) -> None:
    response = foreign_client.get("/api/guardrails/rules")

    assert response.status_code == 503
    assert _code(response) == "vault_not_ready"
    assert response.json()["error"]["details"] == {"vault": "adoption_required"}


def test_open_routes_answer_before_adoption(foreign_client: ApiTestClient) -> None:
    for path in ("/api/health", "/api/status", "/api/capabilities", "/api/settings"):
        assert foreign_client.get(path).status_code == 200, path


def test_no_active_profile_is_409(foreign_client: ApiTestClient) -> None:
    response = foreign_client.get("/api/probe/active")

    assert response.status_code == 409
    assert _code(response) == "no_active_profile"


def test_active_profile_dependency_returns_snapshot(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path), route_installers=[_install_probe_routes])
    with open_api_client(app) as client:
        assert client.get("/api/probe/active").json() == {"id": BUILTIN_PROFILE_ID}


def test_index_building_is_503_with_retry_after() -> None:
    @dataclass
    class _Building:
        status: str = "building"

    with pytest.raises(ApiError) as caught:
        require_index_ready(_Building())  # type: ignore[arg-type]

    assert caught.value.code == "index_not_ready"
    assert caught.value.status == 503
    assert caught.value.headers["Retry-After"] == "2"


# --- write origin (docs 05 1.5) -----------------------------------------------------


def test_route_fixes_write_origin_and_body_cannot_set_it(
    foreign_client: ApiTestClient,
) -> None:
    ok = foreign_client.post("/api/probe/write", json={"note": "x"})
    forged = foreign_client.post(
        "/api/probe/write",
        json={"note": "x", "origin": "agent", "origin_detail": "llm:x"},
    )

    assert ok.json() == {"origin": "human_triggered", "detail": "api:probe.run"}
    assert forged.status_code == 422


def test_write_source_refuses_agent_origin() -> None:
    with pytest.raises(ValueError, match="agent"):
        write_source(WriteOrigin.AGENT, "api:x.y")


def test_write_source_refuses_unknown_detail_prefix() -> None:
    with pytest.raises(ValueError):
        write_source(WriteOrigin.HUMAN_EDIT, "browser:x")


# --- If-Match (docs 05 1.3) and paging (1.4) ----------------------------------------


def test_if_match_quoted_sha_is_accepted() -> None:
    assert parse_if_match(f'"{SHA}"') == SHA


def test_if_match_missing_is_428() -> None:
    with pytest.raises(ApiError) as caught:
        parse_if_match(None)

    assert caught.value.status == 428
    assert caught.value.code == "precondition_required"


@pytest.mark.parametrize(
    "value",
    ["*", f'W/"{SHA}"', f'"{SHA}", "{SHA}"', SHA, f'"{SHA[:-1]}"', f'"{SHA.upper()}"'],
)
def test_if_match_other_forms_are_400(value: str) -> None:
    with pytest.raises(ApiError) as caught:
        parse_if_match(value)

    assert caught.value.status == 400
    assert caught.value.code == "invalid_if_match"


def test_paged_cuts_items_and_keeps_total() -> None:
    result = paged(list(range(10)), Page(limit=3, offset=4))

    assert result.model_dump() == {
        "items": [4, 5, 6],
        "total": 10,
        "limit": 3,
        "offset": 4,
    }


# --- settings and guardrails (docs 05 3.14) -----------------------------------------


def test_settings_lists_only_the_documented_values(api_client: ApiTestClient) -> None:
    body = api_client.get("/api/settings").json()

    assert set(body) == {"claude", "mcp", "env", "paths"}
    assert body["mcp"]["http_path"] == "/mcp"
    snippets = body["mcp"]["snippets"]
    assert [s["id"] for s in snippets] == [
        "claude_code_http",
        "claude_code_stdio",
        "claude_desktop_json",
    ]
    assert [s["language"] for s in snippets] == ["console", "console", "json"]
    assert "{origin}/mcp" in snippets[0]["text"]
    assert body["env"] == {
        "tz": "Asia/Seoul",
        "watch_mode": "poll",
        "allowed_hosts": list(api_client.ctx.settings.allowed_hosts),
    }
    assert set(body["paths"]) == {"vault", "raw", "ppt_watch", "user_profiles"}


def test_guardrail_rules_describe_policy(api_client: ApiTestClient) -> None:
    body = api_client.get("/api/guardrails/rules").json()

    assert body["policy"] == "ok"
    assert body["load_error"] is None
    assert body["rules"] == api_client.ctx.policy.describe()
    assert body["rules"]


def test_audit_log_pages_backwards(api_client: ApiTestClient) -> None:
    audit = api_client.ctx.audit
    assert audit is not None
    from backend.core.audit_log import AuditEntry

    for index in range(3):
        audit.append(AuditEntry(result="denied", path=f"x{index}.md"))

    first = api_client.get("/api/guardrails/audit-log?limit=2&result=denied").json()
    rest = api_client.get(
        "/api/guardrails/audit-log",
        params={"limit": 2, "result": "denied", "before_seq": first["next_before_seq"]},
    ).json()

    assert [item["path"] for item in first["items"]] == ["x2.md", "x1.md"]
    assert [item["path"] for item in rest["items"]] == ["x0.md"]
    assert rest["next_before_seq"] is None


def test_audit_log_limit_above_maximum_is_422(api_client: ApiTestClient) -> None:
    response = api_client.get("/api/guardrails/audit-log?limit=1001")

    assert response.status_code == 422


# --- app assembly and lifespan ------------------------------------------------------


def test_docs_routes_exist_only_in_dev_mode(tmp_path: Path) -> None:
    production = open_api_client(create_app(_settings(tmp_path)))
    dev = open_api_client(create_app(_settings(tmp_path, LSB_DEV="1")))

    assert production.get("/api/openapi.json").status_code == 404
    assert production.get("/api/docs").status_code == 404
    assert dev.get("/api/openapi.json").status_code == 200
    assert dev.get("/api/docs").status_code == 200


def test_unknown_api_path_is_json_404(api_client: ApiTestClient) -> None:
    response = api_client.get("/api/no-such-route")

    assert response.status_code == 404
    assert "error" in response.json()


def test_spa_fallback_serves_index_html(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><p>app</p>", encoding="utf-8")
    app = create_app(_settings(tmp_path), frontend_dist=dist)
    with open_api_client(app) as client:
        response = client.get("/notes/some/where")

    assert response.status_code == 200
    assert "<p>app</p>" in response.text


def test_lifespan_takes_key_out_of_environ_and_masks_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", SENTINEL_KEY)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "token")
    handler = logging.StreamHandler()
    logging.getLogger().addHandler(handler)
    try:
        with open_api_client(create_app(_settings(tmp_path))) as client:
            assert "ANTHROPIC_API_KEY" not in os.environ
            assert "ANTHROPIC_AUTH_TOKEN" not in os.environ
            assert client.get("/api/status").json()["claude"]["enabled"] is True
            assert any(isinstance(f, ApiKeyMaskingFilter) for f in handler.filters)
    finally:
        logging.getLogger().removeHandler(handler)


LOGGING_STATE_NAMES = ("", "backend", "uvicorn", "uvicorn.error", "uvicorn.access")
LEAKED_KEY = "sk-ant-api03-LEAKED"


@contextlib.contextmanager
def _uvicorn_logging() -> Iterator[None]:
    """Apply uvicorn's own ``LOGGING_CONFIG`` with a handler-less root logger.

    That is the logging ``uvicorn backend.main:app`` starts the app with. The
    previous logger state (pytest's capture handlers on root included) comes
    back afterwards.
    """
    loggers = [logging.getLogger(name) for name in LOGGING_STATE_NAMES]
    saved = [
        (lg, lg.handlers[:], lg.filters[:], lg.level, lg.propagate) for lg in loggers
    ]
    try:
        logging.getLogger().handlers.clear()
        logging.config.dictConfig(copy.deepcopy(uvicorn.config.LOGGING_CONFIG))
        yield
    finally:
        for lg, handlers, filters, level, propagate in saved:
            lg.handlers[:] = handlers
            lg.filters[:] = filters
            lg.setLevel(level)
            lg.propagate = propagate


def test_backend_error_log_under_uvicorn_config_masks_key(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    with _uvicorn_logging():
        with open_api_client(create_app(_settings(tmp_path))):
            try:
                raise RuntimeError(f"upstream echoed x-api-key: {LEAKED_KEY}")
            except RuntimeError:
                logging.getLogger("backend.api.errors").error(
                    "request failed with %s", LEAKED_KEY, exc_info=True
                )
            logging.getLogger("backend.core.claude_client").info(
                "info line %s", LEAKED_KEY
            )
    err = capfd.readouterr().err

    assert LEAKED_KEY not in err
    assert "request failed with sk-ant-***" in err
    assert "upstream echoed x-api-key: sk-ant-***" in err
    assert "info line sk-ant-***" in err


def test_api_responses_never_contain_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", SENTINEL_KEY)
    app = create_app(_settings(tmp_path))
    with open_api_client(app) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        paths = [path for path, methods in api_routes(app) if "GET" in methods]
        paths += ["/api/no-such-route", "/api/guardrails/audit-log?limit=0"]
        for path in paths:
            response = client.get(path)
            assert "SENTINEL" not in response.text, path
    assert len(paths) >= 6


def test_status_counts_registered_notifications(tmp_path: Path) -> None:
    def install(ctx: object) -> None:
        ctx.services.register(NOTIFICATIONS, _Notifications(4))  # type: ignore[attr-defined]

    app = create_app(_settings(tmp_path), service_installers=[install])
    with open_api_client(app) as client:
        assert client.get("/api/status").json()["open_notifications"] == 4


def test_shutdown_commits_human_edits(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with open_api_client(create_app(settings)) as client:
        assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        vault = client.ctx.vault_state.vault_path
        (vault / "From Obsidian.md").write_text("# edit\n", encoding="utf-8")

    log = subprocess.run(
        ["git", "-C", str(vault), "log", "-1", "--format=%s"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert log.stdout.startswith("[human] edits")


def test_second_app_on_same_state_fails_to_start(api_client: ApiTestClient) -> None:
    from backend.core.vault_state import InstanceLockedError

    other = open_api_client(create_app(api_client.ctx.settings))
    with pytest.raises(InstanceLockedError), other:
        pass
