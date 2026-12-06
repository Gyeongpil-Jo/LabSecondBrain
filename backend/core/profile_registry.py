"""``ProfileRegistry``: discovery, lookups, user profile management, plugin trust.

Docs 01 1.2 (API), 11 (clone, edit, trust) and 12 (active profile). Readers get an
immutable state object that ``reload()`` swaps in one assignment, so a worker that
took a snapshot keeps it until its batch ends.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final, TypeAlias

from backend.core import clock
from backend.core.filter_expr import parse_filter
from backend.core.profile_files import (
    atomic_write,
    copy_pack,
    discover_packs,
    file_kind,
    local_mtime,
    pack_files,
    plugin_files,
    plugin_tree_errors,
    rewrite_clone_header,
    sha256_bytes,
    sha256_file,
)
from backend.core.profile_model import (
    EntityDef,
    LineageEdge,
    LiteratureDef,
    LocalizedText,
    PluginFile,
    PluginTrust,
    ProfileError,
    ProfileFile,
    ProfileLoadReport,
    ProfileSnapshot,
    ProfileSource,
)
from backend.core.profile_rules import (
    FIELD_TOKEN_PATTERN,
    PROFILE_FILE,
    PROFILE_ID_PATTERN,
    PackView,
    field_types,
    pack_file,
)
from backend.core.profile_validation import (
    TemplateRunner,
    readable_role_folders,
    validate_stage1,
    validate_stage2,
)
from backend.plugin_api import JsonValue

BUILTIN_ORDER: Final = ("evidence-lab", "device-lineage-eln", "computational-sim")
PLUGIN_TRUST_FILE: Final = "plugin_trust.json"
SCRATCH_DIRNAME: Final = "tmp"
IdPattern: TypeAlias = tuple[str, re.Pattern[str]]

VALUE_TYPES: Final[Mapping[str, tuple[str, bool]]] = {
    "text": ("text", False),
    "enum": ("enum", False),
    "path": ("path", False),
    "date": ("date", False),
    "datetime": ("datetime", False),
    "number": ("number", False),
    "bool": ("bool", False),
    "link": ("link", False),
    "link_list": ("link", True),
    "list": ("text", True),
}


# --- errors ---------------------------------------------------------------------


class ProfileRegistryError(Exception):
    """Base class; ``code`` is the API error code (05 1.2)."""

    code = "profile_error"


class NoActiveProfileError(ProfileRegistryError):
    code = "no_active_profile"


class ProfileNotFoundError(ProfileRegistryError):
    code = "profile_not_found"


class ProfileInvalidError(ProfileRegistryError):
    code = "profile_invalid"

    def __init__(self, report: ProfileLoadReport) -> None:
        super().__init__(f"profile {report.id!r} is invalid")
        self.report = report


class PluginTrustRequiredError(ProfileRegistryError):
    code = "plugin_trust_required"

    def __init__(self, trust: PluginTrust) -> None:
        super().__init__(f"profile {trust.profile_id!r} needs plugin confirmation")
        self.trust = trust


class PluginFilesChangedError(ProfileRegistryError):
    code = "plugin_files_changed"

    def __init__(self, files: Sequence[PluginFile]) -> None:
        super().__init__("plugin files differ from the confirmed list")
        self.files = tuple(files)


class ProfileIdTakenError(ProfileRegistryError):
    code = "profile_id_taken"


class BadProfileIdError(ProfileRegistryError):
    code = "bad_id"


class ProfileReadOnlyError(ProfileRegistryError):
    code = "profile_read_only"


class FileNotEditableError(ProfileRegistryError):
    code = "file_not_editable"


class ProfilePathInvalidError(ProfileRegistryError):
    code = "param_invalid"


class ProfileFileNotFoundError(ProfileRegistryError):
    code = "path_not_found"


class ProfileFileExistsError(ProfileRegistryError):
    code = "file_exists"


class ProfileWriteConflictError(ProfileRegistryError):
    """``actual_*`` and ``current_text`` are ``None`` when the file is gone."""

    code = "write_conflict"

    def __init__(
        self,
        path: str,
        expected: str | None,
        actual: str | None,
        text: str | None,
        actual_mtime: str | None = None,
    ) -> None:
        super().__init__(f"{path} changed on disk")
        self.path = path
        self.expected_sha256 = expected
        self.actual_sha256 = actual
        self.current_text = text
        self.actual_mtime = actual_mtime


# --- state ----------------------------------------------------------------------


@dataclass(frozen=True)
class LoadedProfile:
    profile_id: str
    source: ProfileSource
    root: Path
    report: ProfileLoadReport
    snapshot: ProfileSnapshot | None
    role_folders: Mapping[str, str]


@dataclass(frozen=True)
class RegistryState:
    """One immutable view of the registry; ``reload()`` replaces it whole.

    ``requested_active`` is the id from ``vault.yaml``. It is the active profile
    only while that profile is installed (01 1.2), so fixing a broken profile and
    reloading brings it back without another switch.
    """

    loaded: tuple[LoadedProfile, ...] = ()
    requested_active: str | None = None
    by_id: Mapping[str, LoadedProfile] = field(default_factory=dict)
    patterns: Mapping[str, tuple[IdPattern, ...]] = field(default_factory=dict)

    def snapshot(self, profile_id: str | None) -> ProfileSnapshot | None:
        loaded = self.by_id.get(profile_id) if profile_id is not None else None
        return loaded.snapshot if loaded is not None else None

    def active(self) -> ProfileSnapshot | None:
        return self.snapshot(self.requested_active)

    def lookup_order(self) -> list[ProfileSnapshot]:
        """Active, built-in (01 1.2 order), then user profiles (id ascending)."""
        active = self.active()
        others = [
            item.snapshot
            for item in self.loaded
            if item.snapshot is not None and item.snapshot is not active
        ]
        return [active, *others] if active is not None else others


def _builtin_sort_key(profile_id: str) -> tuple[int, str]:
    if profile_id in BUILTIN_ORDER:
        return BUILTIN_ORDER.index(profile_id), profile_id
    return len(BUILTIN_ORDER), profile_id


def entity_folder_prefix(entity: EntityDef, folders: Mapping[str, str]) -> str:
    """Resolve a leading ``{role}`` and cut before the first ``{field}`` (02 3.3)."""
    segments = entity.folder.split("/")
    first = FIELD_TOKEN_PATTERN.fullmatch(segments[0])
    if first is not None and first.group(1) in folders:
        segments[0] = folders[first.group(1)]
    kept: list[str] = []
    for segment in segments:
        if "{" in segment:
            break
        kept.append(segment)
    return "/".join(kept)


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _condition_holds(
    expression: str, entity: EntityDef, values: Mapping[str, JsonValue]
) -> bool:
    """Evaluate ``required_when`` on one note; ``$name`` reads the same note."""
    return parse_filter(expression, field_types(entity)).matches(values, values)


# --- registry -------------------------------------------------------------------


class ProfileRegistry:
    """Built-in and user profile packs, validated (01 1.2) and looked up (D-06)."""

    def __init__(
        self,
        builtin_root: Path,
        user_root: Path,
        state_dir: Path,
        *,
        active_profile: str | None = None,
        knap: TemplateRunner | None = None,
        persist_active: Callable[[str], None] | None = None,
    ) -> None:
        self._builtin_root = builtin_root
        self._user_root = user_root
        self._state_dir = state_dir
        self._knap = knap
        self._persist_active = persist_active
        self._lock = threading.RLock()
        self._state = RegistryState(requested_active=active_profile)
        self.reload()

    # --- loading ----------------------------------------------------------------

    def reload(self) -> list[ProfileLoadReport]:
        with self._lock:
            loaded = tuple(self._load_all())
            by_id: dict[str, LoadedProfile] = {}
            for item in loaded:
                by_id.setdefault(item.profile_id, item)
            self._state = RegistryState(
                loaded=loaded,
                requested_active=self._state.requested_active,
                by_id=by_id,
                patterns={
                    profile_id: _compiled_patterns(item.snapshot)
                    for profile_id, item in by_id.items()
                },
            )
        return self.reports()

    def _load_all(self) -> Iterator[LoadedProfile]:
        builtin = sorted(
            discover_packs(self._builtin_root), key=lambda p: _builtin_sort_key(p.name)
        )
        builtin_ids = [path.name for path in builtin]
        for path in builtin:
            yield self._load_one(path, "builtin", builtin_ids)
        for path in sorted(discover_packs(self._user_root), key=lambda p: p.name):
            yield self._load_one(path, "user", builtin_ids)

    def _load_one(
        self, root: Path, source: ProfileSource, builtin_ids: Sequence[str]
    ) -> LoadedProfile:
        is_user = source == "user"
        result = validate_stage1(
            PackView(root),
            dir_name=root.name,
            is_user=is_user,
            builtin_ids=builtin_ids,
        )
        errors = [*result.errors, *plugin_tree_errors(root, python_only=is_user)]
        snapshot = result.snapshot if not errors else None
        report = ProfileLoadReport(
            id=root.name,
            source=source,
            dir=str(root),
            valid=snapshot is not None,
            errors=tuple(self._public_errors(errors, root)),
        )
        return LoadedProfile(
            profile_id=root.name,
            source=source,
            root=root,
            report=report,
            snapshot=snapshot,
            role_folders=readable_role_folders(result.raw),
        )

    def _public_errors(
        self, errors: Iterable[ProfileError], root: Path
    ) -> Iterator[ProfileError]:
        """The errors with server paths replaced by pack-relative ones (05 1.2).

        Tool messages (knap) may name the pack root or the draft scratch folder.
        """
        scratch = re.escape(str(self._scratch_dir())) + r"/[^/\s]+/"
        roots = sorted({str(root), os.path.realpath(root)}, key=len, reverse=True)
        for item in errors:
            message = re.sub(scratch, "", item.message)
            for prefix in roots:
                message = message.replace(prefix + "/", "").replace(prefix, root.name)
            yield item if message == item.message else _with_message(item, message)

    def _scratch_dir(self) -> Path:
        return self._state_dir / SCRATCH_DIRNAME

    def _builtin_ids(self) -> list[str]:
        return [i.profile_id for i in self._state.loaded if i.source == "builtin"]

    def _discovered(self, profile_id: str) -> LoadedProfile:
        loaded = self._state.by_id.get(profile_id)
        if loaded is None:
            raise ProfileNotFoundError(f"profile {profile_id!r} is not installed")
        return loaded

    # --- snapshots and the active profile ---------------------------------------

    def reports(self) -> list[ProfileLoadReport]:
        return [item.report for item in self._state.loaded]

    def installed(self) -> list[ProfileSnapshot]:
        return [i.snapshot for i in self._state.loaded if i.snapshot is not None]

    def active(self) -> ProfileSnapshot:
        snapshot = self._state.active()
        if snapshot is None:
            raise NoActiveProfileError("no profile is active")
        return snapshot

    def active_id(self) -> str | None:
        """The active profile's id, or ``None`` when no installed one is active."""
        snapshot = self._state.active()
        return snapshot.id if snapshot is not None else None

    def get(self, profile_id: str) -> ProfileSnapshot:
        snapshot = self._state.snapshot(profile_id)
        if snapshot is None:
            raise ProfileNotFoundError(f"profile {profile_id!r} is not installed")
        return snapshot

    def set_active(self, profile_id: str) -> ProfileSnapshot:
        """Validate (stage two for user profiles), check trust, persist, switch."""
        with self._lock:
            loaded = self._discovered(profile_id)
            if loaded.snapshot is None:
                raise ProfileInvalidError(loaded.report)
            if loaded.source == "user":
                report = self.validate(profile_id)
                if not report.valid:
                    raise ProfileInvalidError(report)
                trust = self.trust_status(profile_id)
                if trust.trust == "required":
                    raise PluginTrustRequiredError(trust)
            if self._persist_active is not None:
                self._persist_active(profile_id)
            self._state = replace(self._state, requested_active=profile_id)
            return loaded.snapshot

    # --- lookups (01 1.2, D-06) -------------------------------------------------

    def entity_for_type(self, note_type: str) -> tuple[str, EntityDef] | None:
        for snapshot in self._state.lookup_order():
            entity = snapshot.entities.get(note_type)
            if entity is not None:
                return snapshot.id, entity
        return None

    def field_type(self, note_type: str, key: str) -> tuple[str, bool] | None:
        found = self.entity_for_type(note_type)
        declared = found[1].field(key) if found is not None else None
        return VALUE_TYPES[declared.type] if declared is not None else None

    def required_keys(
        self, note_type: str, values: Mapping[str, JsonValue]
    ) -> tuple[str, ...]:
        found = self.entity_for_type(note_type)
        if found is None:
            return ()
        entity = found[1]
        conditional = [
            item.key
            for item in entity.fields
            if item.required_when is not None
            and _condition_holds(item.required_when, entity, values)
        ]
        return tuple(_unique([*entity.required_fields, *conditional]))

    def agent_patch_keys(self, note_type: str) -> frozenset[str]:
        found = self.entity_for_type(note_type)
        if found is None:
            return frozenset()
        snapshot = self._state.snapshot(found[0])
        analysis = snapshot.analysis if snapshot is not None else None
        if snapshot is None or analysis is None or analysis.entity != note_type:
            return frozenset()
        outputs = {key for p in snapshot.analysis_plugins for key in p.output_fields}
        return frozenset(outputs | {analysis.state_field, analysis.quality_field})

    def role_paths(self, role: str) -> list[str]:
        values: list[str] = []
        for item in self._state.loaded:
            if item.snapshot is not None:
                value = item.snapshot.folders.get(role)
            elif item.source == "user":
                value = item.role_folders.get(role)
            else:
                value = None
            if value is not None:
                values.append(value)
        return _unique(values)

    def entity_folders(self) -> list[str]:
        return _unique(
            entity_folder_prefix(entity, snapshot.folders)
            for snapshot in self.installed()
            for entity in snapshot.entities.values()
        )

    def literature(self) -> tuple[str, LiteratureDef] | None:
        for snapshot in self._state.lookup_order():
            if snapshot.literature is not None:
                return snapshot.id, snapshot.literature
        return None

    def id_patterns(self) -> list[tuple[str, re.Pattern[str]]]:
        active_id = self.active_id()
        return list(self._state.patterns.get(active_id, ())) if active_id else []

    def lineage_edges(self) -> list[LineageEdge]:
        snapshot = self._state.active()
        if snapshot is None:
            return []
        return [
            LineageEdge(
                child=child,
                field=link.field,
                parent=link.parent,
                cardinality=link.cardinality,
                required=link.required,
            )
            for child, entity in snapshot.entities.items()
            for link in entity.parent_link_fields
        ]

    # --- validation and files (01 11) -------------------------------------------

    def validate(
        self, profile_id: str, files: Mapping[str, str] | None = None
    ) -> ProfileLoadReport:
        """Both stages on the pack, with ``files`` as unsaved drafts over the disk."""
        loaded = self._discovered(profile_id)
        overlay = dict(files or {})
        for rel in overlay:
            self._require_editable_kind(rel)
        pack = PackView(loaded.root, overlay)
        is_user = loaded.source == "user"
        result = validate_stage1(
            pack,
            dir_name=loaded.root.name,
            is_user=is_user,
            builtin_ids=self._builtin_ids(),
        )
        errors = [
            *result.errors,
            *plugin_tree_errors(loaded.root, python_only=is_user),
        ]
        if result.snapshot is not None and not errors:
            errors += validate_stage2(
                result.snapshot, pack, self._knap, scratch_dir=self._scratch_dir()
            )
        return ProfileLoadReport(
            id=profile_id,
            source=loaded.source,
            dir=str(loaded.root),
            valid=not errors,
            errors=tuple(self._public_errors(errors, loaded.root)),
        )

    def list_files(self, profile_id: str) -> list[ProfileFile]:
        loaded = self._discovered(profile_id)
        return [
            ProfileFile(
                path=rel,
                size=path.stat().st_size,
                sha256=sha256_file(path),
                editable=loaded.source == "user" and file_kind(rel) != "plugin",
            )
            for rel, path in pack_files(loaded.root)
        ]

    def read_file(self, profile_id: str, path: str) -> tuple[str, str]:
        loaded = self._discovered(profile_id)
        self._require_editable_kind(path)
        target = pack_file(loaded.root, path)
        if target is None or not target.is_file():
            raise ProfileFileNotFoundError(f"{path} does not exist")
        data = target.read_bytes()
        return data.decode("utf-8", errors="replace"), sha256_bytes(data)

    def save_file(
        self, profile_id: str, path: str, text: str, *, if_match: str | None
    ) -> ProfileLoadReport:
        """Validate with ``text`` as a draft, then replace the file atomically."""
        with self._lock:
            loaded = self._discovered(profile_id)
            if loaded.source != "user":
                raise ProfileReadOnlyError(f"profile {profile_id!r} is built in")
            self._require_editable_kind(path)
            target = pack_file(loaded.root, path)
            if target is None:
                raise FileNotEditableError(f"{path} leaves the pack through a symlink")
            self._check_if_match(target, path, if_match)
            report = self.validate(profile_id, {path: text})
            if not report.valid:
                raise ProfileInvalidError(report)
            atomic_write(target, text.encode("utf-8"))
            self.reload()
            return report

    @staticmethod
    def _require_editable_kind(rel: str) -> None:
        kind = file_kind(rel)
        if kind == "plugin":
            raise FileNotEditableError(f"{rel} cannot be read or written here")
        if kind is None:
            raise ProfilePathInvalidError(f"{rel!r} is not a profile file path")

    @staticmethod
    def _check_if_match(target: Path, rel: str, if_match: str | None) -> None:
        """``target`` comes from ``pack_file``: no symlink on the way to it."""
        exists = target.is_file()
        if exists and if_match is None:
            raise ProfileFileExistsError(f"{rel} already exists")
        if not exists and if_match is not None:
            raise ProfileWriteConflictError(rel, if_match, None, None)
        if exists:
            data = target.read_bytes()
            actual = sha256_bytes(data)
            if actual != if_match:
                text = data.decode("utf-8", errors="replace")
                mtime = local_mtime(target)
                raise ProfileWriteConflictError(rel, if_match, actual, text, mtime)

    def clone(
        self, source_id: str, new_id: str, name: LocalizedText | None = None
    ) -> ProfileLoadReport:
        """Copy a pack byte for byte into the user root under ``new_id`` (01 11)."""
        with self._lock:
            source = self._discovered(source_id)
            if not PROFILE_ID_PATTERN.fullmatch(new_id):
                raise BadProfileIdError(f"{new_id!r} is not a valid profile id")
            target = self._user_root / new_id
            if new_id in self._state.by_id or os.path.lexists(target):
                raise ProfileIdTakenError(f"profile id {new_id!r} is taken")
            self._user_root.mkdir(parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=".clone-", dir=self._user_root))
            try:
                copy_pack(source.root, staging)
                header = (staging / PROFILE_FILE).read_text(encoding="utf-8")
                rewritten = rewrite_clone_header(header, new_id, name, source_id)
                (staging / PROFILE_FILE).write_bytes(rewritten.encode("utf-8"))
                staging.rename(target)
            except BaseException:
                shutil.rmtree(staging, ignore_errors=True)
                raise
            self.reload()
            return self._discovered(new_id).report

    # --- plugin trust (01 11) ---------------------------------------------------

    def trust_status(self, profile_id: str) -> PluginTrust:
        """Re-hash the plugin files and compare them with the trust record (01 11).

        A user pack whose ``plugins/`` holds anything but plain ``.py`` modules
        (a symlink, ``__pycache__``, a ``.pyc``) stays ``required``: Python could
        load code from it that the record does not cover.
        """
        loaded = self._discovered(profile_id)
        files = plugin_files(loaded.root)
        if loaded.source == "builtin":
            return PluginTrust(profile_id=profile_id, trust="not_required", files=files)
        unhashed = plugin_tree_errors(loaded.root, python_only=True)
        if not files and not unhashed:
            return PluginTrust(profile_id=profile_id, trust="not_required", files=files)
        record = self._trust_records().get(profile_id)
        if not unhashed and isinstance(record, dict) and _record_matches(record, files):
            confirmed_at = record.get("confirmed_at")
            return PluginTrust(
                profile_id=profile_id,
                trust="confirmed",
                confirmed_at=confirmed_at if isinstance(confirmed_at, str) else None,
                files=files,
            )
        return PluginTrust(profile_id=profile_id, trust="required", files=files)

    def confirm_trust(
        self, profile_id: str, files: Sequence[PluginFile]
    ) -> PluginTrust:
        with self._lock:
            status = self.trust_status(profile_id)
            if status.trust == "not_required":
                return status
            loaded = self._discovered(profile_id)
            if plugin_tree_errors(loaded.root, python_only=True):
                raise ProfileInvalidError(self.validate(profile_id))
            shown = {(item.path, item.sha256) for item in files}
            if shown != {(item.path, item.sha256) for item in status.files}:
                raise PluginFilesChangedError(status.files)
            records = self._trust_records()
            records[profile_id] = {
                "files": [{"path": f.path, "sha256": f.sha256} for f in status.files],
                "confirmed_at": clock.now_local().isoformat(timespec="seconds"),
            }
            data = json.dumps(records, ensure_ascii=False, indent=2) + "\n"
            atomic_write(self._trust_path(), data.encode("utf-8"))
            return self.trust_status(profile_id)

    def _trust_path(self) -> Path:
        return self._state_dir / PLUGIN_TRUST_FILE

    def _trust_records(self) -> dict[str, object]:
        try:
            data = json.loads(self._trust_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}


def _compiled_patterns(snapshot: ProfileSnapshot | None) -> tuple[IdPattern, ...]:
    if snapshot is None:
        return ()
    return tuple(
        (type_name, re.compile(entity.id_pattern))
        for type_name, entity in snapshot.entities.items()
        if entity.id_pattern is not None
    )


def _with_message(item: ProfileError, message: str) -> ProfileError:
    return item.model_copy(update={"message": message})


def _record_matches(record: Mapping[str, object], files: Sequence[PluginFile]) -> bool:
    entries = record.get("files")
    if not isinstance(entries, list):
        return False
    recorded = {
        (entry.get("path"), entry.get("sha256"))
        for entry in entries
        if isinstance(entry, dict)
    }
    return recorded == {(item.path, item.sha256) for item in files}
