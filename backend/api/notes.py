"""Notes, search and pending files (docs 05 3.2).

The prefix is ``/api`` because the section owns ``/api/notes/*``,
``/api/search`` and ``/api/pending/*``.

Every write opens a ``human_edit`` batch on ``VaultWriter`` with the
``origin_detail`` of docs 05 1.5; no route writes a file itself. Paths for writes
go to the writer unresolved, so its path refusals are audited (docs 02 5). Reads
resolve with ``resolve_vault_path`` and open the file without following a
symlink.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field

from backend.api.deps import (
    IndexerDep,
    ReadyCtx,
    RequestModel,
    WriterDep,
    WriteSource,
    if_match,
    write_source,
)
from backend.api.errors import ApiError, ErrorCode
from backend.app_context import ATTACHMENTS_ROLE, AppContext
from backend.core.clock import now_local
from backend.core.guardrails import EffectivePolicy, PolicyLoadError, WriteOrigin
from backend.core.lineage_service import LineageService
from backend.core.note_file import (
    BODY_SHA256_KEY,
    DELETE,
    GENERATED_BY_KEY,
    LIST_FIELD_TYPES,
    STRING_FIELD_TYPES,
    UNCERTAIN,
    FrontmatterPatchError,
    NoteEncodingError,
    ParsedNote,
    PatchErrorCode,
    PatchValue,
    body_sha256,
    decode_note,
    is_body_sha256,
    is_empty_value,
    parse_note,
)
from backend.core.paths import (
    ResolvedPath,
    VaultPathConfig,
    VaultPathError,
    extension_of,
    resolve_vault_path,
    to_nfc,
)
from backend.core.profile_model import (
    EntityDef,
    EnumValue,
    FieldDef,
    LocalizedText,
)
from backend.core.profile_registry import ProfileRegistry
from backend.core.vault_state import PendingNotFoundError
from backend.core.vault_writer import WriteConflictError, WriteResult

router = APIRouter(prefix="/api", tags=["notes"])

NOTE_EXT: Final = ".md"
CANVAS_EXT: Final = ".canvas"
NOTE_EXTS: Final = frozenset({NOTE_EXT})
TRASHABLE_EXTS: Final = frozenset({NOTE_EXT, CANVAS_EXT})
TRASH_DIRNAME: Final = ".trash"
SEPARATOR: Final = "/"
LIST_SEPARATOR: Final = ","
UTF16: Final = "utf-16-le"
UTF16_UNIT_BYTES: Final = 2

TREE_KIND_NAMES: Final = ("md", "canvas", "attachment")
DEFAULT_TREE_KINDS: Final = "md,canvas"
SEARCH_QUERY_MAX_CHARS: Final = 200
SEARCH_DEFAULT_LIMIT: Final = 20
SEARCH_MAX_LIMIT: Final = 100
NAMES_DEFAULT_LIMIT: Final = 20
NAMES_MAX_LIMIT: Final = 50
STATUS_KEY: Final = "status"
WIKILINK_OPEN: Final = "[["
WIKILINK_CLOSE: Final = "]]"
LINK_DISPLAY_MARK: Final = "|"
LINK_SUBPATH_MARK: Final = "#"

QUERY_LOC: Final = ("query", "path")
BODY_LOC: Final = ("body", "path")

# A property the patcher cannot rewrite in place; fixed in the raw editor (02 2.2).
ISSUE_REFUSALS: Final[Mapping[str, PatchErrorCode]] = {
    "nested": "target_nested",
    "unquoted_wikilink": "target_nested",
    "multiline": "target_multiline",
}

FieldTypeName = Literal[
    "text",
    "number",
    "date",
    "datetime",
    "bool",
    "enum",
    "link",
    "link_list",
    "list",
    "path",
    "unsupported",
]
PropertyScalar = str | int | float | bool
PropertyInput = PropertyScalar | list[PropertyScalar] | None

SaveSource = Annotated[
    WriteSource, Depends(write_source(WriteOrigin.HUMAN_EDIT, "api:notes.save"))
]
PropertiesSource = Annotated[
    WriteSource, Depends(write_source(WriteOrigin.HUMAN_EDIT, "api:notes.properties"))
]
CreateSource = Annotated[
    WriteSource, Depends(write_source(WriteOrigin.HUMAN_EDIT, "api:notes.create"))
]
TrashSource = Annotated[
    WriteSource, Depends(write_source(WriteOrigin.HUMAN_EDIT, "api:notes.trash"))
]
IfMatch = Annotated[str, Depends(if_match)]
PathQuery = Annotated[str, Query()]


# --- request bodies -------------------------------------------------------------------


class SaveBody(RequestModel):
    text: str


class PropertySet(RequestModel):
    key: str
    value: PropertyInput
    type: FieldTypeName | None = None


class PropertiesPatch(RequestModel):
    set: list[PropertySet] = Field(default_factory=list)
    remove: list[str] = Field(default_factory=list)


class CreateBody(RequestModel):
    path: str
    text: str = ""


class TrashBody(RequestModel):
    path: str


# --- shared vault helpers (also used by attachments.py) -------------------------------


@dataclass(frozen=True)
class FileBytes:
    """The bytes of one vault file and its ``fstat`` at the time they were read."""

    data: bytes
    size: int
    mtime: float
    mtime_ns: int

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def vault_path_config(ctx: AppContext) -> VaultPathConfig:
    """The writer's path configuration, or one built the same way (02 1.1)."""
    if ctx.writer is not None:
        return ctx.writer.paths
    return VaultPathConfig(
        root=ctx.settings.vault_path,
        attachment_dirs=tuple(ctx.registry.role_paths(ATTACHMENTS_ROLE)),
    )


def resolve_for_read(ctx: AppContext, path: str) -> ResolvedPath:
    """``resolve_vault_path(purpose="read")``; refusals are ``VaultPathError``."""
    return resolve_vault_path(path, purpose="read", config=vault_path_config(ctx))


def read_vault_file(resolved: ResolvedPath) -> FileBytes:
    """Read a resolved file; the last component is opened with ``O_NOFOLLOW``."""
    try:
        fd = os.open(resolved.abs_path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise VaultPathError("path_not_found", resolved.rel) from None
    except OSError as error:
        if error.errno != errno.ELOOP:
            raise
        raise VaultPathError("path_symlink", resolved.rel) from None
    with open(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        data = handle.read()
    return FileBytes(data, info.st_size, info.st_mtime, info.st_mtime_ns)


def local_mtime(seconds: float) -> str:
    """A file time as ISO-8601 with the offset of the app clock's zone (05 1.1)."""
    zone = now_local().tzinfo
    return datetime.fromtimestamp(seconds, tz=zone).isoformat(timespec="seconds")


def path_ext(path: str) -> str:
    """Lower-case extension with the dot of the request path's last component."""
    return extension_of(to_nfc(path).rsplit(SEPARATOR, 1)[-1])


def note_name(rel: str) -> str:
    basename = rel.rsplit(SEPARATOR, 1)[-1]
    if basename.lower().endswith(NOTE_EXT):
        return basename[: -len(NOTE_EXT)]
    return basename


def split_list(value: str | None) -> tuple[str, ...]:
    """A comma-separated query value (the browser joins arrays with ``,``)."""
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(LIST_SEPARATOR) if item.strip())


def _validation_error(loc: Sequence[str], message: str) -> ApiError:
    return ApiError(
        ErrorCode.VALIDATION_ERROR,
        message,
        details={"errors": [{"loc": list(loc), "msg": message, "type": "value_error"}]},
    )


def require_ext(
    path: str, allowed: Collection[str], loc: Sequence[str], refused: Collection[str]
) -> None:
    """422 when ``path`` names a file kind another route owns (``refused``).

    Extensions in neither set are left to the resolver or the writer, which answer
    with their own path codes (``ext_not_writable``).
    """
    ext = path_ext(path)
    if ext not in allowed and ext in refused:
        kinds = " or ".join(sorted(allowed))
        raise _validation_error(loc, f"The path must name a {kinds} file.")


def _writable_exts(ctx: AppContext) -> frozenset[str]:
    config = vault_path_config(ctx)
    return config.writable_anywhere | config.writable_in_attachments


def _require_note_path(ctx: AppContext, path: str, loc: Sequence[str]) -> None:
    require_ext(path, NOTE_EXTS, loc, _writable_exts(ctx) | {NOTE_EXT})


def _utf16_length(text: str) -> int:
    """Length in UTF-16 code units, the unit of JavaScript string offsets."""
    return len(text.encode(UTF16)) // UTF16_UNIT_BYTES


# --- parsing with the profile's declared types ----------------------------------------


@dataclass(frozen=True)
class TypedNote:
    """A parsed note read with its entity's field types (02 2.2)."""

    note: ParsedNote
    entity: tuple[str, EntityDef] | None


def _field_types(entity: EntityDef) -> dict[str, str]:
    return {item.key: item.type for item in entity.fields}


def parse_typed(registry: ProfileRegistry, text: str) -> TypedNote:
    note = parse_note(text)
    note_type = note.note_type
    found = registry.entity_for_type(note_type) if note_type is not None else None
    if found is None:
        return TypedNote(note, None)
    return TypedNote(note.with_types(_field_types(found[1])), found)


# --- payloads -------------------------------------------------------------------------


def localized(text: LocalizedText | None, fallback: str) -> dict[str, str]:
    """``LocalizedText`` is always ``{ko, en}`` in responses (05 1.1)."""
    if text is None:
        return {"ko": fallback, "en": fallback}
    if isinstance(text, str):
        return {"ko": text, "en": text}
    return {"ko": text.ko, "en": text.en}


def _enum_value(item: str | EnumValue) -> object:
    if isinstance(item, str):
        return item
    label = localized(item.label, item.value) if item.label is not None else None
    return {"value": item.value, "label": label, "file_label": item.file_label}


def _enum_values(field: FieldDef, entity: EntityDef) -> list[object] | None:
    if field.key == STATUS_KEY and entity.status_enum is not None:
        return list(entity.status_enum)
    if field.values is None:
        return None
    return [_enum_value(item) for item in field.values]


def field_def_payload(field: FieldDef, entity: EntityDef) -> dict[str, object]:
    """``FieldDef`` of 01 2.4; ``status`` takes ``status_enum`` as its values."""
    payload: dict[str, object] = field.model_dump(mode="json", by_alias=True)
    payload["label"] = localized(field.label, field.key)
    payload["values"] = _enum_values(field, entity)
    return payload


def _entity_payload(
    found: tuple[str, EntityDef] | None, note_type: str | None
) -> dict[str, object] | None:
    if found is None or note_type is None:
        return None
    profile_id, entity = found
    return {
        "profile_id": profile_id,
        "type": note_type,
        "label": localized(entity.label, note_type),
        "fields": [field_def_payload(item, entity) for item in entity.fields],
    }


def _path_class(policy: EffectivePolicy, rel: str) -> str | None:
    try:
        path_class = policy.classify(rel)
    except PolicyLoadError:
        return None
    return str(path_class) if path_class is not None else None


def _max_note_bytes(policy: EffectivePolicy) -> int | None:
    try:
        return policy.limits.max_note_bytes
    except PolicyLoadError:
        return None


def _is_edited(note: ParsedNote) -> bool:
    """The body hash check of 02 chapter 4."""
    stamp = note.get(BODY_SHA256_KEY)
    if stamp is None or not is_body_sha256(stamp.value):
        return True
    return body_sha256(note.body) != stamp.value


def _generated_payload(
    ctx: AppContext, rel: str, note: ParsedNote
) -> dict[str, object] | None:
    generated_by = note.get(GENERATED_BY_KEY)
    if (
        generated_by is None
        or not isinstance(generated_by.value, str)
        or is_empty_value(generated_by.value)
    ):
        return None
    entry = ctx.vault_state.pending.get_for_path(rel)
    pending_id = entry.id if entry is not None and not entry.dismissed else None
    return {
        "generated_by": generated_by.value,
        "edited": _is_edited(note),
        "pending_id": pending_id,
    }


def _note_doc(
    ctx: AppContext, resolved: ResolvedPath, file: FileBytes
) -> dict[str, object]:
    """``NoteDoc`` of 05 3.2."""
    base: dict[str, object] = {
        "path": resolved.rel,
        "name": note_name(resolved.rel),
        "sha256": file.sha256,
        "mtime": local_mtime(file.mtime),
        "size": file.size,
        "path_class": _path_class(ctx.policy, resolved.rel),
    }
    try:
        text = decode_note(file.data)
    except NoteEncodingError:
        return base | {
            "text": None,
            "body_offset": None,
            "fm_state": "error",
            "fm_error": NoteEncodingError.code,
            "type": None,
            "properties": [],
            "entity": None,
            "generated": None,
            "read_only": NoteEncodingError.code,
        }
    typed = parse_typed(ctx.registry, text)
    note = typed.note
    limit = _max_note_bytes(ctx.policy)
    too_large = limit is not None and file.size > limit
    return base | {
        "text": None if too_large else text,
        "body_offset": None if too_large else _utf16_length(text[: note.body_offset]),
        "fm_state": note.fm_state,
        "fm_error": note.fm_error,
        "type": note.note_type,
        "properties": [prop.to_dict() for prop in note.properties],
        "entity": _entity_payload(typed.entity, note.note_type),
        "generated": _generated_payload(ctx, resolved.rel, note),
        "read_only": "too_large" if too_large else None,
    }


def _set_etag(response: Response, sha256: str) -> None:
    response.headers["ETag"] = f'"{sha256}"'


@dataclass(frozen=True)
class SavedNote:
    payload: dict[str, object]
    note: ParsedNote | None


def _saved_note(ctx: AppContext, result: WriteResult, response: Response) -> SavedNote:
    """``SaveResult`` of 05 3.2, read back from disk after the write."""
    file = read_vault_file(resolve_for_read(ctx, result.path))
    sha256 = result.after_sha256 or file.sha256
    try:
        note: ParsedNote | None = parse_typed(ctx.registry, decode_note(file.data)).note
    except NoteEncodingError:
        note = None
    _set_etag(response, sha256)
    payload: dict[str, object] = {
        "path": result.path,
        "name": note_name(result.path),
        "sha256": sha256,
        "mtime": local_mtime(file.mtime),
        "changed": result.changed,
        "fm_state": note.fm_state if note is not None else "error",
        "fm_error": note.fm_error if note is not None else NoteEncodingError.code,
    }
    return SavedNote(payload, note)


# --- write conflicts with the current content (05 1.3) --------------------------------


def _existing_file(ctx: AppContext, path: str) -> tuple[ResolvedPath, FileBytes] | None:
    """The file a write targets, or ``None`` when the writer will refuse the path."""
    try:
        resolved = resolve_for_read(ctx, path)
        return resolved, read_vault_file(resolved)
    except VaultPathError:
        return None


def current_content(file: FileBytes, ext: str) -> dict[str, object]:
    """``{sha256, text}``; a canvas carries the parsed ``document`` instead."""
    try:
        text: str | None = decode_note(file.data)
    except NoteEncodingError:
        text = None
    if ext != CANVAS_EXT:
        return {"sha256": file.sha256, "text": text}
    try:
        document = json.loads(text) if text is not None else None
    except ValueError:
        document = None
    return {"sha256": file.sha256, "document": document}


def conflict_error(ctx: AppContext, error: WriteConflictError) -> ApiError:
    """409 ``write_conflict`` with what is on disk now (``null`` once it is gone)."""
    existing = _existing_file(ctx, error.path)
    if existing is None:
        actual_sha256, actual_mtime, current = None, None, None
    else:
        resolved, file = existing
        actual_sha256 = file.sha256
        actual_mtime = local_mtime(file.mtime)
        current = current_content(file, resolved.ext)
    return ApiError(
        ErrorCode.WRITE_CONFLICT,
        "The file changed since it was read.",
        details={
            "path": error.path,
            "expected_sha256": error.expected_sha256,
            "actual_sha256": actual_sha256,
            "actual_mtime": actual_mtime,
            "current": current,
        },
    )


@contextmanager
def current_on_conflict(ctx: AppContext) -> Iterator[None]:
    try:
        yield
    except WriteConflictError as error:
        raise conflict_error(ctx, error) from None


# --- tree and read --------------------------------------------------------------------


def _tree_kinds(value: str) -> tuple[str, ...]:
    kinds = split_list(value)
    unknown = sorted(set(kinds) - set(TREE_KIND_NAMES))
    if unknown or not kinds:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            "Unknown tree kind.",
            details={
                "errors": [
                    {
                        "loc": ["query", "kinds"],
                        "msg": f"kinds are {', '.join(TREE_KIND_NAMES)}",
                        "type": "value_error",
                    }
                ]
            },
        )
    return kinds


def _with_title(item: Mapping[str, object]) -> dict[str, object]:
    """``title`` is a string in 05; a file without one shows its name."""
    payload = dict(item)
    if payload.get("title") is None:
        payload["title"] = payload["name"]
    return payload


@router.get("/notes/tree")
def note_tree(
    indexer: IndexerDep,
    kinds: Annotated[str, Query()] = DEFAULT_TREE_KINDS,
) -> dict[str, object]:
    tree = indexer.tree(kinds=_tree_kinds(kinds))
    return {
        "folders": tree.folders,
        "items": [_with_title(asdict(item)) for item in tree.items],
        "truncated": tree.truncated,
    }


@router.get("/notes/file")
def read_note(path: PathQuery, ctx: ReadyCtx, response: Response) -> dict[str, object]:
    resolved = resolve_for_read(ctx, path)
    if resolved.ext != NOTE_EXT:
        raise _validation_error(QUERY_LOC, "The path must name a .md note.")
    doc = _note_doc(ctx, resolved, read_vault_file(resolved))
    _set_etag(response, str(doc["sha256"]))
    return doc


# --- save, properties, create, trash --------------------------------------------------


@router.put("/notes/file")
def save_note(
    path: PathQuery,
    body: SaveBody,
    response: Response,
    ctx: ReadyCtx,
    writer: WriterDep,
    expected: IfMatch,
    source: SaveSource,
) -> dict[str, object]:
    _require_note_path(ctx, path, QUERY_LOC)
    existing = _existing_file(ctx, path)
    if existing is not None:
        decode_note(existing[1].data)  # 422 encoding: such a note stays read-only
    with current_on_conflict(ctx):
        with writer.batch(source.origin, source.origin_detail, f"save {path}") as batch:
            result = batch.overwrite(
                path, body.text, if_match=expected, envelope="keep"
            )
    return _saved_note(ctx, result, response).payload


def _json_type(value: PropertyInput) -> str | None:
    """The type a value's JSON form implies for an undeclared key (05 3.2)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, list):
        return "list"
    if value.startswith(WIKILINK_OPEN) and value.endswith(WIKILINK_CLOSE):
        return "link"
    return "text"


def _fits_type(value: PropertyInput, field_type: str) -> bool:
    if value is None:
        return True
    if isinstance(value, list):
        return field_type in LIST_FIELD_TYPES and all(
            isinstance(item, str) for item in value
        )
    if isinstance(value, str) and to_nfc(value) == UNCERTAIN:
        return True
    if field_type == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    if field_type == "bool":
        return isinstance(value, bool)
    return field_type in STRING_FIELD_TYPES and isinstance(value, str)


def _require_patchable(note: ParsedNote, key: str) -> None:
    prop = note.get(key)
    if prop is not None and prop.issue in ISSUE_REFUSALS:
        raise FrontmatterPatchError(ISSUE_REFUSALS[prop.issue], key)


def _add_change(changes: dict[str, PatchValue], key: str, value: PatchValue) -> None:
    if key in changes:
        raise FrontmatterPatchError("invalid_key", key)
    changes[key] = value


def _property_changes(
    patch: PropertiesPatch, typed: TypedNote
) -> dict[str, PatchValue]:
    """``set`` and ``remove`` as patcher changes, typed declared → request → JSON."""
    declared = _field_types(typed.entity[1]) if typed.entity is not None else {}
    changes: dict[str, PatchValue] = {}
    for item in patch.set:
        key = to_nfc(item.key)
        _require_patchable(typed.note, key)
        requested = item.type if item.type != "unsupported" else None
        field_type = declared.get(key) or requested
        if field_type is not None and not _fits_type(item.value, field_type):
            raise FrontmatterPatchError("invalid_value", key)
        _add_change(changes, key, item.value)
    for name in patch.remove:
        key = to_nfc(name)
        _require_patchable(typed.note, key)
        _add_change(changes, key, DELETE)
    return changes


def _patch_target(
    ctx: AppContext, path: str, expected: str
) -> tuple[ResolvedPath, TypedNote] | None:
    """The note as the client saw it, checked before the writer patches it."""
    existing = _existing_file(ctx, path)
    if existing is None:
        return None
    resolved, file = existing
    if file.sha256 != expected:
        raise conflict_error(
            ctx,
            WriteConflictError(
                resolved.rel, expected, file.sha256, local_mtime(file.mtime)
            ),
        )
    typed = parse_typed(ctx.registry, decode_note(file.data))
    if typed.note.fm_error is not None:
        raise FrontmatterPatchError(typed.note.fm_error)
    return resolved, typed


@router.patch("/notes/properties")
def patch_properties(
    path: PathQuery,
    body: PropertiesPatch,
    response: Response,
    ctx: ReadyCtx,
    writer: WriterDep,
    expected: IfMatch,
    source: PropertiesSource,
) -> dict[str, object]:
    _require_note_path(ctx, path, QUERY_LOC)
    target = _patch_target(ctx, path, expected)
    changes: dict[str, PatchValue] = {}
    if target is not None:
        changes = _property_changes(body, target[1])
    with current_on_conflict(ctx):
        with writer.batch(
            source.origin, source.origin_detail, f"edit properties of {path}"
        ) as batch:
            result = batch.patch_frontmatter(path, changes, if_match=expected)
    saved = _saved_note(ctx, result, response)
    properties = saved.note.properties if saved.note is not None else ()
    return saved.payload | {"properties": [prop.to_dict() for prop in properties]}


@router.post("/notes", status_code=201)
def create_note(
    body: CreateBody,
    response: Response,
    ctx: ReadyCtx,
    writer: WriterDep,
    indexer: IndexerDep,
    source: CreateSource,
) -> dict[str, object]:
    """Exclusive creation; the basename must be unique in the vault (01 4)."""
    _require_note_path(ctx, body.path, BODY_LOC)
    with writer.batch(
        source.origin, source.origin_detail, f"create {body.path}"
    ) as batch:
        result = batch.create(body.path, body.text)
    saved = _saved_note(ctx, result, response)
    return saved.payload | {"filled_keys": list(result.filled_keys)}


def _listing(folder: Path) -> frozenset[str]:
    try:
        return frozenset(os.listdir(folder))
    except (FileNotFoundError, NotADirectoryError):
        return frozenset()


def _trashed_name(folder: Path, before: frozenset[str], sha256: str | None) -> str:
    """The name ``trash`` gave the file: the new entry of ``.trash/`` with its bytes."""
    added = sorted(_listing(folder) - before)
    for name in added:
        try:
            data = (folder / name).read_bytes()
        except OSError:
            continue
        if hashlib.sha256(data).hexdigest() == sha256:
            return to_nfc(name)
    return to_nfc(added[0]) if added else ""


@router.post("/notes/trash")
def trash_note(
    body: TrashBody,
    ctx: ReadyCtx,
    writer: WriterDep,
    expected: IfMatch,
    source: TrashSource,
) -> dict[str, object]:
    """Move a ``.md`` or ``.canvas`` to ``.trash/`` (D-30); there is no restore."""
    require_ext(body.path, TRASHABLE_EXTS, BODY_LOC, _writable_exts(ctx))
    trash_folder = writer.root / TRASH_DIRNAME
    before = _listing(trash_folder)
    with current_on_conflict(ctx):
        with writer.batch(
            source.origin, source.origin_detail, f"trash {body.path}"
        ) as batch:
            result = batch.trash(body.path, if_match=expected)
    name = _trashed_name(trash_folder, before, result.before_sha256)
    trashed = name or result.path.rsplit(SEPARATOR, 1)[-1]
    return {"path": result.path, "trashed_to": f"{TRASH_DIRNAME}{SEPARATOR}{trashed}"}


# --- search, names, links, resolve ----------------------------------------------------


@router.get("/search")
def search_notes(
    indexer: IndexerDep,
    q: Annotated[str, Query(min_length=1, max_length=SEARCH_QUERY_MAX_CHARS)],
    mode: Literal["all", "any"] = "all",
    types: str | None = None,
    folder: str | None = None,
    limit: Annotated[int, Query(ge=1, le=SEARCH_MAX_LIMIT)] = SEARCH_DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, object]:
    """Full-text search (02 9.4) as a paged list (05 1.4)."""
    result = indexer.search(
        to_nfc(q),
        mode=mode,
        limit=limit,
        offset=offset,
        types=split_list(types),
        folder=folder,
    )
    return {
        "items": [_with_title(asdict(hit)) for hit in result.hits],
        "total": result.total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/notes/names")
def suggest_names(
    indexer: IndexerDep,
    q: str,
    types: str | None = None,
    kind: Literal["note", "file", "any"] = "note",
    limit: Annotated[int, Query(ge=1, le=NAMES_MAX_LIMIT)] = NAMES_DEFAULT_LIMIT,
) -> dict[str, object]:
    hits = indexer.suggest_names(
        to_nfc(q), types=split_list(types), kind=kind, limit=limit
    )
    return {"items": [_with_title(asdict(hit)) for hit in hits]}


@router.get("/notes/links")
def note_links(
    path: PathQuery, ctx: ReadyCtx, indexer: IndexerDep
) -> dict[str, object]:
    links = indexer.links_of(resolve_for_read(ctx, path).rel)
    return {
        "outlinks": [asdict(item) for item in links.outlinks],
        "backlinks": [_with_title(asdict(item)) for item in links.backlinks],
        "truncated": links.truncated,
    }


def link_target_name(target: str) -> str:
    """The text inside ``[[ ]]`` without ``|display`` and ``#subpath``, NFC."""
    name = target.split(LINK_DISPLAY_MARK, 1)[0].split(LINK_SUBPATH_MARK, 1)[0]
    return to_nfc(name.strip())


@router.get("/notes/resolve")
def resolve_link(
    target: str,
    ctx: ReadyCtx,
    indexer: IndexerDep,
    source_note: Annotated[str | None, Query(alias="from")] = None,
) -> dict[str, object]:
    """Which file a wikilink opens; not finding one is a 200 (05 3.2)."""
    name = link_target_name(target)
    if not name:
        if source_note is None:
            return {"path": None, "ambiguous": False}
        return {"path": resolve_for_read(ctx, source_note).rel, "ambiguous": False}
    found = indexer.resolve_link(name)
    return {"path": found.path, "ambiguous": found.ambiguous}


# --- related slides, lineage summary, pending -----------------------------------------


@router.get("/notes/related-slides")
def related_slides(path: PathQuery, ctx: ReadyCtx) -> dict[str, object]:
    """Empty until the PPT importer and linker of Step 3 write their notes."""
    resolve_for_read(ctx, path)
    return {"items": []}


@router.get("/notes/lineage-summary")
def lineage_summary(
    path: PathQuery, ctx: ReadyCtx, indexer: IndexerDep
) -> dict[str, object]:
    """``LineageSummary``: computed by ``LineageService.summary`` (05 3.2, 01 5)."""
    resolved = resolve_for_read(ctx, path)
    if resolved.ext != NOTE_EXT:
        raise _validation_error(QUERY_LOC, "The path must name a .md note.")
    return LineageService(indexer, ctx.registry).summary(resolved.rel)


@router.get("/pending/{pending_id}")
def pending_detail(pending_id: str, ctx: ReadyCtx) -> dict[str, object]:
    """A blocked generated write next to the file on disk (02 chapter 4)."""
    try:
        item = ctx.vault_state.pending.get(pending_id)
    except PendingNotFoundError:
        raise ApiError(
            ErrorCode.PENDING_NOT_FOUND, details={"pending_id": pending_id}
        ) from None
    entry = item.entry
    existing = _existing_file(ctx, entry.path)
    current = None
    if existing is not None:
        current = current_content(existing[1], existing[0].ext)
    proposed = item.text
    return {
        "id": entry.id,
        "path": entry.path,
        "reason": entry.reason,
        "created_at": entry.created_at,
        "origin_detail": entry.origin_detail,
        "action": entry.action,
        "dismissed": entry.dismissed,
        "current": current,
        "proposed": {
            "sha256": hashlib.sha256(proposed.encode("utf-8")).hexdigest(),
            "text": proposed,
        },
    }
