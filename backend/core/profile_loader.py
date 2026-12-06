"""Profile loader and registry (docs 01 chapters 1-7, 11, 12): the public names.

The implementation is split by concern: ``profile_model`` (typed model),
``profile_rules`` (constants, YAML loader), ``profile_entity_checks`` and
``profile_checks`` (stage-one cross references), ``profile_validation`` (both
stages), ``profile_files`` (discovery, listing, cloning) and ``profile_registry``
(``ProfileRegistry``). Import the public names from here.
"""

from __future__ import annotations

from backend.core.profile_model import (
    AnalysisDef,
    AnalysisPluginDef,
    EntityDef,
    ErrorCode,
    FieldDef,
    LineageEdge,
    LiteratureDef,
    LocalizedPair,
    LocalizedText,
    PluginFile,
    PluginTrust,
    ProfileError,
    ProfileFile,
    ProfileLoadReport,
    ProfileSnapshot,
    QueryPreset,
)
from backend.core.profile_registry import (
    BUILTIN_ORDER,
    PLUGIN_TRUST_FILE,
    BadProfileIdError,
    FileNotEditableError,
    NoActiveProfileError,
    PluginFilesChangedError,
    PluginTrustRequiredError,
    ProfileFileExistsError,
    ProfileFileNotFoundError,
    ProfileIdTakenError,
    ProfileInvalidError,
    ProfileNotFoundError,
    ProfilePathInvalidError,
    ProfileReadOnlyError,
    ProfileRegistry,
    ProfileRegistryError,
    ProfileWriteConflictError,
)
from backend.core.profile_rules import (
    COMMON_ROLES,
    MAX_PROFILE_BYTES,
    RESERVED_TYPES,
    UniqueKeySafeLoader,
)
from backend.core.profile_validation import validate_stage1, validate_stage2

__all__ = [
    "BUILTIN_ORDER",
    "COMMON_ROLES",
    "MAX_PROFILE_BYTES",
    "PLUGIN_TRUST_FILE",
    "RESERVED_TYPES",
    "AnalysisDef",
    "AnalysisPluginDef",
    "BadProfileIdError",
    "EntityDef",
    "ErrorCode",
    "FieldDef",
    "FileNotEditableError",
    "LineageEdge",
    "LiteratureDef",
    "LocalizedPair",
    "LocalizedText",
    "NoActiveProfileError",
    "PluginFile",
    "PluginFilesChangedError",
    "PluginTrust",
    "PluginTrustRequiredError",
    "ProfileError",
    "ProfileFile",
    "ProfileFileExistsError",
    "ProfileFileNotFoundError",
    "ProfileIdTakenError",
    "ProfileInvalidError",
    "ProfileLoadReport",
    "ProfileNotFoundError",
    "ProfilePathInvalidError",
    "ProfileReadOnlyError",
    "ProfileRegistry",
    "ProfileRegistryError",
    "ProfileSnapshot",
    "ProfileWriteConflictError",
    "QueryPreset",
    "UniqueKeySafeLoader",
    "validate_stage1",
    "validate_stage2",
]
