"""Error model of docs 05 1.2: one envelope for every non-2xx response.

``{"error": {"code", "message", "details", "request_id"}}``. ``code`` is the
machine-readable identifier the browser picks its wording with; ``message`` is an
English sentence for logs and developers. Neither carries stack traces, host
paths, environment values or SDK exception text; stacks go to the log only.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Mapping
from enum import StrEnum
from http import HTTPStatus
from typing import Final, get_args

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.core.git_manager import GitError
from backend.core.guardrails import GuardrailViolationError
from backend.core.knap_runner import KnapError
from backend.core.note_file import (
    FrontmatterPatchError,
    NoteEncodingError,
    PatchErrorCode,
)
from backend.core.paths import (
    ExternalPathError,
    ExternalPathErrorCode,
    VaultPathError,
    VaultPathErrorCode,
)
from backend.core.profile_registry import ProfileRegistryError
from backend.core.vault_indexer import IndexNotReadyError
from backend.core.vault_writer import (
    IfMatchRequiredError,
    NameConflictError,
    NoteExistsError,
    VaultWriteError,
    WriteConflictError,
)

logger = logging.getLogger(__name__)

REQUEST_ID_BYTES: Final = 8  # 16 hex characters
REQUEST_ID_HEADER: Final = "X-Request-ID"
REQUEST_ID_STATE_KEY: Final = "request_id"
INDEX_RETRY_AFTER_SECONDS: Final = 2
INTERNAL_MESSAGE: Final = "Internal server error."
VALIDATION_MESSAGE: Final = "The request does not match the expected format."
TOO_DEEP_MESSAGE: Final = "The request nests values too deeply."
TOO_DEEP_TYPE: Final = "json_too_deep"
TOO_DEEP_LOC: Final = ("body",)


class ErrorCode(StrEnum):
    """Codes of the docs 05 1.2 table, plus the docs 02 3.5 guardrail codes."""

    # 400
    INVALID_IF_MATCH = "invalid_if_match"
    EXT_NOT_WRITABLE = "ext_not_writable"
    # 403
    ORIGIN_NOT_ALLOWED = "origin_not_allowed"
    CSRF_HEADER_MISSING = "csrf_header_missing"
    PROFILE_READ_ONLY = "profile_read_only"
    FILE_NOT_EDITABLE = "file_not_editable"
    DEFAULT_DENY = "default_deny"
    HUMAN_AREA = "human_area"
    DELETE_FORBIDDEN = "delete_forbidden"
    PATCH_KEY_NOT_ALLOWED = "patch_key_not_allowed"
    PATCH_UNKNOWN_TYPE = "patch_unknown_type"
    NOT_GENERATED = "not_generated"
    LLM_ORIGIN_FORBIDDEN = "llm_origin_forbidden"
    CANDIDATE_DECISION_FORGED = "candidate_decision_forged"
    RESTORE_OUT_OF_SCOPE = "restore_out_of_scope"
    # 404
    NOT_FOUND = "not_found"
    PATH_NOT_FOUND = "path_not_found"
    PROFILE_NOT_FOUND = "profile_not_found"
    FORM_NOT_FOUND = "form_not_found"
    PRESET_NOT_FOUND = "preset_not_found"
    JOB_NOT_FOUND = "job_not_found"
    NOTIFICATION_NOT_FOUND = "notification_not_found"
    CONVERSATION_NOT_FOUND = "conversation_not_found"
    SNAPSHOT_NOT_FOUND = "snapshot_not_found"
    PENDING_NOT_FOUND = "pending_not_found"
    ATTACHMENT_NOT_FOUND = "attachment_not_found"
    SLIDE_NOT_RENDERED = "slide_not_rendered"
    DECK_NOT_FOUND = "deck_not_found"
    CLIP_EXPIRED = "clip_expired"
    IMPORT_EXPIRED = "import_expired"
    # 405
    METHOD_NOT_ALLOWED = "method_not_allowed"
    # 409
    WRITE_CONFLICT = "write_conflict"
    NOTE_EXISTS = "note_exists"
    FILE_EXISTS = "file_exists"
    NAME_CONFLICT = "name_conflict"
    NAME_AMBIGUOUS = "name_ambiguous"
    PATH_AMBIGUOUS = "path_ambiguous"
    PATH_CASE_CONFLICT = "path_case_conflict"
    GENERATED_FILE_EDITED = "generated_file_edited"
    ROLLBACK_HOLD = "rollback_hold"
    ROLLBACK_NOT_APPLICABLE = "rollback_not_applicable"
    SEQUENCE_EXHAUSTED = "sequence_exhausted"
    NO_ACTIVE_PROFILE = "no_active_profile"
    PLUGIN_TRUST_REQUIRED = "plugin_trust_required"
    PLUGIN_FILES_CHANGED = "plugin_files_changed"
    PROFILE_ID_TAKEN = "profile_id_taken"
    EVIDENCE_NOT_FOUND = "evidence_not_found"
    CONFIRMATION_REQUIRED = "confirmation_required"
    CLAUDE_DISABLED = "claude_disabled"
    VAULT_NOT_ADOPTABLE = "vault_not_adoptable"
    ADOPTION_DIRTY_WORKTREE = "adoption_dirty_worktree"
    ADOPTION_UNSAFE_GIT_CONFIG = "adoption_unsafe_git_config"
    AUTO_LINK_NOT_FOUND = "auto_link_not_found"
    NOTIFICATION_CLOSED = "notification_closed"
    BATCH_PARTIALLY_COMMITTED = "batch_partially_committed"
    # 413
    PAYLOAD_TOO_LARGE = "payload_too_large"
    SIZE_LIMIT = "size_limit"
    # 415
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
    # 421
    HOST_NOT_ALLOWED = "host_not_allowed"
    # 422: request content
    VALIDATION_ERROR = "validation_error"
    FRONTMATTER_INVALID = "frontmatter_invalid"
    UNKNOWN_LINK_TARGET = "unknown_link_target"
    NAME_TOKEN_MISSING = "name_token_missing"
    INVALID_NAME = "invalid_name"
    NAME_PATTERN_MISMATCH = "name_pattern_mismatch"
    BAD_ID = "bad_id"
    PARAM_INVALID = "param_invalid"
    NO_ACTION = "no_action"
    CANVAS_INVALID = "canvas_invalid"
    CANVAS_UNREADABLE = "canvas_unreadable"
    PROFILE_INVALID = "profile_invalid"
    LINEAGE_TOO_LARGE = "lineage_too_large"
    LINEAGE_EMPTY = "lineage_empty"
    # 422: docs 03 (template render, batch import, analysis, clipper)
    TEMPLATE_INVALID = "template_invalid"
    TEMPLATE_DATA_ERROR = "template_data_error"
    TEMPLATE_LIMIT = "template_limit"
    RENDER_OUTPUT_INVALID = "render_output_invalid"
    ENTITY_NOT_IMPORTABLE = "entity_not_importable"
    DUPLICATE_COLUMN = "duplicate_column"
    TOO_MANY_RENDER_ERRORS = "too_many_render_errors"
    BATCH_HAS_ERRORS = "batch_has_errors"
    NOT_ANALYZABLE = "not_analyzable"
    NO_PLUGIN = "no_plugin"
    PLUGIN_UNTRUSTED = "plugin_untrusted"
    BAD_INPUT = "bad_input"
    BLOCKED_ADDRESS = "blocked_address"
    NOT_HTML = "not_html"
    NO_CONTENT = "no_content"
    TOO_LARGE = "too_large"
    # 428
    PRECONDITION_REQUIRED = "precondition_required"
    # 500
    INTERNAL = "internal"
    KNAP_USAGE = "knap_usage"
    # 502
    FETCH_FAILED = "fetch_failed"
    HTTP_ERROR = "http_error"
    # 503
    VAULT_NOT_READY = "vault_not_ready"
    INDEX_NOT_READY = "index_not_ready"
    WRITES_SUSPENDED = "writes_suspended"
    SNAPSHOT_FAILED = "snapshot_failed"
    KNAP_UNAVAILABLE = "knap_unavailable"
    BRIDGE_UNAVAILABLE = "bridge_unavailable"
    WORKERS_UNAVAILABLE = "workers_unavailable"
    FRONTEND_NOT_BUILT = "frontend_not_built"
    # 504
    TIMEOUT = "timeout"
    KNAP_TIMEOUT = "knap_timeout"
    QUERY_TIMEOUT = "query_timeout"


_STATUS_ROWS: Final[tuple[tuple[HTTPStatus, tuple[ErrorCode, ...]], ...]] = (
    (
        HTTPStatus.BAD_REQUEST,
        (ErrorCode.INVALID_IF_MATCH, ErrorCode.EXT_NOT_WRITABLE),
    ),
    (
        HTTPStatus.FORBIDDEN,
        (
            ErrorCode.ORIGIN_NOT_ALLOWED,
            ErrorCode.CSRF_HEADER_MISSING,
            ErrorCode.PROFILE_READ_ONLY,
            ErrorCode.FILE_NOT_EDITABLE,
            ErrorCode.DEFAULT_DENY,
            ErrorCode.HUMAN_AREA,
            ErrorCode.DELETE_FORBIDDEN,
            ErrorCode.PATCH_KEY_NOT_ALLOWED,
            ErrorCode.PATCH_UNKNOWN_TYPE,
            ErrorCode.NOT_GENERATED,
            ErrorCode.LLM_ORIGIN_FORBIDDEN,
            ErrorCode.CANDIDATE_DECISION_FORGED,
            ErrorCode.RESTORE_OUT_OF_SCOPE,
        ),
    ),
    (
        HTTPStatus.NOT_FOUND,
        (
            ErrorCode.NOT_FOUND,
            ErrorCode.PATH_NOT_FOUND,
            ErrorCode.PROFILE_NOT_FOUND,
            ErrorCode.FORM_NOT_FOUND,
            ErrorCode.PRESET_NOT_FOUND,
            ErrorCode.JOB_NOT_FOUND,
            ErrorCode.NOTIFICATION_NOT_FOUND,
            ErrorCode.CONVERSATION_NOT_FOUND,
            ErrorCode.SNAPSHOT_NOT_FOUND,
            ErrorCode.PENDING_NOT_FOUND,
            ErrorCode.ATTACHMENT_NOT_FOUND,
            ErrorCode.SLIDE_NOT_RENDERED,
            ErrorCode.DECK_NOT_FOUND,
            ErrorCode.CLIP_EXPIRED,
            ErrorCode.IMPORT_EXPIRED,
        ),
    ),
    (HTTPStatus.METHOD_NOT_ALLOWED, (ErrorCode.METHOD_NOT_ALLOWED,)),
    (
        HTTPStatus.CONFLICT,
        (
            ErrorCode.WRITE_CONFLICT,
            ErrorCode.NOTE_EXISTS,
            ErrorCode.FILE_EXISTS,
            ErrorCode.NAME_CONFLICT,
            ErrorCode.NAME_AMBIGUOUS,
            ErrorCode.PATH_AMBIGUOUS,
            ErrorCode.PATH_CASE_CONFLICT,
            ErrorCode.GENERATED_FILE_EDITED,
            ErrorCode.ROLLBACK_HOLD,
            ErrorCode.ROLLBACK_NOT_APPLICABLE,
            ErrorCode.SEQUENCE_EXHAUSTED,
            ErrorCode.NO_ACTIVE_PROFILE,
            ErrorCode.PLUGIN_TRUST_REQUIRED,
            ErrorCode.PLUGIN_FILES_CHANGED,
            ErrorCode.PROFILE_ID_TAKEN,
            ErrorCode.EVIDENCE_NOT_FOUND,
            ErrorCode.CONFIRMATION_REQUIRED,
            ErrorCode.CLAUDE_DISABLED,
            ErrorCode.VAULT_NOT_ADOPTABLE,
            ErrorCode.ADOPTION_DIRTY_WORKTREE,
            ErrorCode.ADOPTION_UNSAFE_GIT_CONFIG,
            ErrorCode.AUTO_LINK_NOT_FOUND,
            ErrorCode.NOTIFICATION_CLOSED,
            ErrorCode.BATCH_PARTIALLY_COMMITTED,
        ),
    ),
    (
        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
        (ErrorCode.PAYLOAD_TOO_LARGE, ErrorCode.SIZE_LIMIT),
    ),
    (HTTPStatus.UNSUPPORTED_MEDIA_TYPE, (ErrorCode.UNSUPPORTED_MEDIA_TYPE,)),
    (HTTPStatus.MISDIRECTED_REQUEST, (ErrorCode.HOST_NOT_ALLOWED,)),
    (
        HTTPStatus.UNPROCESSABLE_ENTITY,
        (
            ErrorCode.VALIDATION_ERROR,
            ErrorCode.FRONTMATTER_INVALID,
            ErrorCode.UNKNOWN_LINK_TARGET,
            ErrorCode.NAME_TOKEN_MISSING,
            ErrorCode.INVALID_NAME,
            ErrorCode.NAME_PATTERN_MISMATCH,
            ErrorCode.BAD_ID,
            ErrorCode.PARAM_INVALID,
            ErrorCode.NO_ACTION,
            ErrorCode.CANVAS_INVALID,
            ErrorCode.CANVAS_UNREADABLE,
            ErrorCode.PROFILE_INVALID,
            ErrorCode.LINEAGE_TOO_LARGE,
            ErrorCode.LINEAGE_EMPTY,
            ErrorCode.TEMPLATE_INVALID,
            ErrorCode.TEMPLATE_DATA_ERROR,
            ErrorCode.TEMPLATE_LIMIT,
            ErrorCode.RENDER_OUTPUT_INVALID,
            ErrorCode.ENTITY_NOT_IMPORTABLE,
            ErrorCode.DUPLICATE_COLUMN,
            ErrorCode.TOO_MANY_RENDER_ERRORS,
            ErrorCode.BATCH_HAS_ERRORS,
            ErrorCode.NOT_ANALYZABLE,
            ErrorCode.NO_PLUGIN,
            ErrorCode.PLUGIN_UNTRUSTED,
            ErrorCode.BAD_INPUT,
            ErrorCode.BLOCKED_ADDRESS,
            ErrorCode.NOT_HTML,
            ErrorCode.NO_CONTENT,
            ErrorCode.TOO_LARGE,
        ),
    ),
    (HTTPStatus.PRECONDITION_REQUIRED, (ErrorCode.PRECONDITION_REQUIRED,)),
    (
        HTTPStatus.INTERNAL_SERVER_ERROR,
        (ErrorCode.INTERNAL, ErrorCode.KNAP_USAGE),
    ),
    (HTTPStatus.BAD_GATEWAY, (ErrorCode.FETCH_FAILED, ErrorCode.HTTP_ERROR)),
    (
        HTTPStatus.SERVICE_UNAVAILABLE,
        (
            ErrorCode.VAULT_NOT_READY,
            ErrorCode.INDEX_NOT_READY,
            ErrorCode.WRITES_SUSPENDED,
            ErrorCode.SNAPSHOT_FAILED,
            ErrorCode.KNAP_UNAVAILABLE,
            ErrorCode.BRIDGE_UNAVAILABLE,
            ErrorCode.WORKERS_UNAVAILABLE,
            ErrorCode.FRONTEND_NOT_BUILT,
        ),
    ),
    (
        HTTPStatus.GATEWAY_TIMEOUT,
        (ErrorCode.TIMEOUT, ErrorCode.KNAP_TIMEOUT, ErrorCode.QUERY_TIMEOUT),
    ),
)


def _build_status_table() -> dict[str, HTTPStatus]:
    """The listed rows, then the code families the table names by owner document.

    ``path_*`` codes of docs 02 1.1 not listed elsewhere are 400; ``raw_*`` codes
    (docs 02 1.2) and the ``FrontmatterPatchError`` codes (docs 02 2.3) are 422.
    """
    table: dict[str, HTTPStatus] = {
        code: status for status, codes in _STATUS_ROWS for code in codes
    }
    families = (
        (get_args(VaultPathErrorCode), HTTPStatus.BAD_REQUEST),
        (get_args(ExternalPathErrorCode), HTTPStatus.UNPROCESSABLE_ENTITY),
        (get_args(PatchErrorCode), HTTPStatus.UNPROCESSABLE_ENTITY),
    )
    for codes, status in families:
        for code in codes:
            table.setdefault(code, status)
    return table


STATUS_BY_CODE: Final[Mapping[str, HTTPStatus]] = _build_status_table()

# Starlette raises HTTPException itself for routing and body problems.
_CODE_BY_HTTP_STATUS: Final[Mapping[int, ErrorCode]] = {
    HTTPStatus.NOT_FOUND: ErrorCode.NOT_FOUND,
    HTTPStatus.METHOD_NOT_ALLOWED: ErrorCode.METHOD_NOT_ALLOWED,
    HTTPStatus.REQUEST_ENTITY_TOO_LARGE: ErrorCode.PAYLOAD_TOO_LARGE,
    HTTPStatus.UNSUPPORTED_MEDIA_TYPE: ErrorCode.UNSUPPORTED_MEDIA_TYPE,
}
_GENERIC_CLIENT_ERROR_CODE: Final = "bad_request"

# Core exception types whose ``code`` attribute is an API code (docs 05 1.2).
CORE_ERROR_TYPES: Final[tuple[type[Exception], ...]] = (
    VaultPathError,
    ExternalPathError,
    FrontmatterPatchError,
    NoteEncodingError,
    KnapError,
    ProfileRegistryError,
    GitError,
    VaultWriteError,
    IndexNotReadyError,
)


def status_for_code(code: str) -> HTTPStatus:
    """HTTP status of a code in the docs 05 1.2 table; ``ValueError`` if unlisted."""
    try:
        return STATUS_BY_CODE[code]
    except KeyError:
        raise ValueError(f"error code {code!r} has no status in docs 05 1.2") from None


def default_message(code: str, status: int) -> str:
    return f"{HTTPStatus(status).phrase} ({code})."


def _default_headers(code: str) -> dict[str, str]:
    if code == ErrorCode.INDEX_NOT_READY:
        return {"Retry-After": str(INDEX_RETRY_AFTER_SECONDS)}
    return {}


class ApiError(Exception):
    """An error response. ``status`` defaults to the code's row in docs 05 1.2."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        details: Mapping[str, object] | None = None,
        status: int | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        resolved_status = int(status if status is not None else status_for_code(code))
        resolved_message = message or default_message(code, resolved_status)
        super().__init__(resolved_message)
        self.code = str(code)
        self.message = resolved_message
        self.details = dict(details) if details is not None else None
        self.status = resolved_status
        self.headers = _default_headers(self.code) | dict(headers or {})


def new_request_id() -> str:
    return secrets.token_hex(REQUEST_ID_BYTES)


def request_id_of(request: Request) -> str:
    """The id the security middleware gave this request, or a new one."""
    state = request.scope.setdefault("state", {})
    request_id = state.get(REQUEST_ID_STATE_KEY)
    if not isinstance(request_id, str):
        request_id = new_request_id()
        state[REQUEST_ID_STATE_KEY] = request_id
    return request_id


def error_body(error: ApiError, request_id: str) -> dict[str, object]:
    return {
        "error": {
            "code": error.code,
            "message": error.message,
            "details": error.details,
            "request_id": request_id,
        }
    }


def error_response(error: ApiError, request_id: str) -> JSONResponse:
    headers = dict(error.headers)
    headers[REQUEST_ID_HEADER] = request_id
    return JSONResponse(
        error_body(error, request_id), status_code=error.status, headers=headers
    )


def internal_error() -> ApiError:
    return ApiError(ErrorCode.INTERNAL, INTERNAL_MESSAGE)


def too_deep_error() -> ApiError:
    """422 for a request whose values nest deeper than Python can recurse.

    ``json.loads`` raises ``RecursionError`` on a body nested past the recursion
    limit; a slightly shallower body parses but breaks recursive route code
    (copying, comparing, validating). Both are the request's fault, not ours.
    """
    error = {"loc": list(TOO_DEEP_LOC), "msg": TOO_DEEP_MESSAGE, "type": TOO_DEEP_TYPE}
    return ApiError(
        ErrorCode.VALIDATION_ERROR, TOO_DEEP_MESSAGE, details={"errors": [error]}
    )


def _guardrail_details(exc: GuardrailViolationError) -> dict[str, object]:
    """The refusal's details plus where it happened (docs 02 3.5)."""
    payload: dict[str, object] = dict(exc.details)
    payload["guardrail"] = {
        "path": exc.path,
        "op": exc.op,
        "origin": exc.origin,
        "path_class": exc.path_class,
        "rule": exc.rule,
    }
    return payload


def _write_details(exc: VaultWriteError) -> dict[str, object] | None:
    """Details of ``VaultWriter``'s own refusals (docs 05 1.2, 1.3).

    ``write_conflict`` lacks ``current``: only the route can read the file it
    serves, so routes that need ``current`` catch ``WriteConflictError`` and add it.
    """
    if isinstance(exc, WriteConflictError):
        return {
            "path": exc.path,
            "expected_sha256": exc.expected_sha256,
            "actual_sha256": exc.actual_sha256,
            "actual_mtime": exc.actual_mtime,
        }
    if isinstance(exc, NameConflictError):
        return {"path": exc.existing_path}
    if isinstance(exc, NoteExistsError | IfMatchRequiredError):
        return {"path": exc.path}
    return None


def _core_details(exc: BaseException) -> dict[str, object] | None:
    if isinstance(exc, VaultPathError):
        return {"path": exc.rel}
    if isinstance(exc, FrontmatterPatchError) and exc.key is not None:
        return {"key": exc.key}
    if isinstance(exc, VaultWriteError):
        return _write_details(exc)
    return None


def _from_http_exception(exc: StarletteHTTPException) -> ApiError:
    if isinstance(exc.__cause__, RecursionError):
        return too_deep_error()  # FastAPI wraps a body parse failure in a 400
    headers = dict(exc.headers or {})
    code = _CODE_BY_HTTP_STATUS.get(exc.status_code)
    if code is not None:
        return ApiError(code, headers=headers)
    if exc.status_code >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return internal_error()
    return ApiError(_GENERIC_CLIENT_ERROR_CODE, status=exc.status_code, headers=headers)


def _coded_error(exc: BaseException) -> ApiError | None:
    code = getattr(exc, "code", None)
    if not isinstance(code, str) or code not in STATUS_BY_CODE:
        return None
    if isinstance(exc, GuardrailViolationError):
        return ApiError(code, details=_guardrail_details(exc))
    if isinstance(exc, CORE_ERROR_TYPES):
        return ApiError(code, details=_core_details(exc))
    return None


def api_error_from_exception(exc: BaseException) -> ApiError | None:
    """The envelope for a known exception, or ``None`` for an unexpected one.

    Core messages are not copied: they can hold host paths or tool output. A
    ``RecursionError`` is a request nested too deeply (422); its stack is logged
    at warning level in case the recursion was ours.
    """
    if isinstance(exc, ApiError):
        return exc
    if isinstance(exc, StarletteHTTPException):
        return _from_http_exception(exc)
    if isinstance(exc, RecursionError):
        logger.warning("RecursionError answered as %s", TOO_DEEP_TYPE, exc_info=exc)
        return too_deep_error()
    return _coded_error(exc)


def log_internal_error(exc: BaseException, request_id: str) -> None:
    logger.error("Unhandled error request_id=%s", request_id, exc_info=exc)


async def _handle_api_error(request: Request, exc: Exception) -> JSONResponse:
    error = exc if isinstance(exc, ApiError) else internal_error()
    return error_response(error, request_id_of(request))


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    raw_errors = exc.errors() if isinstance(exc, RequestValidationError) else ()
    errors = [
        {"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]}
        for item in raw_errors
    ]
    error = ApiError(
        ErrorCode.VALIDATION_ERROR, VALIDATION_MESSAGE, details={"errors": errors}
    )
    return error_response(error, request_id_of(request))


async def _handle_known_or_internal(request: Request, exc: Exception) -> JSONResponse:
    request_id = request_id_of(request)
    error = api_error_from_exception(exc)
    if error is None:
        log_internal_error(exc, request_id)
        error = internal_error()
    return error_response(error, request_id)


def install_error_handlers(app: FastAPI) -> None:
    """Replace FastAPI's ``{"detail": ...}`` responses with the envelope.

    The ``Exception`` handler runs outside user middleware; ``SecurityMiddleware``
    converts unexpected exceptions itself so its headers are still added.
    """
    app.add_exception_handler(ApiError, _handle_api_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_known_or_internal)
    app.add_exception_handler(RecursionError, _handle_known_or_internal)
    for error_type in CORE_ERROR_TYPES:
        app.add_exception_handler(error_type, _handle_known_or_internal)
    app.add_exception_handler(Exception, _handle_known_or_internal)
