"""Error envelope, the code table of docs 05 1.2 and the exception handlers."""

from __future__ import annotations

import hashlib
import logging
import re
import sys
from typing import TYPE_CHECKING, get_args

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

from backend.api.errors import (
    ApiError,
    ErrorCode,
    api_error_from_exception,
    install_error_handlers,
    status_for_code,
)
from backend.core.git_manager import GitCommandError, RollbackNotApplicableError
from backend.core.guardrails import (
    GuardrailCode,
    GuardrailViolationError,
    PathClass,
    WriteOp,
    WriteOrigin,
)
from backend.core.knap_runner import KnapTimeoutError, KnapUsageError
from backend.core.note_file import FrontmatterPatchError, PatchErrorCode
from backend.core.paths import (
    ExternalPathError,
    ExternalPathErrorCode,
    VaultPathError,
    VaultPathErrorCode,
)
from backend.core.profile_registry import ProfileNotFoundError
from backend.core.vault_indexer import IndexNotReadyError
from backend.core.vault_writer import (
    CanvasInvalidError,
    IfMatchRequiredError,
    NameConflictError,
    NoteExistsError,
    SequenceExhaustedError,
    VaultWriteError,
    WriteConflictError,
)
from backend.tests.conftest import ApiTestClient

if TYPE_CHECKING:
    import httpx2 as httpx

REQUEST_ID = re.compile(r"[0-9a-f]{16}")
HOST_SECRET_PATH = "/Users/someone/private/vault"

# Docs 05 1.2, transcribed row by row. Codes owned by other documents that the
# table names by family are checked separately below.
SPEC_TABLE: dict[int, tuple[str, ...]] = {
    400: ("invalid_if_match", "ext_not_writable"),
    403: (
        "origin_not_allowed",
        "csrf_header_missing",
        "profile_read_only",
        "file_not_editable",
    ),
    404: (
        "not_found",
        "path_not_found",
        "profile_not_found",
        "form_not_found",
        "preset_not_found",
        "job_not_found",
        "notification_not_found",
        "conversation_not_found",
        "snapshot_not_found",
        "pending_not_found",
        "attachment_not_found",
        "slide_not_rendered",
        "deck_not_found",
        "clip_expired",
        "import_expired",
    ),
    405: ("method_not_allowed",),
    409: (
        "write_conflict",
        "note_exists",
        "file_exists",
        "name_conflict",
        "name_ambiguous",
        "path_ambiguous",
        "path_case_conflict",
        "generated_file_edited",
        "rollback_hold",
        "rollback_not_applicable",
        "sequence_exhausted",
        "no_active_profile",
        "plugin_trust_required",
        "plugin_files_changed",
        "profile_id_taken",
        "evidence_not_found",
        "confirmation_required",
        "claude_disabled",
        "vault_not_adoptable",
        "adoption_dirty_worktree",
        "auto_link_not_found",
        "notification_closed",
    ),
    413: ("payload_too_large", "size_limit"),
    415: ("unsupported_media_type",),
    421: ("host_not_allowed",),
    422: (
        "validation_error",
        "frontmatter_invalid",
        "unknown_link_target",
        "name_token_missing",
        "invalid_name",
        "name_pattern_mismatch",
        "bad_id",
        "param_invalid",
        "no_action",
        "canvas_invalid",
        "canvas_unreadable",
        "profile_invalid",
        "lineage_too_large",
        "lineage_empty",
        "template_invalid",
        "template_data_error",
        "template_limit",
        "render_output_invalid",
        "entity_not_importable",
        "duplicate_column",
        "too_many_render_errors",
        "batch_has_errors",
        "not_analyzable",
        "no_plugin",
        "plugin_untrusted",
        "bad_input",
        "blocked_address",
        "not_html",
        "no_content",
        "too_large",
    ),
    428: ("precondition_required",),
    500: ("internal", "knap_usage"),
    502: ("fetch_failed", "http_error"),
    503: (
        "vault_not_ready",
        "index_not_ready",
        "writes_suspended",
        "snapshot_failed",
        "knap_unavailable",
        "bridge_unavailable",
        "frontend_not_built",
    ),
    504: ("timeout", "knap_timeout", "query_timeout"),
}

SPEC_TABLE_STATUS = {
    code: status for status, codes in SPEC_TABLE.items() for code in codes
}

# Docs 02 3.5 codes that the 1.2 table does not list under another status.
GUARDRAIL_403_CODES = (
    "default_deny",
    "human_area",
    "delete_forbidden",
    "patch_key_not_allowed",
    "patch_unknown_type",
    "not_generated",
    "llm_origin_forbidden",
    "candidate_decision_forged",
    "restore_out_of_scope",
)


def _guardrail_error(code: GuardrailCode, details: dict[str, object]) -> Exception:
    return GuardrailViolationError(
        code,
        path="25_Sim_Runs/SIM-261112-03.md",
        op=WriteOp.OVERWRITE,
        origin=WriteOrigin.AGENT,
        origin_detail="worker:analyzer",
        path_class=PathClass.ENTITY_NOTE,
        rule=None,
        details=details,
    )


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    count: int


def _raise(exc: Exception) -> None:
    raise exc


def _build_app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/api/api-error")
    def api_error() -> None:
        _raise(
            ApiError(
                "name_conflict",
                "A note with this name already exists.",
                details={"path": "25_Sim_Runs/SIM-261112-03.md"},
            )
        )

    @app.get("/api/index-not-ready")
    def index_not_ready() -> None:
        _raise(ApiError(ErrorCode.INDEX_NOT_READY))

    @app.post("/api/items")
    def create_item(item: Item) -> dict[str, str]:
        return {"name": item.name}

    @app.get("/api/vault-path")
    def vault_path() -> None:
        _raise(VaultPathError("path_traversal", "../secret.md"))

    @app.get("/api/vault-path-missing")
    def vault_path_missing() -> None:
        _raise(VaultPathError("path_not_found", "missing.md"))

    @app.get("/api/external-path")
    def external_path() -> None:
        _raise(ExternalPathError("raw_absolute", HOST_SECRET_PATH))

    @app.get("/api/patch")
    def patch() -> None:
        _raise(FrontmatterPatchError("target_nested", "sample"))

    @app.get("/api/knap-timeout")
    def knap_timeout() -> None:
        _raise(KnapTimeoutError(f"timed out in {HOST_SECRET_PATH}"))

    @app.get("/api/knap-usage")
    def knap_usage() -> None:
        _raise(KnapUsageError(f"knap: bad flag in {HOST_SECRET_PATH}"))

    @app.get("/api/profile")
    def profile() -> None:
        _raise(ProfileNotFoundError("no profile 'x'"))

    @app.get("/api/rollback")
    def rollback() -> None:
        _raise(RollbackNotApplicableError("b1", "already_rolled_back"))

    @app.get("/api/git-failed")
    def git_failed() -> None:
        _raise(GitCommandError("git_failed", "commit", 128, HOST_SECRET_PATH))

    @app.get("/api/guardrail")
    def guardrail() -> None:
        _raise(_guardrail_error("generated_file_edited", {"pending_id": "ab"}))

    @app.get("/api/crash")
    def crash() -> None:
        _raise(RuntimeError(f"boom in {HOST_SECRET_PATH}"))

    @app.post("/api/deep")
    def deep(item: dict[str, object]) -> None:
        _raise(RecursionError("maximum recursion depth exceeded"))

    return app


@pytest.fixture
def client() -> TestClient:
    return TestClient(_build_app(), raise_server_exceptions=False)


def _assert_envelope(body: dict[str, object], code: str) -> dict[str, object]:
    assert set(body) == {"error"}
    error = body["error"]
    assert isinstance(error, dict)
    assert set(error) == {"code", "message", "details", "request_id"}
    assert error["code"] == code
    assert isinstance(error["message"], str) and error["message"]
    assert REQUEST_ID.fullmatch(str(error["request_id"]))
    return error


@pytest.mark.parametrize(
    ("status", "code"),
    [(status, code) for status, codes in SPEC_TABLE.items() for code in codes],
)
def test_status_for_code_matches_spec_table(status: int, code: str) -> None:
    assert status_for_code(code) == status


def test_error_code_constants_cover_every_listed_code() -> None:
    listed = {code for codes in SPEC_TABLE.values() for code in codes}

    assert listed | set(GUARDRAIL_403_CODES) <= {member.value for member in ErrorCode}


@pytest.mark.parametrize("code", GUARDRAIL_403_CODES)
def test_guardrail_codes_not_listed_elsewhere_return_403(code: str) -> None:
    assert status_for_code(code) == 403


def test_vault_path_codes_not_listed_elsewhere_return_400() -> None:
    for code in get_args(VaultPathErrorCode):
        expected = SPEC_TABLE_STATUS.get(code, 400)
        assert status_for_code(code) == expected, code


@pytest.mark.parametrize("code", get_args(ExternalPathErrorCode))
def test_external_path_codes_return_422(code: str) -> None:
    assert status_for_code(code) == 422


@pytest.mark.parametrize("code", get_args(PatchErrorCode))
def test_frontmatter_patch_codes_return_422(code: str) -> None:
    assert status_for_code(code) == 422


def test_unknown_code_without_status_raises() -> None:
    with pytest.raises(ValueError, match="not_in_the_table"):
        ApiError("not_in_the_table")


def test_unknown_code_with_explicit_status_is_accepted() -> None:
    assert ApiError("route_specific", status=422).status == 422


def test_api_error_returns_envelope_with_request_id_header(client: TestClient) -> None:
    response = client.get("/api/api-error")

    assert response.status_code == 409
    error = _assert_envelope(response.json(), "name_conflict")
    assert error["message"] == "A note with this name already exists."
    assert error["details"] == {"path": "25_Sim_Runs/SIM-261112-03.md"}
    assert response.headers["x-request-id"] == error["request_id"]


def test_api_error_without_details_sends_null(client: TestClient) -> None:
    error = _assert_envelope(client.get("/api/profile").json(), "profile_not_found")

    assert error["details"] is None


def test_index_not_ready_carries_retry_after(client: TestClient) -> None:
    response = client.get("/api/index-not-ready")

    assert response.status_code == 503
    _assert_envelope(response.json(), "index_not_ready")
    assert response.headers["retry-after"] == "2"


def test_request_ids_differ_between_requests(client: TestClient) -> None:
    first = client.get("/api/profile").json()["error"]["request_id"]
    second = client.get("/api/profile").json()["error"]["request_id"]

    assert first != second


def test_validation_error_lists_loc_msg_type(client: TestClient) -> None:
    response = client.post(
        "/api/items", json={"name": "x", "count": "many", "origin": "agent"}
    )

    assert response.status_code == 422
    error = _assert_envelope(response.json(), "validation_error")
    details = error["details"]
    assert isinstance(details, dict) and set(details) == {"errors"}
    errors = details["errors"]
    assert {tuple(item) for item in errors} == {("loc", "msg", "type")}
    assert {(tuple(item["loc"]), item["type"]) for item in errors} == {
        (("body", "count"), "int_parsing"),
        (("body", "origin"), "extra_forbidden"),
    }


def test_invalid_json_body_is_validation_error(client: TestClient) -> None:
    response = client.post(
        "/api/items", content=b"{not json", headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    _assert_envelope(response.json(), "validation_error")


def test_unknown_route_returns_not_found_envelope(client: TestClient) -> None:
    response = client.get("/api/nothing-here")

    assert response.status_code == 404
    _assert_envelope(response.json(), "not_found")


def test_wrong_method_returns_method_not_allowed_with_allow(
    client: TestClient,
) -> None:
    response = client.delete("/api/items")

    assert response.status_code == 405
    _assert_envelope(response.json(), "method_not_allowed")
    assert response.headers["allow"] == "POST"


@pytest.mark.parametrize(
    ("path", "status", "code", "details"),
    [
        ("/api/vault-path", 400, "path_traversal", {"path": "../secret.md"}),
        ("/api/vault-path-missing", 404, "path_not_found", {"path": "missing.md"}),
        ("/api/external-path", 422, "raw_absolute", None),
        ("/api/patch", 422, "target_nested", {"key": "sample"}),
        ("/api/knap-timeout", 504, "knap_timeout", None),
        ("/api/knap-usage", 500, "knap_usage", None),
        ("/api/profile", 404, "profile_not_found", None),
        ("/api/rollback", 409, "rollback_not_applicable", None),
    ],
)
def test_core_errors_keep_their_code(
    client: TestClient,
    path: str,
    status: int,
    code: str,
    details: dict[str, object] | None,
) -> None:
    response = client.get(path)

    assert response.status_code == status
    error = _assert_envelope(response.json(), code)
    assert error["details"] == details
    assert HOST_SECRET_PATH not in response.text


def test_guardrail_error_carries_details_and_guardrail_block(
    client: TestClient,
) -> None:
    response = client.get("/api/guardrail")

    assert response.status_code == 409
    error = _assert_envelope(response.json(), "generated_file_edited")
    assert error["details"] == {
        "pending_id": "ab",
        "guardrail": {
            "path": "25_Sim_Runs/SIM-261112-03.md",
            "op": "overwrite",
            "origin": "agent",
            "path_class": "entity_note",
            "rule": None,
        },
    }
    assert HOST_SECRET_PATH not in response.text


def test_unexpected_exception_returns_internal_without_stack(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="backend.api.errors"):
        response = client.get("/api/crash")

    assert response.status_code == 500
    error = _assert_envelope(response.json(), "internal")
    assert error["details"] is None
    assert HOST_SECRET_PATH not in response.text
    assert "Traceback" not in response.text
    assert "RuntimeError" not in response.text
    assert error["request_id"] in caplog.text
    assert any(record.exc_info for record in caplog.records)


def test_core_error_with_unlisted_code_becomes_internal(client: TestClient) -> None:
    response = client.get("/api/git-failed")

    assert response.status_code == 500
    _assert_envelope(response.json(), "internal")
    assert HOST_SECRET_PATH not in response.text


def test_api_error_from_exception_ignores_plain_exceptions() -> None:
    assert api_error_from_exception(RuntimeError("x")) is None
    assert api_error_from_exception(KeyError("code")) is None


@pytest.mark.parametrize(
    ("exc", "status", "code", "details"),
    [
        (
            NoteExistsError("25_Sim_Runs/SIM-261112-03.md"),
            409,
            "note_exists",
            {"path": "25_Sim_Runs/SIM-261112-03.md"},
        ),
        (
            NameConflictError("SIM-261112-03", "25_Sim_Runs/SIM-261112-03.md"),
            409,
            "name_conflict",
            {"path": "25_Sim_Runs/SIM-261112-03.md"},
        ),
        (
            WriteConflictError("a.md", "e" * 64, "f" * 64, "2026-12-06T10:00:00+09:00"),
            409,
            "write_conflict",
            {
                "path": "a.md",
                "expected_sha256": "e" * 64,
                "actual_sha256": "f" * 64,
                "actual_mtime": "2026-12-06T10:00:00+09:00",
            },
        ),
        (
            IfMatchRequiredError("a.md", WriteOp.OVERWRITE),
            428,
            "precondition_required",
            {"path": "a.md"},
        ),
        (SequenceExhaustedError(r"S-(?P<seq>\d+)"), 409, "sequence_exhausted", None),
        (CanvasInvalidError("a.canvas", "not an object"), 422, "canvas_invalid", None),
    ],
)
def test_vault_writer_errors_map_to_their_api_codes(
    exc: VaultWriteError, status: int, code: str, details: dict[str, object] | None
) -> None:
    error = api_error_from_exception(exc)

    assert error is not None
    assert (error.status, error.code, error.details) == (status, code, details)


def test_index_not_ready_from_core_maps_to_503_with_retry_after() -> None:
    error = api_error_from_exception(IndexNotReadyError())

    assert error is not None
    assert (error.status, error.code, error.details) == (503, "index_not_ready", None)
    assert error.headers["Retry-After"] == "2"


# --- deeply nested JSON bodies -------------------------------------------------------

PARSE_DEPTH = 100_000
"""Deep enough that ``json.loads`` itself raises ``RecursionError``."""
ROUTE_DEPTH = sys.getrecursionlimit() - 200
"""Parses, but recursive route code (copying, comparing) runs out of stack."""
DEEP_BODY_TYPE = "json_too_deep"
CANVAS = "90_Dashboards/Simulation lineage.canvas"


def _nested(depth: int) -> str:
    return "[" * depth + "]" * depth


def _assert_deep_body_refused(response: httpx.Response) -> None:
    body = response.json()
    assert response.status_code == 422, body
    error = _assert_envelope(body, "validation_error")
    details = error["details"]
    assert isinstance(details, dict)
    assert [item["type"] for item in details["errors"]] == [DEEP_BODY_TYPE]


def test_deeply_nested_json_body_is_validation_error(client: TestClient) -> None:
    response = client.post(
        "/api/items",
        content=_nested(PARSE_DEPTH).encode(),
        headers={"content-type": "application/json"},
    )

    _assert_deep_body_refused(response)


def test_recursion_error_in_route_is_validation_error(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="backend.api.errors"):
        response = client.post("/api/deep", json={"a": 1})

    _assert_deep_body_refused(response)
    assert "maximum recursion" not in response.text
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_api_error_from_recursion_error_is_validation_error() -> None:
    error = api_error_from_exception(RecursionError())

    assert error is not None
    assert (error.status, error.code) == (422, "validation_error")


@pytest.mark.parametrize("depth", [ROUTE_DEPTH, PARSE_DEPTH])
def test_put_canvas_deeply_nested_body_is_validation_error(
    api_client: ApiTestClient, depth: int
) -> None:
    path = api_client.ctx.settings.vault_path / CANVAS
    before = path.read_bytes()
    body = '{"document": {"nodes": [], "edges": [], "deep": ' + _nested(depth) + "}}"

    response = api_client.put(
        "/api/canvas/file",
        params={"path": CANVAS},
        content=body.encode(),
        headers={
            "content-type": "application/json",
            "If-Match": f'"{hashlib.sha256(before).hexdigest()}"',
        },
    )

    _assert_deep_body_refused(response)
    assert path.read_bytes() == before
