"""The core services of one running application and their wiring.

``build_context(settings)`` builds them in the order of docs 02 8.3: profile
registry, Git manager and vault state (which evaluates the vault folder and seeds
or opens it), then policy, and, once the vault is ``initialized`` or
``read_only``, the audit log, the index and ``VaultWriter``. A vault that is
``unavailable`` or needs adoption gets none of the vault services until
``AppContext.adopt()`` succeeds. ``close()`` stops the index, makes the final
``[human]`` commit and releases the instance lock.

Step 3 services (supervisor, notifications, workers, MCP) live in
``AppContext.services``, a typed registry, so they never add fields here. The
registry and ``ServiceKey`` are defined in ``backend.services`` (no writer in its
import graph) and re-exported here, so existing imports keep working.

``apply_profile_change()`` is the one place that runs after the installed or
active profiles changed (docs 02 3.4, 03 1.3, 05 3.12): it rebuilds the policy,
hands it and the attachment folders to the writer, recomputes the Git exclusion
of generated attachment folders (02 7.2), starts the index rebuild, publishes
``profiles.changed``, updates the ``profile_invalid`` notifications
(``report_profile_problems()``, 01 1.2, 03 8.2) and calls the listeners added
with ``add_profile_listener()``. ``close()`` waits for a running rebuild.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import shutil
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Final, Protocol, runtime_checkable

from pydantic import BaseModel

from backend.api.ws import EventHub
from backend.core.audit_log import AuditEntry, AuditLog
from backend.core.claude_client import ClaudeService
from backend.core.git_manager import GitError, GitSnapshotManager
from backend.core.guardrails import DEFAULT_RULES_PATH, EffectivePolicy
from backend.core.knap_runner import (
    KNAP_BIN,
    SUPPORTED_KNAP_VERSION,
    KnapError,
    KnapRunner,
    KnapTimeoutError,
    KnapUnavailableError,
)
from backend.core.paths import VaultPathConfig
from backend.core.proc import ToolError, configure_tool_home, run_tool
from backend.core.profile_model import ProfileLoadReport
from backend.core.profile_registry import ProfileRegistry, ProfileRegistryError
from backend.core.vault_indexer import Indexer
from backend.core.vault_state import (
    LABSB_DIRNAME,
    VaultConfigError,
    VaultState,
    VaultStatus,
    generated_attachment_folders,
    read_vault_config,
)
from backend.core.vault_writer import Notifier, VaultWriter
from backend.plugin_api import JsonValue

# Re-exported ("X as X") so that every existing import from here keeps working.
from backend.services import ManagedService as ManagedService
from backend.services import (
    ServiceAlreadyRegisteredError as ServiceAlreadyRegisteredError,
)
from backend.services import ServiceKey as ServiceKey
from backend.services import ServiceNotRegisteredError as ServiceNotRegisteredError
from backend.services import ServiceRegistry as ServiceRegistry
from backend.settings import REPO_ROOT, SampleSet, Settings

logger = logging.getLogger(__name__)

APP_VERSION: Final = "0.1.0"
BUILTIN_PROFILES_DIR: Final = REPO_ROOT / "profiles"
SAMPLE_VAULT_DIRS: Final[Mapping[SampleSet, Path]] = MappingProxyType(
    {"md": REPO_ROOT / "sample_vault_md", "tbg": REPO_ROOT / "sample_vault"}
)
"""Seed folder of each sample set (``SEED_SAMPLE_SET``, docs 07 chapter 2)."""
SAMPLE_SET_PROFILES: Final[Mapping[SampleSet, tuple[str, ...]]] = MappingProxyType(
    {
        "md": ("computational-sim",),
        "tbg": ("evidence-lab", "device-lineage-eln", "computational-sim"),
    }
)
"""The profiles each sample set's notes were written for (docs 02 8.3, 07 2).

The first is the set's own ``ACTIVE_PROFILE``; ``tbg`` holds the notes of all
three built-in profiles. An empty vault is not seeded when ``ACTIVE_PROFILE`` is
a profile listed here for another set only (``seed_foreign_profiles``)."""
NODE_TOOLS_DIR: Final = REPO_ROOT / "backend" / "node_tools"
DEFUDDLE_PACKAGE_DIR: Final = NODE_TOOLS_DIR / "node_modules" / "defuddle"
CLIP_BRIDGE_SCRIPT: Final = NODE_TOOLS_DIR / "clip-bridge.mjs"

ATTACHMENTS_ROLE: Final = "attachments"
READY_CONDITIONS: Final = frozenset({"initialized", "read_only"})
"""Vault conditions in which the vault services exist (docs 05 1.7)."""
START_BUILD_ATTEMPTS: Final = 3
"""Start-up index builds tried in a row; after that the indexer's tick retries."""
FINAL_HUMAN_COMMIT_WAIT_S: Final = 3.0
"""How long ``close()`` waits for the writer's batch mutex before the final
``[human]`` commit (02 7.3). A job abandoned after the supervisor's 20 s grace
(03 1.3) may hold it forever; 20 s + 2 s process-group kill + this wait + the
commit itself must stay inside compose's 30 s ``stop_grace_period`` (07 4.2).
Edits left behind are committed after the next start (``arm_human_commit_timer``
or the first ``[agent-snapshot]``)."""

NODE_EXECUTABLE: Final = "node"
PDFTOPPM_EXECUTABLE: Final = "pdftoppm"
SOFFICE_EXECUTABLES: Final = ("soffice", "libreoffice")
MACOS_SOFFICE: Final = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
SOFFICE_VERSION_TIMEOUT_S: Final = 10.0

REASON_NOT_INSTALLED: Final = "not_installed"
REASON_VERSION_MISMATCH: Final = "version_mismatch"
REASON_FAILED: Final = "failed"
REASON_TIMEOUT: Final = "timeout"

ProfileListener = Callable[[], None]
"""Called after a profile change; takes no arguments and returns nothing."""


# --- service keys of this module (the registry lives in backend.services) ----------


@runtime_checkable
class WorkerStatusSource(Protocol):
    """``WorkerSupervisor.status()`` of docs 03 1.1."""

    def status(self) -> Sequence[object]: ...


@runtime_checkable
class NotificationCounter(Protocol):
    """``NotificationService.open_count()`` of docs 03 8.1."""

    def open_count(self) -> int: ...


WORKERS: Final = ServiceKey("workers", WorkerStatusSource)
NOTIFICATIONS: Final = ServiceKey("notifications", NotificationCounter)


# --- profile_invalid notifications (docs 01 1.2, 03 8.2) ------------------------------

PROFILE_INVALID: Final = "profile_invalid"
PROFILE_ID_PARAM: Final = "profile_id"
PROFILE_SOURCE_PARAM: Final = "source"
PROFILE_CODES_PARAM: Final = "codes"
OPEN_NOTIFICATIONS: Final = "open"
NOTIFICATION_PAGE_SIZE: Final = 500
"""Rows read per ``list()`` call; ``NotificationService`` caps a page at 500."""


class RaisedNotification(Protocol):
    """The fields of a ``Notification`` (03 8.3) this module reads."""

    @property
    def id(self) -> str: ...

    @property
    def type(self) -> str: ...

    @property
    def params(self) -> Mapping[str, object]: ...


@runtime_checkable
class ProfileProblemNotifier(Protocol):
    """The ``NotificationService`` calls that keep ``profile_invalid`` current."""

    def notify(
        self,
        type: str,
        params: Mapping[str, JsonValue],
        fingerprint: str,
        *,
        path: str | None = None,
    ) -> object: ...

    def resolve_param(self, type: str, key: str, value: str) -> int: ...

    def list(
        self, *, state: str = ..., limit: int = ..., before: str | None = None
    ) -> Sequence[RaisedNotification]: ...


def profile_problem_params(report: ProfileLoadReport) -> dict[str, JsonValue]:
    """``params`` of one invalid profile: its id, source and sorted error codes."""
    codes: list[JsonValue] = sorted({error.code for error in report.errors})
    return {
        PROFILE_ID_PARAM: report.id,
        PROFILE_SOURCE_PARAM: report.source,
        PROFILE_CODES_PARAM: codes,
    }


def _open_profile_problems(
    notifier: ProfileProblemNotifier,
) -> dict[str, list[Mapping[str, object]]]:
    """The params of every open ``profile_invalid`` row, by profile id."""
    found: dict[str, list[Mapping[str, object]]] = {}
    before: str | None = None
    while True:
        page = notifier.list(
            state=OPEN_NOTIFICATIONS, limit=NOTIFICATION_PAGE_SIZE, before=before
        )
        for item in page:
            profile_id = item.params.get(PROFILE_ID_PARAM)
            if item.type == PROFILE_INVALID and isinstance(profile_id, str):
                found.setdefault(profile_id, []).append(item.params)
        if len(page) < NOTIFICATION_PAGE_SIZE:
            return found
        before = page[-1].id


def sync_profile_problems(
    notifier: ProfileProblemNotifier, reports: Sequence[ProfileLoadReport]
) -> None:
    """One open ``profile_invalid`` per invalid profile, none for the others.

    A row whose profile became valid, was removed or now has other errors is
    resolved; a profile without an open row with its current params is raised.
    The fingerprint is the params, so a dismissal holds until the errors change.
    """
    current = {
        report.id: profile_problem_params(report)
        for report in reports
        if not report.valid
    }
    raised = _open_profile_problems(notifier)
    stale = {
        profile_id
        for profile_id, open_params in raised.items()
        if any(params != current.get(profile_id) for params in open_params)
    }
    for profile_id in sorted(stale):
        notifier.resolve_param(PROFILE_INVALID, PROFILE_ID_PARAM, profile_id)
    for profile_id, params in current.items():
        if profile_id in raised and profile_id not in stale:
            continue
        fingerprint = json.dumps(params, sort_keys=True, ensure_ascii=False)
        notifier.notify(PROFILE_INVALID, params, fingerprint)


# --- external tools (docs 03 1.4) -----------------------------------------------------


@dataclass(frozen=True)
class ToolCapabilities:
    """Which external tools work; ``reasons`` names why one does not."""

    knap: bool
    clip_bridge: bool
    ppt_render: bool
    reasons: Mapping[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {**self._flags(), "reasons": dict(self.reasons)}

    def _flags(self) -> dict[str, bool]:
        return {
            "knap": self.knap,
            "clip_bridge": self.clip_bridge,
            "ppt_render": self.ppt_render,
        }

    def log_line(self) -> str:
        """The start-up line of docs 03 1.4 and 07 4.4.

        ``capabilities knap=<bool> clip_bridge=<bool> ppt_render=<bool>``, then
        the reason of each false item in parentheses, e.g.
        ``(ppt_render: not_installed)``.
        """
        flags = self._flags()
        states = " ".join(f"{name}={str(on).lower()}" for name, on in flags.items())
        reasons = [
            f"{name}: {self.reasons[name]}"
            for name, on in flags.items()
            if not on and name in self.reasons
        ]
        line = f"capabilities {states}"
        return f"{line} ({', '.join(reasons)})" if reasons else line


ToolProbe = Callable[[KnapRunner], ToolCapabilities]


def _knap_problem(knap: KnapRunner) -> str | None:
    try:
        version = knap.version()
    except KnapUnavailableError:
        return REASON_NOT_INSTALLED
    except KnapTimeoutError:
        return REASON_TIMEOUT
    except KnapError:
        return REASON_FAILED
    if version != SUPPORTED_KNAP_VERSION:
        return REASON_VERSION_MISMATCH
    return None


def _clip_bridge_problem() -> str | None:
    if shutil.which(NODE_EXECUTABLE) is None:
        return REASON_NOT_INSTALLED
    if not DEFUDDLE_PACKAGE_DIR.is_dir() or not CLIP_BRIDGE_SCRIPT.is_file():
        return REASON_NOT_INSTALLED
    return None


def _soffice_executable() -> str | None:
    for name in SOFFICE_EXECUTABLES:
        found = shutil.which(name)
        if found is not None:
            return found
    return str(MACOS_SOFFICE) if MACOS_SOFFICE.is_file() else None


def _ppt_render_problem() -> str | None:
    soffice = _soffice_executable()
    if soffice is None or shutil.which(PDFTOPPM_EXECUTABLE) is None:
        return REASON_NOT_INSTALLED
    try:
        result = run_tool([soffice, "--version"], timeout_s=SOFFICE_VERSION_TIMEOUT_S)
    except ToolError:
        return REASON_TIMEOUT
    return None if result.returncode == 0 else REASON_FAILED


def probe_tools(knap: KnapRunner) -> ToolCapabilities:
    """Check knap, the clip bridge and slide rendering once at start-up."""
    problems = {
        "knap": _knap_problem(knap),
        "clip_bridge": _clip_bridge_problem(),
        "ppt_render": _ppt_render_problem(),
    }
    return ToolCapabilities(
        knap=problems["knap"] is None,
        clip_bridge=problems["clip_bridge"] is None,
        ppt_render=problems["ppt_render"] is None,
        reasons={name: text for name, text in problems.items() if text is not None},
    )


# --- index rebuild after a profile change (docs 02 8.2) ------------------------------


class IndexRebuilds:
    """Background ``Indexer.on_profiles_changed()`` runs of one application.

    ``AppContext.index_ready`` is cleared while a rebuild runs, so
    ``ctx.wait_index_ready()`` waits for it. Rebuilds run one at a time; the end
    of the last one is announced with ``status.changed``. ``join()`` waits for
    every started rebuild (``AppContext.close()`` before it closes the index).
    """

    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx
        self._run_lock = threading.Lock()
        self._count_lock = threading.Lock()
        self._running = 0
        self._threads: list[threading.Thread] = []

    def start(self, indexer: Indexer) -> None:
        thread = threading.Thread(
            target=self._run, args=(indexer,), name="index-rebuild", daemon=True
        )
        with self._count_lock:
            self._running += 1
            self._ctx.index_ready.clear()
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)
        thread.start()

    def join(self) -> None:
        """Wait until every rebuild started so far has ended."""
        with self._count_lock:
            threads = list(self._threads)
        for thread in threads:
            thread.join()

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
            self._ctx.publish_status()


# --- the context ----------------------------------------------------------------------


def _jsonable(value: object) -> object:
    """A worker status record as JSON data (dataclass, pydantic model or mapping)."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    if isinstance(value, Mapping):
        return dict(value)
    return value


@dataclass
class AppContext:
    """The core services of one application instance (docs 05 1, 02 8.3).

    ``audit``, ``indexer`` and ``writer`` exist only while the vault is
    ``initialized`` or ``read_only``; routes reach them through the
    ``backend.api.deps`` preconditions.
    """

    settings: Settings
    vault_state: VaultState
    registry: ProfileRegistry
    policy: EffectivePolicy
    git: GitSnapshotManager
    knap: KnapRunner
    claude: ClaudeService
    hub: EventHub
    tools: ToolCapabilities
    audit: AuditLog | None = None
    indexer: Indexer | None = None
    writer: VaultWriter | None = None
    services: ServiceRegistry = field(default_factory=ServiceRegistry)
    index_ready: threading.Event = field(default_factory=threading.Event)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _index_thread: threading.Thread | None = field(default=None, repr=False)
    _unsubscribe_index: Callable[[], None] | None = field(default=None, repr=False)
    _closed: bool = field(default=False, repr=False)
    _profile_listeners: list[ProfileListener] = field(default_factory=list, repr=False)
    _index_rebuilds: IndexRebuilds | None = field(default=None, repr=False)

    # --- state ------------------------------------------------------------------

    def vault_ready(self) -> bool:
        """The vault services exist (``initialized`` or ``read_only``)."""
        return self.vault_state.condition in READY_CONDITIONS

    def status(self) -> VaultStatus:
        """``VaultStatus`` with the index, audit and policy states filled in."""
        indexer = self.indexer
        status = self.vault_state.status(
            index=indexer.status if indexer is not None else "building",
            audit=self.audit.status if self.audit is not None else "ok",
            policy=self.policy.status,
        )
        watching = indexer.watch_mode if indexer is not None else None
        if watching is not None:
            status = dataclasses.replace(status, watch_mode=watching)
        return status

    def status_payload(self) -> dict[str, object]:
        """The docs 05 3.1 ``Status``: ``VaultStatus`` plus the app-wide fields."""
        workers = self.services.find(WORKERS)
        notifications = self.services.find(NOTIFICATIONS)
        return {
            **self.status().to_dict(),
            "active_profile": self.registry.active_id(),
            "claude": self.claude.status().model_dump(mode="json"),
            "workers": (
                [_jsonable(item) for item in workers.status()]
                if workers is not None
                else []
            ),
            "open_notifications": (
                notifications.open_count() if notifications is not None else 0
            ),
        }

    def publish_status(self, payload: Mapping[str, object] | None = None) -> None:
        """Send ``status.changed`` when the status differs from the last one sent."""
        try:
            status = payload if payload is not None else self.status_payload()
        except Exception:
            logger.exception("status could not be read")
            return
        if self.hub.status_differs(status):
            self.hub.publish_status(status)

    # --- profile changes (docs 02 3.4, 03 1.3, 05 3.12) ---------------------------

    def add_profile_listener(self, listener: ProfileListener) -> None:
        """Call ``listener`` at the end of every ``apply_profile_change()``."""
        with self._lock:
            self._profile_listeners.append(listener)

    def apply_profile_change(self) -> None:
        """Follow a change of the installed or active profiles.

        Rebuilds the policy from the profile union, hands it to the writer,
        refreshes the writer's attachment folders and the Git exclusion of the
        generated attachment folders (02 7.2), starts the index rebuild,
        publishes ``profiles.changed``, updates the ``profile_invalid``
        notifications and then calls every listener. A listener that raises is
        logged and does not stop the others.
        """
        policy = EffectivePolicy.load(DEFAULT_RULES_PATH, self.registry)
        self.policy = policy
        writer = self.writer
        if writer is not None:
            writer.set_policy(policy)
            writer.refresh_attachment_dirs()
        self._refresh_git_excludes()
        self.start_index_rebuild()
        self.hub.publish_profiles_changed(self.registry.active_id())
        self.report_profile_problems()
        self._call_profile_listeners()

    def report_profile_problems(self) -> None:
        """Bring the ``profile_invalid`` notifications in line with the registry.

        One open notification per profile that fails validation (01 1.2, 03
        8.2): ``path`` is empty and ``params`` are ``{profile_id, source,
        codes}``. A profile that became valid or was removed has its
        notification resolved. Called at start-up, after adoption and after
        every profile change. Does nothing without the notification service or
        before the vault exists (``app.sqlite`` is made with ``vault.yaml``).
        """
        notifier = self.services.find(NOTIFICATIONS)
        if not isinstance(notifier, ProfileProblemNotifier):
            return
        if self.vault_state.config() is None:
            return
        try:
            sync_profile_problems(notifier, self.registry.reports())
        except Exception:  # a notification never stops a profile change
            logger.exception("profile_invalid notifications were not updated")

    def _refresh_git_excludes(self) -> None:
        """A failure is logged: the change itself must still reach the listeners."""
        try:
            self.vault_state.refresh_git_excludes(self.registry)
        except Exception:
            logger.exception("git exclusion of generated attachments not refreshed")

    def _call_profile_listeners(self) -> None:
        with self._lock:
            listeners = list(self._profile_listeners)
        for listener in listeners:
            try:
                listener()
            except Exception:
                logger.exception("profile change listener %r failed", listener)

    def start_index_rebuild(self) -> bool:
        """Rebuild the index in the background; ``False`` without an index."""
        indexer = self.indexer
        if indexer is None:
            return False
        with self._lock:
            if self._index_rebuilds is None:
                self._index_rebuilds = IndexRebuilds(self)
            rebuilds = self._index_rebuilds
        rebuilds.start(indexer)
        return True

    # --- vault services ---------------------------------------------------------

    def _open_vault_services(self) -> None:
        config = self.vault_state.config()
        if config is None or not self.vault_ready() or self.indexer is not None:
            return
        vault = self.vault_state.vault_path
        self.audit = AuditLog(vault / LABSB_DIRNAME)
        indexer = Indexer(
            vault,
            self.settings.state_path,
            self.registry,
            vault_id=config.vault_id,
            watch_mode=self.settings.watch_mode,
        )
        indexer.open()
        self.indexer = indexer
        self._unsubscribe_index = indexer.subscribe(self.hub.publish_vault_change)
        self.writer = _build_writer(self)
        self._attach_notifier()

    def _attach_notifier(self) -> None:
        """Let a writer built after start-up raise through the installed service."""
        notifier = self.services.find(NOTIFICATIONS)
        if self.writer is not None and isinstance(notifier, Notifier):
            self.writer.set_notifier(notifier)

    def _sync_active_profile(self) -> None:
        """Make the registry follow ``vault.yaml`` after seeding or adoption."""
        stored = self.vault_state.active_profile()
        if stored is None or self.registry.active_id() == stored:
            return
        try:
            self.registry.set_active(stored)
        except ProfileRegistryError as error:
            logger.warning("profile %r was not activated: %s", stored, error.code)

    def persist_active_profile(self, profile_id: str) -> None:
        """``ProfileRegistry``'s ``persist_active``: write only a changed value."""
        if self.vault_state.active_profile() != profile_id:
            self.vault_state.set_active_profile(profile_id)

    def adopt(self, profile_id: str) -> VaultStatus:
        """Adopt the vault folder with ``profile_id`` (docs 02 8.3, 05 3.1).

        The profile must be installed (``ProfileNotFoundError`` otherwise, before
        anything is written). Then ``vault.yaml`` and Git are set up, the vault
        services open and the index build starts.
        """
        self.registry.get(profile_id)
        with self._lock:
            self.vault_state.adopt(profile_id)
            self._open_vault_services()
            self._sync_active_profile()
        self.start_index()
        self.report_profile_problems()
        return self.status()

    # --- index ------------------------------------------------------------------

    def start_index(self) -> None:
        """Build the index and start the watcher in a background thread (9.5)."""
        with self._lock:
            if self.indexer is None or self._index_thread is not None:
                return
            self._index_thread = threading.Thread(
                target=self._build_index, name="index-build", daemon=True
            )
            self._index_thread.start()

    def _build_index(self) -> None:
        """Build with retries, then watch even after a failed build: the watcher's
        tick builds again at the next reconcile time (02 9.5)."""
        indexer = self.indexer
        if indexer is None:
            return
        try:
            self._build_with_retries(indexer)
            if not self._closed:
                indexer.start_watching()
        except Exception:
            logger.exception("index watcher did not start")
        finally:
            self.index_ready.set()

    def _build_with_retries(self, indexer: Indexer) -> bool:
        for attempt in range(1, START_BUILD_ATTEMPTS + 1):
            if self._closed:
                return False
            try:
                indexer.build()
            except Exception:
                logger.exception(
                    "index build failed (attempt %d of %d)",
                    attempt,
                    START_BUILD_ATTEMPTS,
                )
                continue
            return True
        return False

    def wait_index_ready(self, timeout_s: float) -> bool:
        """Wait for the start-up build; ``True`` when the index is ``ready``."""
        self.index_ready.wait(timeout_s)
        return self.indexer is not None and self.indexer.status == "ready"

    # --- Git ----------------------------------------------------------------------

    def arm_human_commit_timer(self) -> None:
        """Start the ``[human]`` idle timer for edits made before start-up (7.3)."""
        if self.vault_state.writes_allowed():
            self.git.record_human_edit()

    def _audit_git_event(self, result: str, details: Mapping[str, object]) -> None:
        audit = self.audit
        if audit is None:
            return
        path = details.get("path")
        extra = {
            key: value
            for key, value in details.items()
            if key != "path" and isinstance(value, str | int | float | bool)
        }
        audit.append(
            AuditEntry(
                result=result,  # type: ignore[arg-type]
                path=path if isinstance(path, str) else None,
                details=extra,
            )
        )

    def commit_human_edits(self, *, wait_s: float | None = None) -> None:
        """The ``[human]`` commit, inside the writer's batch mutex when it exists.

        ``wait_s`` bounds the wait for that mutex (``VaultWriter``); ``None``
        waits without limit (the idle timer).
        """
        if self.writer is not None:
            self.writer.commit_human_edits(wait_s=wait_s)
        else:
            self.git.commit_human_edits()

    def _commit_human_edits_at_shutdown(self) -> None:
        self.git.cancel_idle_timer()
        if not self.vault_state.writes_allowed():
            return
        try:
            self.commit_human_edits(wait_s=FINAL_HUMAN_COMMIT_WAIT_S)
        except GitError as error:
            logger.warning("final [human] commit failed: %s", error)

    # --- shutdown -----------------------------------------------------------------

    def close(self) -> None:
        """Wait for index builds, stop the index, commit human edits, unlock.

        A running profile-change rebuild is waited for, so the index is never
        closed under it. The final commit waits at most
        ``FINAL_HUMAN_COMMIT_WAIT_S`` for a batch still running.
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True
            thread = self._index_thread
            rebuilds = self._index_rebuilds
        try:
            if thread is not None:
                thread.join()
            if rebuilds is not None:
                rebuilds.join()
            if self._unsubscribe_index is not None:
                self._unsubscribe_index()
            if self.indexer is not None:
                self.indexer.close()
            self._commit_human_edits_at_shutdown()
        finally:
            self.vault_state.close()


@dataclass
class _LateContext:
    """Callbacks the registry and Git manager need before the context exists."""

    ctx: AppContext | None = None

    def persist_active_profile(self, profile_id: str) -> None:
        if self.ctx is None:
            raise RuntimeError("the application context is not built yet")
        self.ctx.persist_active_profile(profile_id)

    def audit_git_event(self, result: str, details: Mapping[str, object]) -> None:
        if self.ctx is not None:
            self.ctx._audit_git_event(result, details)

    def commit_human_edits(self) -> None:
        """The idle timer's action (02 7.3)."""
        if self.ctx is not None:
            self.ctx.commit_human_edits()


def sample_vault_dir(sample_set: SampleSet) -> Path:
    """The seed folder an empty vault is filled from for ``sample_set`` (02 8.3)."""
    return SAMPLE_VAULT_DIRS[sample_set]


def sample_vault_profiles(sample_set: SampleSet) -> tuple[str, ...]:
    """The profiles the seed of ``sample_set`` was written for (02 8.3)."""
    return SAMPLE_SET_PROFILES[sample_set]


def seed_foreign_profiles(sample_set: SampleSet) -> tuple[str, ...]:
    """Profiles listed for another sample set but not for ``sample_set`` (02 8.3).

    Seeding ``sample_set`` under one of them is refused; a profile no set lists
    (a user profile, a missing id) seeds as before.
    """
    own = SAMPLE_SET_PROFILES[sample_set]
    known = dict.fromkeys(
        profile for profiles in SAMPLE_SET_PROFILES.values() for profile in profiles
    )
    return tuple(profile for profile in known if profile not in own)


def _stored_active_profile(vault_path: Path) -> str | None:
    """``active_profile`` of an existing ``vault.yaml``, read without writing."""
    try:
        return read_vault_config(vault_path).active_profile
    except (OSError, VaultConfigError):
        return None


def _build_writer(ctx: AppContext) -> VaultWriter | None:
    """``VaultWriter`` over the vault services (docs 02 6.1)."""
    if ctx.indexer is None or ctx.audit is None:
        return None
    return VaultWriter(
        paths=VaultPathConfig(
            root=ctx.vault_state.vault_path,
            attachment_dirs=tuple(ctx.registry.role_paths(ATTACHMENTS_ROLE)),
        ),
        policy=ctx.policy,
        profiles=ctx.registry,
        index=ctx.indexer,
        git=ctx.git,
        audit=ctx.audit,
        pending=ctx.vault_state.pending,
        vault_state=ctx.vault_state,
    )


def build_context(
    settings: Settings,
    *,
    api_key: str | None = None,
    tool_probe: ToolProbe = probe_tools,
) -> AppContext:
    """Build the core services in the order of docs 02 8.3.

    Raises ``InstanceLockedError`` when another instance holds the state folder
    and ``AppDatabaseError`` when ``app.sqlite`` is newer than the app.
    """
    configure_tool_home(settings.state_path)
    knap = KnapRunner([str(KNAP_BIN)])
    late = _LateContext()
    registry = ProfileRegistry(
        BUILTIN_PROFILES_DIR,
        settings.user_profiles_path,
        settings.state_path,
        active_profile=_stored_active_profile(settings.vault_path),
        knap=knap,
        persist_active=late.persist_active_profile,
    )
    git = GitSnapshotManager(
        settings.vault_path,
        settings.state_path,
        on_human_idle=late.commit_human_edits,
        audit_hook=late.audit_git_event,
    )
    vault_state = VaultState(
        settings.vault_path,
        settings.state_path,
        git=git,
        sample_vault_path=sample_vault_dir(settings.seed_sample_set),
        seed_foreign_profiles=seed_foreign_profiles(settings.seed_sample_set),
        seed_sample_vault=settings.seed_sample_vault,
        initial_profile=settings.active_profile,
        generated_attachment_folders=generated_attachment_folders(
            registry.role_paths(ATTACHMENTS_ROLE)
        ),
        watch_mode=settings.watch_mode,
    )
    vault_state.start()
    try:
        ctx = AppContext(
            settings=settings,
            vault_state=vault_state,
            registry=registry,
            policy=EffectivePolicy.load(DEFAULT_RULES_PATH, registry),
            git=git,
            knap=knap,
            claude=ClaudeService(api_key, settings.claude_model),
            hub=EventHub(),
            tools=tool_probe(knap),
        )
        late.ctx = ctx
        ctx._sync_active_profile()
        ctx._open_vault_services()
    except BaseException:
        vault_state.close()
        raise
    return ctx
