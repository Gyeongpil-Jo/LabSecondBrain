"""Profiles (docs 05 3.12, 01 chapters 11 and 12).

``main.py`` applies the vault precondition to non-GET methods only: the GETs
answer in every vault state (05 1.7). ``backend.api.system.profile_infos``
builds ``ProfileInfo``.

The routes call the ``ProfileRegistry`` management functions (01 1.2). Profile
files live outside the vault, so nothing here goes through ``VaultWriter`` or
Git. After the registry changes (switch, clone, save, reload) the write policy
is rebuilt from the new profile union (02 3.4), ``profiles.changed`` is sent and
the index is rebuilt in the background when its profile fingerprint changed
(02 8.2); the end of the rebuild is announced with ``status.changed``.
"""

from __future__ import annotations

import logging
import threading
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import Field

from backend.api.deps import Ctx, RequestModel, optional_if_match
from backend.api.errors import ApiError, ErrorCode
from backend.api.system import profile_info, profile_infos
from backend.app_context import AppContext, ServiceAlreadyRegisteredError, ServiceKey
from backend.core.guardrails import DEFAULT_RULES_PATH, EffectivePolicy
from backend.core.profile_model import (
    LocalizedPair,
    PluginFile,
    ProfileLoadReport,
)
from backend.core.profile_registry import (
    PluginFilesChangedError,
    PluginTrustRequiredError,
    ProfileInvalidError,
    ProfileNotFoundError,
    ProfileRegistry,
    ProfileWriteConflictError,
)
from backend.core.vault_indexer import Indexer
from backend.core.vault_writer import sha256_hex

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/profiles", tags=["profiles"])

USER_SOURCE: Final = "user"
INDEX_BUILDING: Final = "building"
CREATED: Final = 201


# --- request bodies ---------------------------------------------------------------


class ActiveBody(RequestModel):
    profile_id: str


class CloneBody(RequestModel):
    new_id: str
    name: str | LocalizedPair | None = None


class FileBody(RequestModel):
    text: str


class ValidateBody(RequestModel):
    files: dict[str, str] | None = None


class TrustedFile(RequestModel):
    path: str
    sha256: str


class TrustBody(RequestModel):
    files: list[TrustedFile] = Field(default_factory=list)


# --- index rebuild after a profile change (02 8.2) --------------------------------


class IndexRebuilds:
    """Background ``Indexer.on_profiles_changed()`` runs of one application.

    ``AppContext.index_ready`` is cleared while a rebuild runs, so
    ``ctx.wait_index_ready()`` waits for it. Rebuilds run one at a time.
    """

    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx
        self._run_lock = threading.Lock()
        self._count_lock = threading.Lock()
        self._running = 0

    def start(self, indexer: Indexer) -> None:
        with self._count_lock:
            self._running += 1
            self._ctx.index_ready.clear()
        thread = threading.Thread(
            target=self._run, args=(indexer,), name="index-rebuild", daemon=True
        )
        thread.start()

    def _run(self, indexer: Indexer) -> None:
        try:
            with self._run_lock:
                indexer.on_profiles_changed()
        except Exception:
            logger.exception("index rebuild after a profile change failed")
        finally:
            with self._count_lock:
                self._running -= 1
                if self._running == 0:
                    self._ctx.index_ready.set()
            _publish_status(self._ctx)


INDEX_REBUILDS: Final = ServiceKey("profiles.index_rebuilds", IndexRebuilds)


def _rebuilds(ctx: AppContext) -> IndexRebuilds:
    found = ctx.services.find(INDEX_REBUILDS)
    if found is not None:
        return found
    try:
        ctx.services.register(INDEX_REBUILDS, IndexRebuilds(ctx))
    except ServiceAlreadyRegisteredError:
        pass
    return ctx.services.get(INDEX_REBUILDS)


def start_index_rebuild(ctx: AppContext) -> bool:
    """Rebuild the index in the background; ``False`` without vault services."""
    indexer = ctx.indexer
    if indexer is None:
        return False
    _rebuilds(ctx).start(indexer)
    return True


def _publish_status(ctx: AppContext, payload: dict[str, object] | None = None) -> None:
    try:
        status = payload if payload is not None else ctx.status_payload()
    except Exception:
        logger.exception("status after a profile change could not be read")
        return
    if ctx.hub.status_differs(status):
        ctx.hub.publish_status(status)


def refresh_policy(ctx: AppContext) -> None:
    """Rebuild the write policy from the new profile union (02 3.4)."""
    policy = EffectivePolicy.load(DEFAULT_RULES_PATH, ctx.registry)
    ctx.policy = policy
    if ctx.writer is not None:
        ctx.writer.set_policy(policy)


def after_registry_change(ctx: AppContext) -> None:
    """Policy, ``profiles.changed`` and the index after clone, save or reload."""
    refresh_policy(ctx)
    ctx.hub.publish_profiles_changed(ctx.registry.active_id())
    start_index_rebuild(ctx)


# --- JSON shapes ------------------------------------------------------------------


def _report(registry: ProfileRegistry, profile_id: str) -> ProfileLoadReport:
    for report in registry.reports():
        if report.id == profile_id:
            return report
    raise ProfileNotFoundError(f"profile {profile_id!r} is not discovered")


def _snapshot_json(registry: ProfileRegistry, profile_id: str) -> object:
    for snapshot in registry.installed():
        if snapshot.id == profile_id:
            return snapshot.model_dump(mode="json")
    return None


def _info(registry: ProfileRegistry, profile_id: str) -> dict[str, object]:
    report = _report(registry, profile_id)
    snapshots = {item.id: item for item in registry.installed()}
    return profile_info(registry, report, snapshots.get(profile_id))


def _listing(registry: ProfileRegistry) -> dict[str, object]:
    return {"active": registry.active_id(), "items": profile_infos(registry)}


def _etag(sha256: str) -> dict[str, str]:
    return {"ETag": f'"{sha256}"'}


def _invalid(error: ProfileInvalidError) -> ApiError:
    return ApiError(
        ErrorCode.PROFILE_INVALID,
        details={"report": error.report.model_dump(mode="json")},
    )


def _files_json(files: tuple[PluginFile, ...]) -> list[dict[str, object]]:
    return [item.model_dump(mode="json") for item in files]


def _write_conflict(error: ProfileWriteConflictError) -> ApiError:
    current = (
        {"sha256": error.actual_sha256, "text": error.current_text}
        if error.actual_sha256 is not None and error.current_text is not None
        else None
    )
    return ApiError(
        ErrorCode.WRITE_CONFLICT,
        details={
            "path": error.path,
            "expected_sha256": error.expected_sha256,
            "actual_sha256": error.actual_sha256,
            "actual_mtime": None,
            "current": current,
        },
    )


# --- routes: list, reload, active ---------------------------------------------------


@router.get("")
def list_profiles(ctx: Ctx) -> dict[str, object]:
    return _listing(ctx.registry)


@router.post("/reload")
def reload_profiles(ctx: Ctx) -> dict[str, object]:
    """Re-read both profile roots after the user changed them on the host."""
    ctx.registry.reload()
    after_registry_change(ctx)
    return _listing(ctx.registry)


@router.put("/active")
def set_active_profile(body: ActiveBody, ctx: Ctx) -> dict[str, object]:
    """Switch ``vault.yaml``'s ``active_profile``; the index rebuilds (01 12)."""
    registry = ctx.registry
    previous = registry.active_id()
    try:
        registry.set_active(body.profile_id)
    except ProfileInvalidError as error:
        raise _invalid(error) from error
    except PluginTrustRequiredError as error:
        files = _files_json(error.trust.files)
        raise ApiError(
            ErrorCode.PLUGIN_TRUST_REQUIRED, details={"files": files}
        ) from error
    active = registry.active_id()
    ctx.hub.publish_profiles_changed(active)
    rebuilding = active != previous and start_index_rebuild(ctx)
    status = ctx.status_payload()
    if rebuilding:
        status["index"] = INDEX_BUILDING
    _publish_status(ctx, status)
    return {"active": active, "status": status}


# --- routes: one profile ------------------------------------------------------------


@router.get("/{profile_id}")
def get_profile(profile_id: str, ctx: Ctx) -> dict[str, object]:
    registry = ctx.registry
    info = _info(registry, profile_id)
    return {**info, "profile": _snapshot_json(registry, profile_id)}


@router.post("/{profile_id}/clone", status_code=CREATED)
def clone_profile(profile_id: str, body: CloneBody, ctx: Ctx) -> dict[str, object]:
    """Copy a pack byte for byte under ``new_id`` in the user root (01 11)."""
    ctx.registry.clone(profile_id, body.new_id, body.name)
    after_registry_change(ctx)
    return _info(ctx.registry, body.new_id)


@router.get("/{profile_id}/files")
def list_files(profile_id: str, ctx: Ctx) -> dict[str, object]:
    files = ctx.registry.list_files(profile_id)
    return {"items": [item.model_dump(mode="json") for item in files]}


@router.get("/{profile_id}/file")
def read_file(profile_id: str, path: Annotated[str, Query()], ctx: Ctx) -> JSONResponse:
    """``profile.yaml`` or a template; plugin sources are 403 (01 11)."""
    registry = ctx.registry
    text, sha256 = registry.read_file(profile_id, path)
    editable = _report(registry, profile_id).source == USER_SOURCE
    body = {"path": path, "text": text, "sha256": sha256, "editable": editable}
    return JSONResponse(body, headers=_etag(sha256))


@router.put("/{profile_id}/file")
def save_file(
    profile_id: str,
    path: Annotated[str, Query()],
    body: FileBody,
    ctx: Ctx,
    if_match: Annotated[str | None, Depends(optional_if_match)],
) -> JSONResponse:
    """Save after both validation stages; ``If-Match`` for an existing file."""
    try:
        report = ctx.registry.save_file(profile_id, path, body.text, if_match=if_match)
    except ProfileInvalidError as error:
        raise _invalid(error) from error
    except ProfileWriteConflictError as error:
        raise _write_conflict(error) from error
    after_registry_change(ctx)
    sha256 = sha256_hex(body.text.encode("utf-8"))
    payload = {
        "path": path,
        "sha256": sha256,
        "report": report.model_dump(mode="json"),
    }
    return JSONResponse(payload, headers=_etag(sha256))


@router.post("/{profile_id}/validate")
def validate_profile(
    profile_id: str, body: ValidateBody, ctx: Ctx
) -> dict[str, object]:
    """Both stages with ``files`` as unsaved drafts over the files on disk."""
    report = ctx.registry.validate(profile_id, body.files)
    return report.model_dump(mode="json")


@router.get("/{profile_id}/plugins")
def plugin_trust(profile_id: str, ctx: Ctx) -> dict[str, object]:
    return ctx.registry.trust_status(profile_id).model_dump(mode="json")


@router.post("/{profile_id}/trust")
def confirm_trust(profile_id: str, body: TrustBody, ctx: Ctx) -> dict[str, object]:
    """Record the shown plugin files; a changed list is 409 (01 11)."""
    shown = [PluginFile(path=item.path, sha256=item.sha256) for item in body.files]
    try:
        trust = ctx.registry.confirm_trust(profile_id, shown)
    except PluginFilesChangedError as error:
        files = _files_json(error.files)
        raise ApiError(
            ErrorCode.PLUGIN_FILES_CHANGED, details={"files": files}
        ) from error
    ctx.hub.publish_profiles_changed(ctx.registry.active_id())
    return trust.model_dump(mode="json")
