"""Each writing route acts with the origin docs 05 1.5 gives it (D-04).

``SPEC_TABLE`` is the table of 05 1.5 written down as data: the ``WriteOrigin`` of
every row there, the ``origin_detail`` of the "주체" column of chapter 3, and the
routes whose 주체 is ``—`` (they write no vault note: 1.5, last bullets). The
follow-up ``knowledge_sync`` jobs of ``decide`` and ``unlink`` (1.5, second
bullet) are part of their rows.

The check observes the app instead of reading its constants. Each probe sends a
real request to an app built with ``create_app`` over a seeded sample vault and
reads what the app recorded while the request and the jobs it caused ran:

- the audit log (``AuditLog``): origin and ``origin_detail`` of every batch;
- the jobs handed to ``WorkerSupervisor.submit`` (a spy that passes them on) and
  the audit records of the batches those jobs opened;
- for ``—`` rows, also the vault's Git ``HEAD``.

A second test compares the table's routes with the app's writing routes, so a new
writing route without a row fails.

Parts that need a service this machine cannot offer run with the fakes the other
API tests use (``OFFLINE_STAND_INS``); the origin is still read from what the app
recorded.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest
from fastapi import FastAPI

from backend.app_context import NOTIFICATIONS, AppContext
from backend.core import assistant as assistant_module
from backend.core import notifications
from backend.core.audit_log import AuditLog, AuditRecord
from backend.core.guardrails import WriteOrigin
from backend.core.notifications import NotificationService
from backend.core.proc import ToolResult
from backend.main import create_app
from backend.plugin_runner import EXIT_OK, OUTPUT_DIRNAME, RESULT_FILE
from backend.settings import Settings, build_settings
from backend.tests.claude_fakes import (
    FakeClaudeTransport,
    answer_stream,
    make_service,
    sse_response,
)
from backend.tests.conftest import (
    INDEX_READY_TIMEOUT_S,
    ApiTestClient,
    app_environ,
    open_api_client,
)
from backend.tests.test_api_clip import clipper_installer
from backend.tests.test_api_route_list import app_route_list
from backend.tests.test_api_tables import NOTE_PARAMS
from backend.tests.test_knowledge_linker import (
    IMPORT_PATH,
    MAGIC_SLIDE,
    SOURCE,
    add_candidate,
    answer,
    candidate,
    write_deck,
)
from backend.tests.test_safe_fetch import Route, StubServer
from backend.tests.test_web_clipper import article_html
from backend.tests.worker_fakes import FakeWorker
from backend.workers import (
    knowledge_linker,
    measurement_analyzer,
    ppt_watcher,
    vault_auditor,
)
from backend.workers import supervisor as supervisor_module
from backend.workers.jobs import JOBS, Job, JobHandle
from backend.workers.measurement_analyzer import MeasurementAnalyzer
from backend.workers.supervisor import SUPERVISOR, WorkerSupervisor

if TYPE_CHECKING:
    import httpx2 as httpx

HUMAN_EDIT: Final = WriteOrigin.HUMAN_EDIT.value
HUMAN_TRIGGERED: Final = WriteOrigin.HUMAN_TRIGGERED.value
AGENT: Final = WriteOrigin.AGENT.value
READ_METHODS: Final = frozenset({"GET", "HEAD"})
PATH_PARAMETER: Final = re.compile(r"\{[^}]*\}")
DETAIL_PLACEHOLDER: Final = re.compile(r"<[^>]*>")
PLACEHOLDER_VALUE: Final = r"[a-z0-9_-]+"
JOB_WAIT_S: Final = 30.0
AUDIT_TAIL: Final = 1000


# --- the table of docs 05 1.5 ---------------------------------------------------------


@dataclass(frozen=True)
class SpecRow:
    """One route of 05 1.5: its ``WriteOrigin`` (``None`` for ``—``) and detail.

    ``detail`` is the ``origin_detail`` of 05 chapter 3 (``<id>`` stands for any
    identifier); ``None`` where the chapter leaves it to the worker. ``case`` tells
    the two rows of one route apart. ``follow_ups`` are ``(job kind, origin)`` of
    jobs 1.5 says the request queues after its own batch. ``commits`` are the
    subjects of the Git commits a ``—`` row makes all the same (the adoption's
    bootstrap commit, 05 3.1 and 02 7.2).
    """

    method: str
    path: str
    origin: str | None
    detail: str | None = None
    case: str = ""
    follow_ups: frozenset[tuple[str, str]] = frozenset()
    commits: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        suffix = f" ({self.case})" if self.case else ""
        return f"{self.method} {self.path}{suffix}"


KNOWLEDGE_SYNC_AS_AGENT: Final = frozenset({("knowledge_sync", AGENT)})
BOOTSTRAP_COMMIT: Final = "[agent-snapshot] bootstrap"

SPEC_TABLE: Final[tuple[SpecRow, ...]] = (
    # human_edit
    SpecRow("PUT", "/api/notes/file", HUMAN_EDIT, "api:notes.save"),
    SpecRow("PATCH", "/api/notes/properties", HUMAN_EDIT, "api:notes.properties"),
    SpecRow("POST", "/api/notes", HUMAN_EDIT, "api:notes.create"),
    SpecRow("POST", "/api/notes/trash", HUMAN_EDIT, "api:notes.trash"),
    SpecRow("POST", "/api/templates/render", HUMAN_EDIT, "api:templates.render"),
    SpecRow(
        "POST",
        "/api/approvals/decide",
        HUMAN_EDIT,
        "api:approvals.decide",
        follow_ups=KNOWLEDGE_SYNC_AS_AGENT,
    ),
    SpecRow(
        "POST",
        "/api/approvals/unlink",
        HUMAN_EDIT,
        "api:approvals.unlink",
        follow_ups=KNOWLEDGE_SYNC_AS_AGENT,
    ),
    SpecRow("PUT", "/api/canvas/file", HUMAN_EDIT, "api:canvas.save"),
    SpecRow("POST", "/api/canvas", HUMAN_EDIT, "api:canvas.create"),
    SpecRow(
        "POST", "/api/canvas/export-lineage", HUMAN_EDIT, "api:canvas.export_lineage"
    ),
    SpecRow(
        "POST",
        "/api/notifications/{id}/confirm",
        HUMAN_EDIT,
        "api:pending.adopt",
        case="generated_blocked",
    ),
    # human_triggered
    SpecRow("POST", "/api/templates/batch", HUMAN_TRIGGERED, "api:templates.batch"),
    SpecRow("POST", "/api/clip/save", HUMAN_TRIGGERED, "worker:web_clipper"),
    SpecRow("POST", "/api/measurements/run", HUMAN_TRIGGERED, "plugin:<id>"),
    SpecRow("POST", "/api/measurements/reanalyze", HUMAN_TRIGGERED, "plugin:<id>"),
    SpecRow("POST", "/api/approvals/suggest", HUMAN_TRIGGERED, "llm:track_b"),
    SpecRow("POST", "/api/audit/run", HUMAN_TRIGGERED, "worker:vault_auditor"),
    SpecRow("POST", "/api/ppt/rescan", HUMAN_TRIGGERED, "worker:ppt_watcher"),
    SpecRow("POST", "/api/git/rollback", HUMAN_TRIGGERED, "system:rollback"),
    SpecRow("POST", "/api/notifications/{id}/confirm", HUMAN_TRIGGERED, case="other"),
    # — : no vault note is written (state files, app.sqlite, profile folders)
    SpecRow("POST", "/api/vault/adoption", None, commits=(BOOTSTRAP_COMMIT,)),
    SpecRow("POST", "/api/templates/link-options", None),
    SpecRow("POST", "/api/templates/preview", None),
    SpecRow("POST", "/api/templates/batch/preview", None),
    SpecRow("POST", "/api/templates/validate", None),
    SpecRow("POST", "/api/clip/preview", None),
    SpecRow("POST", "/api/tables/query", None),
    SpecRow("POST", "/api/tables/presets/{id}/run", None),
    SpecRow("POST", "/api/assistant/ask", None),
    SpecRow("DELETE", "/api/assistant/conversations/{id}", None),
    SpecRow("PUT", "/api/profiles/active", None),
    SpecRow("POST", "/api/profiles/{id}/clone", None),
    SpecRow("PUT", "/api/profiles/{id}/file", None),
    SpecRow("POST", "/api/profiles/{id}/validate", None),
    SpecRow("POST", "/api/profiles/{id}/trust", None),
    SpecRow("POST", "/api/profiles/reload", None),
    SpecRow("POST", "/api/notifications/{id}/dismiss", None),
)

OFFLINE_STAND_INS: Final = {
    "POST /api/approvals/suggest": "Claude answers through FakeClaudeTransport.",
    "POST /api/assistant/ask": "Claude answers through FakeClaudeTransport.",
    "DELETE /api/assistant/conversations/{id}": "The conversation is asked of the "
    "fake Claude first.",
    "POST /api/clip/save": "The page comes from a stub server on 127.0.0.1.",
    "POST /api/clip/preview": "The page comes from a stub server on 127.0.0.1.",
    "POST /api/measurements/run": "The plugin child is replaced by a launcher "
    "that writes a fixed result; the analyzer's own batch is real.",
    "POST /api/measurements/reanalyze": "As measurements/run.",
    "POST /api/ppt/rescan": "Importing a deck renders slides with LibreOffice, "
    "which the offline run cannot count on: the watch folder is empty, so the "
    "job writes nothing and the origin is read from the queued job.",
    "POST /api/notifications/{id}/confirm (other)": "The stored analyze action "
    "runs on a FakeWorker; the origin is read from the queued job.",
}
"""Rows whose probe stands a fake in for a service this machine does not offer."""


def _normalized(path: str) -> str:
    return PATH_PARAMETER.sub("{}", path)


def _detail_matches(expected: str, actual: str | None) -> bool:
    pieces = DETAIL_PLACEHOLDER.split(expected)
    pattern = PLACEHOLDER_VALUE.join(re.escape(piece) for piece in pieces)
    return actual is not None and re.fullmatch(pattern, actual) is not None


# --- what the app recorded ------------------------------------------------------------


@dataclass(frozen=True)
class Sighting:
    """One origin the app recorded: an audit record or a queued job."""

    origin: str
    detail: str | None
    job_kind: str | None


@dataclass
class Observation:
    """What a request and the jobs it caused recorded.

    ``direct`` are audit records of batches no queued job opened (the route's
    own); ``jobs`` are the jobs handed to the supervisor; ``job_writes`` are the
    audit records of their batches, tagged with the job's kind; ``commits`` are
    the subjects of the vault's new Git commits, oldest first.
    """

    direct: list[Sighting] = field(default_factory=list)
    jobs: list[Sighting] = field(default_factory=list)
    job_writes: list[Sighting] = field(default_factory=list)
    commits: list[str] = field(default_factory=list)


def _newest_seq(audit: AuditLog | None) -> int:
    """The last record's ``seq``; 0 before the vault has an audit log (adoption)."""
    newest = audit.tail(1) if audit is not None else []
    return newest[0].seq if newest else 0


def _origin_records_after(audit: AuditLog | None, mark: int) -> list[AuditRecord]:
    """Records newer than ``mark`` that name an origin, oldest first."""
    if audit is None:
        return []
    newest_first = [
        record
        for record in audit.tail(AUDIT_TAIL)
        if record.seq > mark and record.origin is not None
    ]
    return list(reversed(newest_first))


def _git(ctx: AppContext, *args: str) -> str:
    """Output of git in the vault; empty when it fails (no repository yet)."""
    result = subprocess.run(
        ["git", "-C", str(ctx.settings.vault_path), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def _git_head(ctx: AppContext) -> str:
    return _git(ctx, "rev-parse", "-q", "--verify", "HEAD")


def _commit_subjects_since(ctx: AppContext, head: str) -> list[str]:
    """Subjects of the commits after ``head`` (all of them when it is empty)."""
    revisions = f"{head}..HEAD" if head else "HEAD"
    log = _git(ctx, "log", "--reverse", "--format=%s", revisions)
    return log.splitlines()


@dataclass
class JobSpy:
    """Passes jobs on to the supervisor and keeps them with their handles."""

    supervisor: WorkerSupervisor
    submit: Callable[[Job], JobHandle]
    seen: list[tuple[Job, JobHandle | None]] = field(default_factory=list)

    def __call__(self, job: Job) -> JobHandle:
        try:
            handle = self.submit(job)
        except Exception:
            self.seen.append((job, None))
            raise
        self.seen.append((job, handle))
        return handle

    def finished_batches(self, ctx: AppContext) -> dict[str, str]:
        """``batch_id`` to job kind, once every seen job has finished."""
        assert self.supervisor.wait_idle(JOB_WAIT_S)
        jobs = ctx.services.get(JOBS)
        batches: dict[str, str] = {}
        for job, handle in self.seen:
            if handle is None:
                continue
            finished = jobs.wait(handle.id, JOB_WAIT_S)
            assert finished is not None, f"job {job.kind} did not finish"
            batches.update(dict.fromkeys(finished.batch_ids, job.kind))
        return batches


def observe(
    client: ApiTestClient,
    monkeypatch: pytest.MonkeyPatch,
    send: Callable[[], httpx.Response],
) -> Observation:
    """Send one request; collect the origins recorded until its jobs finished."""
    ctx = client.ctx
    mark = _newest_seq(ctx.audit)
    head = _git_head(ctx)
    observation = Observation()
    supervisor = ctx.services.find(SUPERVISOR)
    spy: JobSpy | None = None
    if isinstance(supervisor, WorkerSupervisor):
        spy = JobSpy(supervisor, supervisor.submit)
        monkeypatch.setattr(supervisor, "submit", spy)

    response = send()

    assert response.is_success, response.text
    batches = spy.finished_batches(ctx) if spy is not None else {}
    if spy is not None:
        monkeypatch.setattr(supervisor, "submit", spy.submit)
        observation.jobs = [
            Sighting(job.origin.value, None, job.kind) for job, _ in spy.seen
        ]
    for record in _origin_records_after(ctx.audit, mark):
        assert record.origin is not None
        kind = batches.get(record.batch_id or "")
        sighting = Sighting(record.origin, record.origin_detail, kind)
        if kind is None:
            observation.direct.append(sighting)
        else:
            observation.job_writes.append(sighting)
    observation.commits = _commit_subjects_since(ctx, head)
    return observation


# --- the probes -----------------------------------------------------------------------

SAMPLE_NOTE: Final = "10_Samples/S-261006-01.md"
NEW_NOTE: Final = "10_Samples/S-261010-01.md"
CANVAS: Final = "90_Dashboards/Device lineage.canvas"
NEW_CANVAS: Final = "90_Dashboards/Probe board.canvas"
PROBE_NODE: Final = {
    "id": "0123456789abcdef",
    "type": "text",
    "text": "probe",
    "x": 0,
    "y": 0,
    "width": 120,
    "height": 60,
}
DEVICE_ELN: Final = "device-lineage-eln"
EVIDENCE_LAB: Final = "evidence-lab"
CLONE_ID: Final = "my-lab"
PROFILE_YAML: Final = "profile.yaml"
MAGIC_CONCEPT: Final = "50_Concepts/Magic angle.md"
LINKED_SLIDE: Final = "Compare with [[Magic angle]] results."
RAMAN_PENDING: Final = "20_Measurements/Raman/Raman-261007-01.md"
RAMAN_DONE: Final = "20_Measurements/Raman/Raman-261006-01.md"
PLUGIN_RESULT: Final = {
    "fields": {"peak_position": 2680.5, "peak_width": 31.25, "intensity_ratio": 1.75},
    "plots": {"quicklook": "quicklook.png"},
    "quality": "ok",
    "quality_reasons": [],
}
PNG_BYTES: Final = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
KNOWLEDGE: Final = "30_Analysis/PPT_Knowledge/LabMeeting-261006.md"
KNOWLEDGE_TEXT: Final = (
    '---\ntype: ppt_knowledge\ntitle: "Lab meeting"\n---\n# Lab meeting\n\n'
    "Slide 01 links [[S-261006-01]].\n"
)
LINKER: Final = "worker:knowledge_linker"
SAMPLE_CSV: Final = b"date,material\n2026-10-06,graphene\n"
QUESTION: Final = "[[Raman-261006-01]] 2D 피크 폭은?"
ANSWER_TEXT: Final = "선폭은 39.3 cm⁻¹입니다."

Installer = Callable[[AppContext], None]


@dataclass
class Lab:
    """Opens apps over fresh folders for one probe; closed after the test."""

    root: Path
    monkeypatch: pytest.MonkeyPatch
    stack: ExitStack

    def settings(self, **overrides: str) -> Settings:
        folders = [self.root / name for name in ("vault", "state", "user_profiles")]
        for folder in folders:
            folder.mkdir(exist_ok=True)
        return build_settings(app_environ(*folders, **overrides))

    def open(
        self,
        *installers: Installer,
        settings: Settings | None = None,
        wait_index: bool = True,
    ) -> ApiTestClient:
        app = create_app(
            settings or self.settings(), service_installers=list(installers)
        )
        client = self.stack.enter_context(open_api_client(app))
        if wait_index:
            assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
        return client

    def observe(
        self, client: ApiTestClient, send: Callable[[], httpx.Response]
    ) -> Observation:
        return observe(client, self.monkeypatch, send)

    def stub(self) -> StubServer:
        server = StubServer().start()
        self.stack.callback(server.close)
        return server


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _if_match(ctx: AppContext, rel: str) -> dict[str, str]:
    return {"If-Match": f'"{_sha((ctx.settings.vault_path / rel).read_bytes())}"'}


def _activate(client: ApiTestClient, profile_id: str) -> None:
    client.ctx.registry.set_active(profile_id)
    assert client.ctx.indexer is not None
    client.ctx.indexer.on_profiles_changed()
    assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


def _entity(type_name: str) -> dict[str, object]:
    return {"form": {"kind": "entity", "id": type_name}, "values": {}}


def _notification_service(client: ApiTestClient) -> NotificationService:
    service = client.ctx.services.get(NOTIFICATIONS)
    assert isinstance(service, NotificationService)
    return service


def _fake_plugin_launch(job_dir: Path, *, timeout_s: float) -> ToolResult:
    (job_dir / OUTPUT_DIRNAME / "quicklook.png").write_bytes(PNG_BYTES)
    (job_dir / RESULT_FILE).write_text(json.dumps(PLUGIN_RESULT), encoding="utf-8")
    return ToolResult(EXIT_OK, b"", b"", 0.5)


def _analyzer_client(lab: Lab) -> ApiTestClient:
    lab.monkeypatch.setattr(measurement_analyzer, "launch_plugin", _fake_plugin_launch)
    lab.monkeypatch.setattr(MeasurementAnalyzer, "on_index_change", lambda s, c: None)
    return lab.open(
        notifications.install, supervisor_module.install, measurement_analyzer.install
    )


def _linker_client(lab: Lab) -> ApiTestClient:
    return lab.open(
        notifications.install, supervisor_module.install, knowledge_linker.install
    )


def _sync_all_decks(client: ApiTestClient) -> None:
    supervisor = client.ctx.services.get(SUPERVISOR)
    supervisor.submit(Job("knowledge_sync", "", WriteOrigin.AGENT))
    assert supervisor.wait_idle(JOB_WAIT_S)


def _clip_preview(lab: Lab, client: ApiTestClient) -> str:
    url = lab.stub().add("/article", Route(body=article_html().encode("utf-8")))
    response = client.post("/api/clip/preview", json={"url": url})
    assert response.status_code == 200, response.text
    return str(response.json()["clip_id"])


def _batch_preview(client: ApiTestClient) -> httpx.Response:
    return client.post(
        "/api/templates/batch/preview",
        files={"file": ("rows.csv", SAMPLE_CSV, "application/octet-stream")},
        data={"entity": "sample"},
    )


def _assistant_client(lab: Lab) -> tuple[ApiTestClient, FakeClaudeTransport]:
    client = lab.open(assistant_module.install)
    transport = FakeClaudeTransport()
    client.ctx.claude = make_service(transport)
    transport.queue(sse_response(answer_stream([(ANSWER_TEXT, [])])))
    return client, transport


def _ask(client: ApiTestClient) -> httpx.Response:
    return client.post(
        "/api/assistant/ask", json={"conversation_id": None, "question": QUESTION}
    )


def _clone(client: ApiTestClient) -> None:
    response = client.post(
        f"/api/profiles/{EVIDENCE_LAB}/clone", json={"new_id": CLONE_ID}
    )
    assert response.status_code == 201, response.text
    assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)


# human_edit


def probe_notes_save(lab: Lab) -> Observation:
    client = lab.open()
    text = (client.ctx.settings.vault_path / SAMPLE_NOTE).read_text(encoding="utf-8")
    return lab.observe(
        client,
        lambda: client.put(
            "/api/notes/file",
            params={"path": SAMPLE_NOTE},
            headers=_if_match(client.ctx, SAMPLE_NOTE),
            json={"text": text + "\nEdited.\n"},
        ),
    )


def probe_notes_properties(lab: Lab) -> Observation:
    client = lab.open()
    body = {"set": [{"key": "substrate", "value": "Si"}], "remove": []}
    return lab.observe(
        client,
        lambda: client.patch(
            "/api/notes/properties",
            params={"path": SAMPLE_NOTE},
            headers=_if_match(client.ctx, SAMPLE_NOTE),
            json=body,
        ),
    )


def probe_notes_create(lab: Lab) -> Observation:
    client = lab.open()
    body = {"path": NEW_NOTE, "text": "---\ntype: sample\n---\n# new\n"}
    return lab.observe(client, lambda: client.post("/api/notes", json=body))


def probe_notes_trash(lab: Lab) -> Observation:
    client = lab.open()
    return lab.observe(
        client,
        lambda: client.post(
            "/api/notes/trash",
            json={"path": SAMPLE_NOTE},
            headers=_if_match(client.ctx, SAMPLE_NOTE),
        ),
    )


def probe_templates_render(lab: Lab) -> Observation:
    client = lab.open()
    _activate(client, DEVICE_ELN)
    return lab.observe(
        client, lambda: client.post("/api/templates/render", json=_entity("cooldown"))
    )


def probe_approvals_decide(lab: Lab) -> Observation:
    client = _linker_client(lab)
    write_deck(client.ctx, [MAGIC_SLIDE])
    path = add_candidate(client.ctx, candidate(1, MAGIC_SLIDE, "Magic angle"))
    _sync_all_decks(client)
    return lab.observe(
        client,
        lambda: client.post(
            "/api/approvals/decide",
            json={"path": path, "decision": "approved"},
            headers=_if_match(client.ctx, path),
        ),
    )


def probe_approvals_unlink(lab: Lab) -> Observation:
    client = _linker_client(lab)
    write_deck(client.ctx, [LINKED_SLIDE])
    _sync_all_decks(client)
    body = {"import_path": IMPORT_PATH, "slide_number": 1, "target_note": MAGIC_CONCEPT}
    return lab.observe(client, lambda: client.post("/api/approvals/unlink", json=body))


def probe_canvas_save(lab: Lab) -> Observation:
    client = lab.open()
    current = client.get("/api/canvas/file", params={"path": CANVAS}).json()
    document = current["document"]
    document["nodes"].append(PROBE_NODE)
    return lab.observe(
        client,
        lambda: client.put(
            "/api/canvas/file",
            params={"path": CANVAS},
            headers={"If-Match": f'"{current["sha256"]}"'},
            json={"document": document},
        ),
    )


def probe_canvas_create(lab: Lab) -> Observation:
    client = lab.open()
    return lab.observe(
        client, lambda: client.post("/api/canvas", json={"path": NEW_CANVAS})
    )


def probe_canvas_export_lineage(lab: Lab) -> Observation:
    client = lab.open()
    return lab.observe(
        client, lambda: client.post("/api/canvas/export-lineage", json={"filter": {}})
    )


def probe_confirm_generated_blocked(lab: Lab) -> Observation:
    client = lab.open(notifications.install)
    ctx = client.ctx
    writer = ctx.writer
    assert writer is not None
    with writer.batch(WriteOrigin.AGENT, LINKER, "sync") as batch:
        batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT)
    target = ctx.settings.vault_path / KNOWLEDGE
    target.write_text(target.read_text(encoding="utf-8") + "\nMine.\n", "utf-8")
    with pytest.raises(Exception, match="generated_file_edited"):
        with writer.batch(WriteOrigin.AGENT, LINKER, "sync") as batch:
            batch.write_generated(KNOWLEDGE, KNOWLEDGE_TEXT + "\nSlide 02.\n")
    [entry] = ctx.vault_state.pending.list()
    notification = _notification_service(client).notify(
        "generated_blocked",
        {"pending_id": entry.id, "reason": entry.reason},
        entry.new_sha256,
        path=KNOWLEDGE,
    )
    assert notification is not None
    return lab.observe(
        client,
        lambda: client.post(
            f"/api/notifications/{notification.id}/confirm",
            headers=_if_match(ctx, KNOWLEDGE),
        ),
    )


# human_triggered


def probe_templates_batch(lab: Lab) -> Observation:
    client = lab.open()
    preview = _batch_preview(client)
    assert preview.status_code == 200, preview.text
    body = {"job_id": preview.json()["job_id"]}
    return lab.observe(client, lambda: client.post("/api/templates/batch", json=body))


def probe_clip_save(lab: Lab) -> Observation:
    client = lab.open(clipper_installer())
    body = {"clip_id": _clip_preview(lab, client), "target": "literature"}
    return lab.observe(client, lambda: client.post("/api/clip/save", json=body))


def probe_measurements_run(lab: Lab) -> Observation:
    client = _analyzer_client(lab)
    body = {"paths": [RAMAN_PENDING]}
    return lab.observe(client, lambda: client.post("/api/measurements/run", json=body))


def probe_measurements_reanalyze(lab: Lab) -> Observation:
    client = _analyzer_client(lab)
    body = {"path": RAMAN_DONE, "waive": ["overwrite"]}
    return lab.observe(
        client, lambda: client.post("/api/measurements/reanalyze", json=body)
    )


def probe_approvals_suggest(lab: Lab) -> Observation:
    client = _linker_client(lab)
    write_deck(client.ctx, [MAGIC_SLIDE])
    client.ctx.claude = make_service(
        FakeClaudeTransport([answer((1, MAGIC_SLIDE, "Magic angle", 0.8))])
    )
    return lab.observe(
        client,
        lambda: client.post("/api/approvals/suggest", json={"source_path": SOURCE}),
    )


def probe_audit_run(lab: Lab) -> Observation:
    client = lab.open(
        notifications.install, supervisor_module.install, vault_auditor.install
    )
    return lab.observe(client, lambda: client.post("/api/audit/run"))


def probe_ppt_rescan(lab: Lab) -> Observation:
    empty_watch = lab.root / "ppt_watch"
    empty_watch.mkdir()
    settings = lab.settings(PPT_WATCH_PATH=str(empty_watch))
    client = lab.open(supervisor_module.install, ppt_watcher.install, settings=settings)
    return lab.observe(client, lambda: client.post("/api/ppt/rescan"))


def probe_git_rollback(lab: Lab) -> Observation:
    client = lab.open()
    writer = client.ctx.writer
    assert writer is not None
    with writer.batch(
        WriteOrigin.HUMAN_TRIGGERED, "plugin:raman_spectrum", "analyze"
    ) as batch:
        batch.patch_frontmatter(RAMAN_DONE, {"quality": "check"})
        batch_id = batch.id
    return lab.observe(
        client, lambda: client.post("/api/git/rollback", json={"batch_id": batch_id})
    )


def probe_confirm_other(lab: Lab) -> Observation:
    client = lab.open(notifications.install, supervisor_module.install)
    client.ctx.services.get(SUPERVISOR).register(FakeWorker("analyzer", {"analyze"}))
    notification = _notification_service(client).notify(
        "analysis_needs_path", {"field": "raw_path"}, "note-sha", path=RAMAN_PENDING
    )
    assert notification is not None
    return lab.observe(
        client, lambda: client.post(f"/api/notifications/{notification.id}/confirm")
    )


# —


def probe_vault_adoption(lab: Lab) -> Observation:
    settings = lab.settings()
    (settings.vault_path / "Existing.md").write_text("# mine\n", encoding="utf-8")
    client = lab.open(settings=settings, wait_index=False)
    body = {"profile_id": "computational-sim"}
    return lab.observe(client, lambda: client.post("/api/vault/adoption", json=body))


def probe_templates_link_options(lab: Lab) -> Observation:
    client = lab.open()
    _activate(client, DEVICE_ELN)
    body = {"form": {"kind": "action", "id": "new_run"}, "field": "device"}
    return lab.observe(
        client, lambda: client.post("/api/templates/link-options", json=body)
    )


def probe_templates_preview(lab: Lab) -> Observation:
    client = lab.open()
    _activate(client, DEVICE_ELN)
    return lab.observe(
        client,
        lambda: client.post("/api/templates/preview", json=_entity("cooldown")),
    )


def probe_templates_batch_preview(lab: Lab) -> Observation:
    client = lab.open()
    return lab.observe(client, lambda: _batch_preview(client))


def probe_templates_validate(lab: Lab) -> Observation:
    client = lab.open()
    body = {"text": "---\ntype: x\n---\n{{ a | yaml }}\n"}
    return lab.observe(
        client, lambda: client.post("/api/templates/validate", json=body)
    )


def probe_clip_preview(lab: Lab) -> Observation:
    client = lab.open(clipper_installer())
    return lab.observe(client, lambda: _clip_response(lab, client))


def _clip_response(lab: Lab, client: ApiTestClient) -> httpx.Response:
    url = lab.stub().add("/article", Route(body=article_html().encode("utf-8")))
    return client.post("/api/clip/preview", json={"url": url})


def probe_tables_query(lab: Lab) -> Observation:
    client = lab.open()
    return lab.observe(
        client, lambda: client.post("/api/tables/query", json={"type": "sample"})
    )


def probe_tables_preset_run(lab: Lab) -> Observation:
    client = lab.open()
    [preset, *_] = client.get("/api/tables/presets").json()["items"]
    params = NOTE_PARAMS.get(preset["id"], {})
    return lab.observe(
        client,
        lambda: client.post(
            f"/api/tables/presets/{preset['id']}/run", json={"params": params}
        ),
    )


def probe_assistant_ask(lab: Lab) -> Observation:
    client, _ = _assistant_client(lab)
    return lab.observe(client, lambda: _ask(client))


def probe_assistant_delete(lab: Lab) -> Observation:
    client, _ = _assistant_client(lab)
    asked = _ask(client)
    assert asked.status_code == 200, asked.text
    listed = client.get("/api/assistant/conversations").json()["items"]
    conversation_id = listed[0]["id"]
    return lab.observe(
        client,
        lambda: client.delete(f"/api/assistant/conversations/{conversation_id}"),
    )


def probe_profiles_active(lab: Lab) -> Observation:
    client = lab.open()
    body = {"profile_id": DEVICE_ELN}
    observation = lab.observe(
        client, lambda: client.put("/api/profiles/active", json=body)
    )
    assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
    return observation


def probe_profiles_clone(lab: Lab) -> Observation:
    client = lab.open()
    body = {"new_id": CLONE_ID}
    observation = lab.observe(
        client, lambda: client.post(f"/api/profiles/{EVIDENCE_LAB}/clone", json=body)
    )
    assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
    return observation


def probe_profiles_file(lab: Lab) -> Observation:
    client = lab.open()
    _clone(client)
    url = f"/api/profiles/{CLONE_ID}/file"
    current = client.get(url, params={"path": PROFILE_YAML}).json()
    observation = lab.observe(
        client,
        lambda: client.put(
            url,
            params={"path": PROFILE_YAML},
            headers={"If-Match": f'"{current["sha256"]}"'},
            json={"text": current["text"] + "\n"},
        ),
    )
    assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
    return observation


def probe_profiles_validate(lab: Lab) -> Observation:
    client = lab.open()
    return lab.observe(
        client,
        lambda: client.post(f"/api/profiles/{EVIDENCE_LAB}/validate", json={}),
    )


def probe_profiles_trust(lab: Lab) -> Observation:
    client = lab.open()
    _clone(client)
    refused = client.put("/api/profiles/active", json={"profile_id": CLONE_ID})
    assert refused.status_code == 409, refused.text
    files = [
        {"path": item["path"], "sha256": item["sha256"]}
        for item in refused.json()["error"]["details"]["files"]
    ]
    return lab.observe(
        client,
        lambda: client.post(f"/api/profiles/{CLONE_ID}/trust", json={"files": files}),
    )


def probe_profiles_reload(lab: Lab) -> Observation:
    client = lab.open()
    observation = lab.observe(client, lambda: client.post("/api/profiles/reload"))
    assert client.ctx.wait_index_ready(INDEX_READY_TIMEOUT_S)
    return observation


def probe_notifications_dismiss(lab: Lab) -> Observation:
    client = lab.open(notifications.install)
    notification = _notification_service(client).notify(
        "analysis_needs_path", {"field": "raw_path"}, "note-sha", path=RAMAN_PENDING
    )
    assert notification is not None
    return lab.observe(
        client, lambda: client.post(f"/api/notifications/{notification.id}/dismiss")
    )


@dataclass(frozen=True)
class Probe:
    """How to exercise one row; ``writes`` when the row must leave audit records."""

    run: Callable[[Lab], Observation]
    writes: bool = True


PROBES: Final[dict[str, Probe]] = {
    "PUT /api/notes/file": Probe(probe_notes_save),
    "PATCH /api/notes/properties": Probe(probe_notes_properties),
    "POST /api/notes": Probe(probe_notes_create),
    "POST /api/notes/trash": Probe(probe_notes_trash),
    "POST /api/templates/render": Probe(probe_templates_render),
    "POST /api/approvals/decide": Probe(probe_approvals_decide),
    "POST /api/approvals/unlink": Probe(probe_approvals_unlink),
    "PUT /api/canvas/file": Probe(probe_canvas_save),
    "POST /api/canvas": Probe(probe_canvas_create),
    "POST /api/canvas/export-lineage": Probe(probe_canvas_export_lineage),
    "POST /api/notifications/{id}/confirm (generated_blocked)": Probe(
        probe_confirm_generated_blocked
    ),
    "POST /api/templates/batch": Probe(probe_templates_batch),
    "POST /api/clip/save": Probe(probe_clip_save),
    "POST /api/measurements/run": Probe(probe_measurements_run),
    "POST /api/measurements/reanalyze": Probe(probe_measurements_reanalyze),
    "POST /api/approvals/suggest": Probe(probe_approvals_suggest),
    "POST /api/audit/run": Probe(probe_audit_run),
    "POST /api/ppt/rescan": Probe(probe_ppt_rescan, writes=False),
    "POST /api/git/rollback": Probe(probe_git_rollback),
    "POST /api/notifications/{id}/confirm (other)": Probe(
        probe_confirm_other, writes=False
    ),
    "POST /api/vault/adoption": Probe(probe_vault_adoption, writes=False),
    "POST /api/templates/link-options": Probe(probe_templates_link_options, False),
    "POST /api/templates/preview": Probe(probe_templates_preview, False),
    "POST /api/templates/batch/preview": Probe(probe_templates_batch_preview, False),
    "POST /api/templates/validate": Probe(probe_templates_validate, False),
    "POST /api/clip/preview": Probe(probe_clip_preview, False),
    "POST /api/tables/query": Probe(probe_tables_query, False),
    "POST /api/tables/presets/{id}/run": Probe(probe_tables_preset_run, False),
    "POST /api/assistant/ask": Probe(probe_assistant_ask, False),
    "DELETE /api/assistant/conversations/{id}": Probe(probe_assistant_delete, False),
    "PUT /api/profiles/active": Probe(probe_profiles_active, False),
    "POST /api/profiles/{id}/clone": Probe(probe_profiles_clone, False),
    "PUT /api/profiles/{id}/file": Probe(probe_profiles_file, False),
    "POST /api/profiles/{id}/validate": Probe(probe_profiles_validate, False),
    "POST /api/profiles/{id}/trust": Probe(probe_profiles_trust, False),
    "POST /api/profiles/reload": Probe(probe_profiles_reload, False),
    "POST /api/notifications/{id}/dismiss": Probe(probe_notifications_dismiss, False),
}


# --- checks ---------------------------------------------------------------------------


def origin_mismatches(row: SpecRow, seen: Observation, writes: bool) -> list[str]:
    """What the app recorded against what the row says; empty when they agree.

    The route's own batches carry the row's origin and detail. Jobs the route
    queued and their batches carry the row's origin; their details are the
    worker's (1.5), so the row's detail has to be one of them. Follow-up jobs
    of the row write with the origin 1.5 gives them.
    """
    if row.origin is None:
        return _mismatches_of_no_origin_row(row, seen)
    own_jobs = [job for job in seen.jobs if not _is_follow_up(row, job)]
    own_kinds = {job.job_kind for job in own_jobs}
    own_writes = [item for item in seen.job_writes if item.job_kind in own_kinds]
    follow_writes = [item for item in seen.job_writes if item not in own_writes]
    problems = [
        f"recorded {item} instead of origin {row.origin}"
        for item in [*seen.direct, *own_jobs, *own_writes]
        if item.origin != row.origin
    ]
    problems += _detail_mismatches(row, seen.direct, own_writes)
    problems += _follow_up_mismatches(row, follow_writes)
    if not seen.direct and not own_jobs:
        problems.append("the request recorded no batch and queued no job")
    if writes and not seen.direct and not own_writes:
        problems.append("the request and its jobs left no audit record")
    return problems


def _is_follow_up(row: SpecRow, job: Sighting) -> bool:
    return (job.job_kind or "", job.origin) in row.follow_ups


def _detail_mismatches(
    row: SpecRow, direct: list[Sighting], job_writes: list[Sighting]
) -> list[str]:
    if row.detail is None:
        return []
    expected = row.detail
    problems = [
        f"recorded {item} instead of detail {expected}"
        for item in direct
        if not _detail_matches(expected, item.detail)
    ]
    if job_writes and not any(_detail_matches(expected, w.detail) for w in job_writes):
        problems.append(f"no batch of the queued jobs has detail {expected}")
    return problems


def _follow_up_mismatches(row: SpecRow, follow_writes: list[Sighting]) -> list[str]:
    origins = dict(row.follow_ups)
    return [
        f"follow-up job wrote {item}"
        for item in follow_writes
        if origins.get(item.job_kind or "") != item.origin
    ]


def _mismatches_of_no_origin_row(row: SpecRow, seen: Observation) -> list[str]:
    problems = [f"recorded {item}" for item in [*seen.direct, *seen.job_writes]]
    problems += [f"queued {item}" for item in seen.jobs]
    if seen.commits != list(row.commits):
        problems.append(f"made the commits {seen.commits}")
    return problems


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Lab]:
    # Periodic ticks are not what is tested: only requests and what they cause run.
    monkeypatch.setattr(WorkerSupervisor, "run_tick", lambda self: None)
    root = tmp_path / "lab"
    root.mkdir()
    with ExitStack() as stack:
        yield Lab(root, monkeypatch, stack)


@pytest.mark.parametrize("row", SPEC_TABLE, ids=lambda row: row.id)
def test_route_origins_match_spec_table(row: SpecRow, lab: Lab) -> None:
    probe = PROBES[row.id]

    seen = probe.run(lab)

    assert origin_mismatches(row, seen, probe.writes) == []


def _app_writing_routes(app: FastAPI) -> set[tuple[str, str]]:
    return {
        (route["method"], _normalized(route["path"]))
        for route in app_route_list(app)
        if route["method"] not in READ_METHODS
    }


def test_route_origins_match_spec_table_covers_every_writing_route(
    app_settings: Settings,
) -> None:
    table = {(row.method, _normalized(row.path)) for row in SPEC_TABLE}

    assert table == _app_writing_routes(create_app(app_settings))


def test_route_origins_match_spec_table_has_a_probe_per_row() -> None:
    assert sorted(row.id for row in SPEC_TABLE) == sorted(PROBES)
    assert set(OFFLINE_STAND_INS) <= set(PROBES)


# --- the checks catch what they should ------------------------------------------------


def _row(
    origin: str | None,
    detail: str | None = None,
    *,
    follow_ups: frozenset[tuple[str, str]] = frozenset(),
    commits: tuple[str, ...] = (),
) -> SpecRow:
    return SpecRow(
        "POST", "/api/x", origin, detail, follow_ups=follow_ups, commits=commits
    )


def test_origin_mismatches_with_wrong_origin_or_detail_reports_them() -> None:
    seen = Observation(direct=[Sighting(AGENT, "api:x.y", None)])

    problems = origin_mismatches(_row(HUMAN_EDIT, "api:x.z"), seen, writes=True)

    assert len(problems) == 2


def test_origin_mismatches_with_unlisted_agent_job_reports_it() -> None:
    seen = Observation(
        direct=[Sighting(HUMAN_EDIT, "api:x.y", None)],
        jobs=[Sighting(AGENT, None, "knowledge_sync")],
    )

    strict = origin_mismatches(_row(HUMAN_EDIT, "api:x.y"), seen, writes=True)
    allowed = origin_mismatches(
        _row(HUMAN_EDIT, "api:x.y", follow_ups=KNOWLEDGE_SYNC_AS_AGENT),
        seen,
        writes=True,
    )

    assert strict and allowed == []


def test_origin_mismatches_of_no_origin_row_with_any_record_reports_it() -> None:
    quiet = Observation()
    committed = Observation(commits=[BOOTSTRAP_COMMIT])
    queued = Observation(jobs=[Sighting(HUMAN_TRIGGERED, None, "analyze")])
    adopting = _row(None, commits=(BOOTSTRAP_COMMIT,))

    assert origin_mismatches(_row(None), quiet, writes=False) == []
    assert origin_mismatches(_row(None), committed, writes=False)
    assert origin_mismatches(_row(None), queued, writes=False)
    assert origin_mismatches(adopting, committed, writes=False) == []
    assert origin_mismatches(adopting, quiet, writes=False)


def test_origin_mismatches_with_nothing_recorded_reports_it() -> None:
    assert origin_mismatches(_row(HUMAN_EDIT), Observation(), writes=False)


def test_detail_matches_reads_placeholder_as_identifier() -> None:
    assert _detail_matches("plugin:<id>", "plugin:raman_spectrum")
    assert not _detail_matches("plugin:<id>", "worker:raman")
    assert not _detail_matches("api:notes.save", None)
