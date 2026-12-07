"""Templates: forms, link options, render preview, render, validate (docs 05 3.4).

The single-note flow lives in ``backend.core.note_creation`` (03 2.2); these
routes shape its requests and results. The batch import routes of 05 3.4
(``/batch/preview``, ``/batch``) call ``backend.core.batch_import`` (03 2.3);
their previews live in one ``BatchPreviewStore`` per application, registered in
``ctx.services`` on first use.

``main.py`` registers ``router`` behind ``require_vault_ready``.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import JSONResponse
from pydantic import Field

from backend.api.deps import (
    ActiveProfile,
    Ctx,
    IndexerDep,
    RequestModel,
    WriterDep,
    WriteSource,
    optional_if_match,
    write_source,
)
from backend.api.errors import ApiError, ErrorCode
from backend.app_context import AppContext, ServiceAlreadyRegisteredError, ServiceKey
from backend.core.batch_import import (
    MAX_UPLOAD_BYTES,
    BatchImportError,
    BatchImportService,
    BatchPreviewStore,
    ImportFormat,
)
from backend.core.batch_import import ORIGIN_DETAIL as BATCH_ORIGIN_DETAIL
from backend.core.filter_expr import FilterError, parse_filter
from backend.core.guardrails import WriteOrigin
from backend.core.knap_runner import KnapDiagnostic, KnapError, KnapOutputError
from backend.core.note_creation import (
    ORIGIN_DETAIL,
    EntityForm,
    FormRef,
    LinkOptions,
    NoteCreationError,
    NoteCreator,
    RenderPreview,
    RenderRequest,
    RenderResult,
    default_value,
    name_token_keys,
    resolve_form,
)
from backend.core.note_file import decode_note
from backend.core.paths import VaultPathError, resolve_vault_path
from backend.core.profile_model import EntityDef, FieldDef, ProfileSnapshot
from backend.core.vault_indexer import Indexer
from backend.core.vault_writer import VaultWriter, WriteConflictError, sha256_hex
from backend.plugin_api import JsonValue

router = APIRouter(prefix="/api/templates", tags=["templates"])

RENDER_SOURCE: Final = write_source(WriteOrigin.HUMAN_EDIT, ORIGIN_DETAIL)
BATCH_SOURCE: Final = write_source(WriteOrigin.HUMAN_TRIGGERED, BATCH_ORIGIN_DETAIL)
BATCH_PREVIEWS: Final = ServiceKey("batch_previews", BatchPreviewStore)
FORMAT_BY_SUFFIX: Final[Mapping[str, ImportFormat]] = {
    ".csv": "csv",
    ".json": "json",
    ".bib": "bibtex",
}
IMPORT_FORMATS: Final[frozenset[str]] = frozenset({"csv", "json", "bibtex", "csl_json"})
DEFAULT_OPTIONS_LIMIT: Final = 50
MAX_OPTIONS_LIMIT: Final = 500
ERROR_SEVERITY: Final = "error"
WIDGETS: Final[Mapping[str, str]] = {
    "text": "text",
    "enum": "select",
    "path": "path",
    "date": "date",
    "datetime": "datetime",
    "number": "number",
    "bool": "tristate",
    "link": "note",
    "link_list": "notes",
    "list": "list",
}
"""Form widget of each field type (01 3.1 table)."""


# --- request bodies ---------------------------------------------------------------


class FormRefBody(RequestModel):
    kind: Literal["entity", "action"]
    id: str

    def ref(self) -> FormRef:
        return FormRef(self.kind, self.id)


class LinkOptionsBody(RequestModel):
    form: FormRefBody
    field: str
    values: dict[str, object] = Field(default_factory=dict)
    q: str | None = None
    limit: int = Field(default=DEFAULT_OPTIONS_LIMIT, ge=1, le=MAX_OPTIONS_LIMIT)


class RenderBody(RequestModel):
    form: FormRefBody
    name: str | None = None
    values: dict[str, object] = Field(default_factory=dict)
    target: str | None = None

    def request(self) -> RenderRequest:
        values: dict[str, JsonValue] = dict(self.values)  # type: ignore[arg-type]
        return RenderRequest(
            self.form.ref(), values, name=self.name, target=self.target
        )


class ValidateBody(RequestModel):
    text: str


class BatchCommitBody(RequestModel):
    job_id: str
    skip_invalid: bool = False


# --- JSON shapes ------------------------------------------------------------------


def localized(value: object) -> dict[str, str]:
    """``LocalizedText`` in a response is always ``{ko, en}`` (05 1.1)."""
    if isinstance(value, str):
        return {"ko": value, "en": value}
    dump = getattr(value, "model_dump", None)
    data = dump(mode="json") if callable(dump) else {}
    return {"ko": str(data.get("ko", "")), "en": str(data.get("en", ""))}


def _enum_values(entity: EntityDef, declared: FieldDef) -> list[dict[str, object]]:
    labels = {
        item.value: item.label
        for item in declared.values or ()
        if not isinstance(item, str) and item.label is not None
    }
    return [
        {"value": value, "label": localized(labels.get(value, value))}
        for value in entity.allowed_values(declared.key)
    ]


def _has_variables(expression: str | None) -> bool:
    if expression is None:
        return False
    try:
        return bool(parse_filter(expression).variable_names)
    except FilterError:
        return False


def _link_to(declared: FieldDef) -> list[str] | str | None:
    link_to = declared.link_to
    return list(link_to) if isinstance(link_to, tuple) else link_to


def form_field(
    entity: EntityDef, declared: FieldDef, tokens: frozenset[str]
) -> dict[str, object]:
    """``FormField`` of docs 05 3.4."""
    return {
        "key": declared.key,
        "type": declared.type,
        "label": localized(declared.label or declared.key),
        "required": declared.key in entity.required_fields,
        "required_when": declared.required_when,
        "name_token": declared.key in tokens,
        "widget": WIDGETS[declared.type],
        "values": _enum_values(entity, declared) if declared.type == "enum" else None,
        "unit": declared.unit,
        "link_to": _link_to(declared),
        "default": default_value(declared),
        "dynamic_options": _has_variables(declared.options_filter),
        "dynamic_default": declared.default_query is not None,
    }


def form_schema(form: EntityForm) -> dict[str, object]:
    """``FormSchema`` of docs 05 3.4."""
    entity = form.entity
    tokens = name_token_keys(entity)
    name_input = (
        {"example": entity.id_example, "pattern": entity.id_pattern}
        if form.name_input
        else None
    )
    target = (
        {"entity": form.entity_type, "filter": form.target_filter}
        if form.action == "patch"
        else None
    )
    return {
        "form": {"kind": form.ref.kind, "id": form.ref.id},
        "action": form.action,
        "entity": form.entity_type,
        "title": localized(form.title),
        "name_input": name_input,
        "target": target,
        "fields": [form_field(entity, item, tokens) for item in form.fields],
    }


def templates_listing(profile: ProfileSnapshot) -> dict[str, object]:
    return {
        "profile_id": profile.id,
        "entities": [
            {
                "type": type_name,
                "label": localized(entity.label),
                "template": entity.template,
                "quick_capture": entity.quick_capture,
                "name_input": entity.filename_template is None,
            }
            for type_name, entity in profile.entities.items()
        ],
        "quick_actions": [
            {
                "id": action.id,
                "title": localized(action.title),
                "action": action.action,
                "entity": action.entity,
            }
            for action in profile.quick_actions
        ],
    }


def _options_payload(options: LinkOptions) -> dict[str, object]:
    return {
        "options": [dataclasses.asdict(item) for item in options.options],
        "preferred": list(options.preferred),
        "default": options.default,
    }


def _preview_payload(preview: RenderPreview) -> dict[str, object]:
    return {
        "name": preview.name,
        "path": preview.path,
        "text": preview.text,
        "filled_keys": list(preview.filled_keys),
        "auto_filled": list(preview.auto_filled),
        "warnings": list(preview.warnings),
    }


def _result_payload(result: RenderResult) -> dict[str, object]:
    return {
        "op": result.op,
        "path": result.path,
        "name": result.name,
        "sha256": result.sha256,
        "filled_keys": list(result.filled_keys),
        "auto_filled": list(result.auto_filled),
        "warnings": list(result.warnings),
    }


def _diagnostic(item: KnapDiagnostic) -> dict[str, object]:
    return dataclasses.asdict(item)


# --- errors -----------------------------------------------------------------------


def _knap_error(error: KnapError) -> ApiError:
    if isinstance(error, KnapOutputError):
        details: dict[str, object] = {"reason": error.reason, "key": error.key}
    else:
        details = {"diagnostics": [_diagnostic(d) for d in error.diagnostics]}
    return ApiError(error.code, details=details)


def _current_note(writer: VaultWriter, path: str) -> dict[str, object] | None:
    """``current: {sha256, text}`` of a ``write_conflict`` (05 1.3)."""
    try:
        resolved = resolve_vault_path(path, purpose="read", config=writer.paths)
        data = resolved.abs_path.read_bytes()
        return {"sha256": sha256_hex(data), "text": decode_note(data)}
    except (OSError, ValueError, VaultPathError):
        return None


def _conflict_error(error: WriteConflictError, writer: VaultWriter) -> ApiError:
    return ApiError(
        ErrorCode.WRITE_CONFLICT,
        details={
            "path": error.path,
            "expected_sha256": error.expected_sha256,
            "actual_sha256": error.actual_sha256,
            "actual_mtime": error.actual_mtime,
            "current": (
                _current_note(writer, error.path)
                if error.actual_sha256 is not None
                else None
            ),
        },
    )


@contextmanager
def _translated(writer: VaultWriter | None = None) -> Iterator[None]:
    """Form and knap errors with their details; the rest goes to ``errors.py``."""
    try:
        yield
    except NoteCreationError as error:
        raise ApiError(error.code, details=error.details) from error
    except KnapError as error:
        raise _knap_error(error) from error
    except WriteConflictError as error:
        if writer is None:
            raise
        raise _conflict_error(error, writer) from error


@contextmanager
def _batch_errors() -> Iterator[None]:
    """Batch import errors carry their 05 1.2 code and details."""
    try:
        yield
    except BatchImportError as error:
        raise ApiError(error.code, details=error.details) from error


# --- dependencies -----------------------------------------------------------------


def require_knap(ctx: Ctx) -> AppContext:
    """503 ``knap_unavailable`` when the start-up probe found no usable knap."""
    if not ctx.tools.knap:
        raise ApiError(ErrorCode.KNAP_UNAVAILABLE)
    return ctx


KnapCtx = Annotated[AppContext, Depends(require_knap)]


def note_creator(ctx: AppContext, indexer: Indexer) -> NoteCreator:
    writer = ctx.writer
    if writer is None:
        raise ApiError(ErrorCode.VAULT_NOT_READY, details={"vault": "unavailable"})
    return NoteCreator(
        registry=ctx.registry, knap=ctx.knap, indexer=indexer, writer=writer
    )


# --- routes -----------------------------------------------------------------------


@router.get("")
def list_templates(profile: ActiveProfile) -> dict[str, object]:
    """Entities and quick actions of the active profile."""
    return templates_listing(profile)


@router.get("/form")
def get_form(
    profile: ActiveProfile,
    kind: Annotated[Literal["entity", "action"], Query()],
    id: Annotated[str, Query()],
) -> dict[str, object]:
    with _translated():
        return form_schema(resolve_form(profile, FormRef(kind, id)))


@router.post("/link-options")
def link_options(
    body: LinkOptionsBody, ctx: Ctx, _: ActiveProfile, indexer: IndexerDep
) -> dict[str, object]:
    creator = note_creator(ctx, indexer)
    values: dict[str, JsonValue] = dict(body.values)  # type: ignore[arg-type]
    with _translated():
        options = creator.link_options(
            body.form.ref(), body.field, values, q=body.q, limit=body.limit
        )
    return _options_payload(options)


@router.post("/preview")
def preview(
    body: RenderBody, ctx: KnapCtx, _: ActiveProfile, indexer: IndexerDep
) -> dict[str, object]:
    """Steps 1-4 of 03 2.2; nothing is written."""
    creator = note_creator(ctx, indexer)
    with _translated():
        return _preview_payload(creator.preview(body.request()))


@router.post("/render")
def render(
    body: RenderBody,
    ctx: KnapCtx,
    _: ActiveProfile,
    indexer: IndexerDep,
    writer: WriterDep,
    source: Annotated[WriteSource, Depends(RENDER_SOURCE)],
    if_match: Annotated[str | None, Depends(optional_if_match)],
) -> JSONResponse:
    """Create one note (201) or patch one with a quick action (200, ``If-Match``)."""
    creator = note_creator(ctx, indexer)
    request = body.request()
    with _translated(writer):
        patching = creator.form(request.form).action == "patch"
        if patching and if_match is None:
            raise ApiError(ErrorCode.PRECONDITION_REQUIRED)
        result = creator.render(
            request, if_match=if_match, origin_detail=source.origin_detail
        )
    status = 200 if patching else 201
    return JSONResponse(_result_payload(result), status_code=status)


@router.post("/validate")
def validate(body: ValidateBody, ctx: KnapCtx) -> dict[str, object]:
    """``knap validate`` of editor text; template errors are diagnostics."""
    with _translated():
        diagnostics = ctx.knap.validate_text(body.text)
    return {
        "valid": not any(d.severity == ERROR_SEVERITY for d in diagnostics),
        "diagnostics": [_diagnostic(item) for item in diagnostics],
    }


# --- batch import (03 2.3) ----------------------------------------------------------


def batch_previews(ctx: AppContext) -> BatchPreviewStore:
    """The application's preview store, registered on first use."""
    store = ctx.services.find(BATCH_PREVIEWS)
    if store is not None:
        return store
    try:
        ctx.services.register(
            BATCH_PREVIEWS, BatchPreviewStore.for_state(ctx.settings.state_path)
        )
    except ServiceAlreadyRegisteredError:
        pass
    return ctx.services.get(BATCH_PREVIEWS)


def batch_service(
    ctx: AppContext, indexer: Indexer, writer: VaultWriter | None = None
) -> BatchImportService:
    writer = writer or ctx.writer
    if writer is None:
        raise ApiError(ErrorCode.VAULT_NOT_READY, details={"vault": "unavailable"})
    return BatchImportService(
        registry=ctx.registry,
        knap=ctx.knap,
        indexer=indexer,
        writer=writer,
        store=batch_previews(ctx),
        raw_root=ctx.settings.raw_data_path,
    )


def _param_invalid(field: str, message: str) -> ApiError:
    return ApiError(ErrorCode.PARAM_INVALID, message, details={"field": field})


def _import_format(requested: str | None, filename: str | None) -> ImportFormat:
    """The form's ``format``, else the one of the file name's extension."""
    if requested:
        if requested not in IMPORT_FORMATS:
            raise _param_invalid("format", f"unknown format {requested!r}")
        return requested  # type: ignore[return-value]
    suffix = Path(filename or "").suffix.lower()
    found = FORMAT_BY_SUFFIX.get(suffix)
    if found is None:
        raise _param_invalid("format", "give a format or a .csv, .json or .bib file")
    return found


def _column_map(text: str | None) -> dict[str, str | None] | None:
    """``column_map`` is a JSON object of column name to field key or null."""
    if text is None or not text.strip():
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise _param_invalid("column_map", "column_map is not JSON") from error
    valid = isinstance(data, dict) and all(
        isinstance(value, str | None) for value in data.values()
    )
    if not valid:
        raise _param_invalid("column_map", "column_map maps columns to keys or null")
    return {str(key): value for key, value in data.items()}


def _read_upload(file: UploadFile) -> bytes:
    """At most one byte more than the limit, so the service can refuse it."""
    return file.file.read(MAX_UPLOAD_BYTES + 1)


@router.post("/batch/preview")
def batch_preview(
    ctx: KnapCtx,
    _: ActiveProfile,
    indexer: IndexerDep,
    file: Annotated[UploadFile, File()],
    entity: Annotated[str | None, Form()] = None,
    format: Annotated[str | None, Form()] = None,
    column_map: Annotated[str | None, Form()] = None,
) -> dict[str, object]:
    """Steps 1-7 of 03 2.3: check, map, convert, name and stage; nothing is written."""
    upload_format = _import_format(format, file.filename)
    mapping = _column_map(column_map)
    service = batch_service(ctx, indexer)
    upload = _read_upload(file)
    with _batch_errors(), _translated():
        preview = service.preview(
            entity, upload, format=upload_format, column_map=mapping
        )
    return preview.to_dict()


@router.post("/batch", dependencies=[Depends(BATCH_SOURCE)])
def batch_commit(
    body: BatchCommitBody,
    ctx: KnapCtx,
    _: ActiveProfile,
    indexer: IndexerDep,
    writer: WriterDep,
) -> dict[str, object]:
    """Create the ``ok`` rows of a preview in one batch and one commit (200).

    The batch is written as ``human_triggered`` / ``api:templates.batch``. A
    preview commits once: a second or concurrent commit answers 404
    ``import_expired``; a commit that stops after creating some rows answers 409
    ``batch_partially_committed`` with ``{batch_id, created, cause}``.
    """
    service = batch_service(ctx, indexer, writer)
    with _batch_errors(), _translated(writer):
        result = service.commit(body.job_id, skip_invalid=body.skip_invalid)
    return result.to_dict()
