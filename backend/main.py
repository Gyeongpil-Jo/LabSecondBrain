"""The FastAPI application (docs 05 chapter 2, 02 8.3, 03 1.1).

``create_app()`` assembles the app; uvicorn serves the module-level ``app``.
Route order follows docs 05 2.4: the ``/api`` routers, ``/ws/events``, routes
added by ``route_installers`` (``/mcp`` in Step 3), then the frontend fallback.

The lifespan, in order:

1. takes the Claude key out of ``os.environ`` and masks key-shaped log text;
2. ``build_context()`` (vault state, seeding or adoption check, services), then
   logs the ``capabilities knap=… clip_bridge=… ppt_render=…`` line (03 1.4);
3. ``service_installers`` register Step 3 services in ``ctx.services``,
   notification confirms are connected to the job queue (03 8.2) and every
   invalid profile gets its ``profile_invalid`` notification (01 1.2);
4. starts the index build and watcher and arms the ``[human]`` idle timer;
5. once the index is ready, starts registered lifecycle services in order.

Shutdown runs in reverse (the supervisor waits ``STOP_GRACE_S`` for a running
job) and ends with ``AppContext.close()``, which waits for a running index
rebuild, makes the final ``[human]`` commit and releases the instance lock.

The module-level ``app`` uses ``DEFAULT_ROUTE_INSTALLERS`` and
``DEFAULT_SERVICE_INSTALLERS`` (wave-3 order: notifications, supervisor, the
workers, the assistant, MCP). ``create_app()`` installs only what its caller
passes, so tests choose their services.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, cast

from fastapi import APIRouter, Depends, FastAPI
from starlette.concurrency import run_in_threadpool
from uvicorn.logging import DefaultFormatter

from backend.api import (
    approvals,
    assistant,
    attachments,
    audit,
    canvas,
    clip,
    git,
    guardrails,
    jobs,
    lineage,
    measurements,
    notes,
    notifications,
    ppt,
    profiles,
    system,
    tables,
    templates,
    ws,
)
from backend.api import settings as settings_routes
from backend.api.deps import require_vault_ready, require_vault_ready_for_changes
from backend.api.errors import install_error_handlers
from backend.api.security import (
    DOCS_URL,
    OPENAPI_URL,
    SecurityMiddleware,
    install_frontend_routes,
)
from backend.app_context import (
    APP_VERSION,
    NOTIFICATIONS,
    AppContext,
    ManagedService,
    ToolProbe,
    build_context,
    probe_tools,
)
from backend.core import assistant as assistant_service
from backend.core import notifications as notification_service
from backend.core.claude_client import (
    ApiKeyMaskingFilter,
    mask_secrets,
    take_api_key_from_environ,
)
from backend.core.guardrails import WriteOrigin
from backend.core.notifications import NotificationService, SubmittedJob
from backend.mcp_server import mount as mcp_mount
from backend.plugin_api import JsonValue
from backend.settings import REPO_ROOT, Settings, build_settings
from backend.workers import (
    knowledge_linker,
    measurement_analyzer,
    ppt_watcher,
    supervisor,
    vault_auditor,
    web_clipper,
)
from backend.workers.jobs import Job, JobHandle, JobKind
from backend.workers.supervisor import (
    SUPERVISOR,
    SupervisorClosedError,
    WorkerSupervisor,
)

logger = logging.getLogger(__name__)

APP_TITLE: Final = "Lab Second Brain"
FRONTEND_DIST: Final = REPO_ROOT / "frontend" / "dist"
ACCESS_LOGGER: Final = "uvicorn.access"
MASKED_LOGGERS: Final = ("", "uvicorn", "uvicorn.error", ACCESS_LOGGER)
APP_LOGGER: Final = "backend"
APP_LOG_FORMAT: Final = "%(levelprefix)s %(name)s: %(message)s"
STATUS_CHECK_INTERVAL_S: Final = ws.STATUS_CHECK_INTERVAL_S
INDEX_WAIT_SLICE_S: Final = 1.0

RouteInstaller = Callable[[FastAPI], None]
"""Adds routes before the frontend fallback (``/mcp`` in Step 3)."""
ServiceInstaller = Callable[[AppContext], None]
"""Registers Step 3 services in ``ctx.services`` during start-up."""

OPEN_ROUTERS: Final[tuple[APIRouter, ...]] = (
    system.router,
    settings_routes.router,
    jobs.router,
)
"""Routers that answer in every vault state (docs 05 1.7)."""
VAULT_ROUTERS: Final[tuple[APIRouter, ...]] = (
    notes.router,
    attachments.router,
    templates.router,
    clip.router,
    approvals.router,
    measurements.router,
    tables.router,
    lineage.router,
    canvas.router,
    assistant.router,
    git.router,
    audit.router,
    ppt.router,
    guardrails.router,
    notifications.router,
)
"""Routers that answer 503 ``vault_not_ready`` until the vault is ready."""

DEFAULT_ROUTE_INSTALLERS: Final[tuple[RouteInstaller, ...]] = (mcp_mount.mount_mcp,)
"""``/mcp`` and ``/mcp/`` before the frontend fallback (04 5.3)."""
DEFAULT_SERVICE_INSTALLERS: Final[tuple[ServiceInstaller, ...]] = (
    notification_service.install,
    supervisor.install,
    measurement_analyzer.install,
    ppt_watcher.install,
    knowledge_linker.install,
    vault_auditor.install,
    web_clipper.install,
    assistant_service.install,
    mcp_mount.install,
)
"""Every Step 3 service in the wave-3 order; lifecycles start in this order."""


# --- secrets --------------------------------------------------------------------------


class AccessLogMaskingFilter(logging.Filter):
    """Masks key-shaped text in uvicorn access records and keeps their ``args``.

    uvicorn's ``AccessFormatter`` unpacks ``record.args`` (client, method, path,
    version, status), so the arguments are masked one by one instead of being
    merged into the message as ``ApiKeyMaskingFilter`` does.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                mask_secrets(arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        record.msg = mask_secrets(str(record.msg))
        return True


def _masking_filter_for(logger_name: str) -> type[logging.Filter]:
    return (
        AccessLogMaskingFilter if logger_name == ACCESS_LOGGER else ApiKeyMaskingFilter
    )


def install_key_masking() -> None:
    """Make every app log line pass a key-masking filter (04 ch. 6), once.

    uvicorn's logging config gives the root logger no handler, so records of the
    ``backend`` loggers would end in ``logging.lastResort``, which has no filter
    and drops INFO. When neither root nor ``backend`` has a handler, ``backend``
    gets a stderr handler at INFO in uvicorn's format. Then every handler of the
    listed loggers gets ``ApiKeyMaskingFilter``; the access log's handlers get
    ``AccessLogMaskingFilter``.
    """
    app_logger = logging.getLogger(APP_LOGGER)
    if not logging.getLogger().handlers and not app_logger.handlers:
        app_logger.addHandler(_app_log_handler())
        if app_logger.level == logging.NOTSET:
            app_logger.setLevel(logging.INFO)
    for name in (*MASKED_LOGGERS, APP_LOGGER):
        masking = _masking_filter_for(name)
        for handler in logging.getLogger(name).handlers:
            if not any(isinstance(f, masking) for f in handler.filters):
                handler.addFilter(masking())


def _app_log_handler() -> logging.Handler:
    handler = logging.StreamHandler()
    handler.setLevel(logging.INFO)
    handler.setFormatter(DefaultFormatter(APP_LOG_FORMAT))
    return handler


# --- notification confirms -> jobs (docs 03 8.2) --------------------------------------


def _job_submitter(workers: WorkerSupervisor) -> notification_service.JobSubmitter:
    """Queue a confirmed action; ``None`` when no worker can take it now."""

    def submit(
        kind: str,
        key: str,
        payload: Mapping[str, JsonValue],
        *,
        origin: WriteOrigin,
        priority: int,
    ) -> SubmittedJob | None:
        try:
            job = Job(
                kind=cast(JobKind, kind),
                key=key,
                origin=origin,
                priority=priority,
                payload=dict(payload),
            )
            return workers.submit(job)
        except (ValueError, SupervisorClosedError):  # no worker runs it, or stopping
            return None

    return submit


def _job_finished_listener(
    notifications: NotificationService,
) -> Callable[[JobHandle], None]:
    def job_updated(handle: JobHandle) -> None:
        if handle.finished:
            notifications.job_finished(handle.id, handle.state)

    return job_updated


def connect_confirms_to_jobs(ctx: AppContext) -> bool:
    """Let ``NotificationService.confirm`` queue jobs through the supervisor.

    The confirmed action's ``args`` become the job's ``payload`` (the analyzer
    reads ``waive`` there), and a job that ends ``succeeded`` resolves its
    notification. ``False`` (nothing connected) without either service; confirm
    then answers ``executed: false`` with ``workers_unavailable``.
    """
    notifications = ctx.services.find(NOTIFICATIONS)
    workers = ctx.services.find(SUPERVISOR)
    if not isinstance(notifications, NotificationService):
        return False
    if not isinstance(workers, WorkerSupervisor):
        return False
    notifications.set_job_submitter(_job_submitter(workers))
    workers.jobs.subscribe(_job_finished_listener(notifications))
    return True


# --- lifecycle services ---------------------------------------------------------------


@dataclass
class _ServiceRunner:
    """Starts ``ctx.services`` lifecycles after the index is ready (04 5.3)."""

    ctx: AppContext
    started: list[ManagedService] = field(default_factory=list)

    async def run(self) -> None:
        while not self.ctx.index_ready.is_set():
            await run_in_threadpool(self.ctx.index_ready.wait, INDEX_WAIT_SLICE_S)
        for service in self.ctx.services.lifecycles():
            await service.start()
            self.started.append(service)

    async def stop(self) -> None:
        for service in reversed(self.started):
            try:
                await service.stop()
            except Exception:
                logger.exception("service %r did not stop cleanly", service)
        self.started.clear()


async def _cancel(task: asyncio.Task[None]) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def _lifespan(
    settings: Settings,
    *,
    tool_probe: ToolProbe,
    service_installers: Sequence[ServiceInstaller],
    status_interval_s: float,
) -> Callable[[FastAPI], contextlib.AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        install_key_masking()
        api_key = take_api_key_from_environ(os.environ)
        ctx = await run_in_threadpool(
            lambda: build_context(settings, api_key=api_key, tool_probe=tool_probe)
        )
        logger.info("%s", ctx.tools.log_line())
        runner = _ServiceRunner(ctx)
        tasks: list[asyncio.Task[None]] = []
        try:
            app.state.ctx = ctx
            ctx.hub.bind(asyncio.get_running_loop())
            for install in service_installers:
                install(ctx)
            connect_confirms_to_jobs(ctx)
            await run_in_threadpool(ctx.report_profile_problems)
            ctx.start_index()
            ctx.arm_human_commit_timer()
            tasks.append(
                asyncio.create_task(
                    ctx.hub.watch_status(ctx.status_payload, status_interval_s)
                )
            )
            tasks.append(asyncio.create_task(runner.run()))
            yield
        finally:
            for task in reversed(tasks):
                await _cancel(task)
            await runner.stop()
            ctx.hub.unbind()
            await run_in_threadpool(ctx.close)

    return lifespan


# --- the app --------------------------------------------------------------------------


def _include_routers(app: FastAPI) -> None:
    for router in OPEN_ROUTERS:
        app.include_router(router)
    for router in VAULT_ROUTERS:
        app.include_router(router, dependencies=[Depends(require_vault_ready)])
    app.include_router(
        profiles.router, dependencies=[Depends(require_vault_ready_for_changes)]
    )
    app.include_router(ws.router)


def create_app(
    settings: Settings | None = None,
    *,
    frontend_dist: Path = FRONTEND_DIST,
    route_installers: Sequence[RouteInstaller] = (),
    service_installers: Sequence[ServiceInstaller] = (),
    tool_probe: ToolProbe = probe_tools,
    status_interval_s: float = STATUS_CHECK_INTERVAL_S,
) -> FastAPI:
    """Build the application; ``settings`` default to ``build_settings(os.environ)``.

    Only the given installers run; ``app.state.route_installers`` and
    ``app.state.service_installers`` record them. The served app passes the
    ``DEFAULT_*`` lists. Docs routes (``/api/docs``, ``/api/openapi.json``) exist
    only with ``LSB_DEV=1``.
    """
    resolved = settings if settings is not None else build_settings(os.environ)
    app = FastAPI(
        title=APP_TITLE,
        version=APP_VERSION,
        docs_url=DOCS_URL if resolved.dev else None,
        openapi_url=OPENAPI_URL if resolved.dev else None,
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
        lifespan=_lifespan(
            resolved,
            tool_probe=tool_probe,
            service_installers=service_installers,
            status_interval_s=status_interval_s,
        ),
    )
    app.state.route_installers = tuple(route_installers)
    app.state.service_installers = tuple(service_installers)
    install_error_handlers(app)
    _include_routers(app)
    for install in route_installers:
        install(app)
    install_frontend_routes(app, frontend_dist)
    app.add_middleware(
        SecurityMiddleware, allowed_hosts=resolved.allowed_hosts, dev=resolved.dev
    )
    return app


app = create_app(
    route_installers=DEFAULT_ROUTE_INSTALLERS,
    service_installers=DEFAULT_SERVICE_INSTALLERS,
)
"""What uvicorn serves (``uvicorn backend.main:app``): every Step 3 service."""
