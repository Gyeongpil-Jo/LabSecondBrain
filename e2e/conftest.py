"""Session container, settle wait and helpers of the end-to-end tests (docs 07 5.4).

One container runs for the whole session: the compose project ``lsb-e2e`` started
with ``e2e/compose.env``. Its vault and user profile folders live under
``data/e2e/`` (wiped at the start); the user's ``.env``, vault and state volume are
never read or written. The tests run in file-name order against that one container.

Everything here talks to the container over HTTP on 127.0.0.1, through ``docker``
commands, or reads the bind-mounted vault on the host (files, the audit log and
``git`` with read-only commands). Nothing imports ``backend``.

``LSB_E2E_KEEP=1`` keeps the container up after the run (for development); the
default is ``docker compose down -v``.

The screen smoke tests (layer 3, marker ``ui``) share the same session container and
drive it with ``pytest-playwright``'s sync API: headless Chromium, 1600x900 at scale
2, Korean, light theme. The browser is looked up in ``PLAYWRIGHT_BROWSERS_PATH``,
which defaults to ``<repository>/.cache/ms-playwright`` (07 2). Captures go to
``data/e2e/shots/<id>.png``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final, TypeVar
from zoneinfo import ZoneInfo

import httpx2
import pytest
import yaml
from playwright.sync_api import ConsoleMessage, Error, Page, Request, Response

Json = dict[str, Any]
T = TypeVar("T")

# --- locations and compose values ---------------------------------------------------

REPO_ROOT: Final = Path(__file__).resolve().parent.parent
COMPOSE_ENV_FILE: Final = REPO_ROOT / "e2e" / "compose.env"
COMPOSE_PROJECT: Final = "lsb-e2e"
E2E_DATA_DIR: Final = REPO_ROOT / "data" / "e2e"
LOG_DIR: Final = E2E_DATA_DIR / "logs"
KEEP_ENV: Final = "LSB_E2E_KEEP"
SHOTS_DIR: Final = E2E_DATA_DIR / "shots"
# 07 2: the tests find Chromium here unless PLAYWRIGHT_BROWSERS_PATH is set.
os.environ.setdefault(
    "PLAYWRIGHT_BROWSERS_PATH", str(REPO_ROOT / ".cache" / "ms-playwright")
)


def read_env_file(path: Path) -> dict[str, str]:
    """``KEY=VALUE`` lines of a compose env file (comments and blanks skipped)."""
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        values[key.strip()] = value.strip()
    return values


COMPOSE_VALUES: Final = read_env_file(COMPOSE_ENV_FILE)
APP_PORT: Final = int(COMPOSE_VALUES["APP_PORT"])
CONTAINER: Final = COMPOSE_VALUES["LSB_CONTAINER_NAME"]
VAULT_DIR: Final = (REPO_ROOT / COMPOSE_VALUES["VAULT_PATH"]).resolve()
USER_PROFILES_DIR: Final = (REPO_ROOT / COMPOSE_VALUES["USER_PROFILES_PATH"]).resolve()
if not all(E2E_DATA_DIR in d.parents for d in (VAULT_DIR, USER_PROFILES_DIR)):
    raise RuntimeError("e2e/compose.env must keep its folders under data/e2e/")

BASE_URL: Final = f"http://127.0.0.1:{APP_PORT}"
ORIGIN: Final = BASE_URL
BROWSER_HEADERS: Final = {"Origin": ORIGIN, "X-LSB-Request": "1"}
UNSAFE_METHODS: Final = frozenset({"POST", "PUT", "PATCH", "DELETE"})
APP_TIMEZONE: Final = ZoneInfo("Asia/Seoul")  # compose default TZ (07 2)

# --- timing (07 5.4) ------------------------------------------------------------------

SETTLE_TIMEOUT_S: Final = 180.0
SETTLE_INTERVAL_S: Final = 1.0
JOB_TIMEOUT_S: Final = 120.0
JOB_INTERVAL_S: Final = 0.5
COMPOSE_UP_TIMEOUT_S: Final = 900.0
COMMAND_TIMEOUT_S: Final = 120.0
HTTP_TIMEOUT_S: Final = 60.0

TERMINAL_JOB_STATES: Final = frozenset({"succeeded", "failed", "suspended"})
SAMPLE_DECK_NAME: Final = "LabMeeting-261118"
SAMPLE_DECK_SOURCE: Final = "apoE-FH/LabMeeting-261118.pptx"


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def today_in_app() -> str:
    """Today's date in the container's time zone, ``YYYY-MM-DD``."""
    return datetime.fromtimestamp(time.time(), APP_TIMEZONE).date().isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


# --- commands -------------------------------------------------------------------------


def docker_env() -> dict[str, str]:
    """Environment of every docker command: current uid/gid, no API key (07 5.4)."""
    env = dict(os.environ)
    env["PUID"] = str(os.getuid())
    env["PGID"] = str(os.getgid())
    env["ANTHROPIC_API_KEY"] = ""
    return env


def run_command(
    args: Sequence[str],
    *,
    timeout: float = COMMAND_TIMEOUT_S,
    check: bool = True,
    env: Mapping[str, str] | None = None,
    cwd: Path = REPO_ROOT,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        list(args),
        cwd=cwd,
        env=dict(env) if env is not None else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"{' '.join(args)} exited {result.returncode}\n"
            f"stdout: {result.stdout[-4000:]}\nstderr: {result.stderr[-4000:]}"
        )
    return result


def docker(
    *args: str, timeout: float = COMMAND_TIMEOUT_S, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return run_command(
        ["docker", *args], timeout=timeout, check=check, env=docker_env()
    )


def compose(
    *args: str, timeout: float = COMMAND_TIMEOUT_S, check: bool = True
) -> subprocess.CompletedProcess[str]:
    """``docker compose --env-file e2e/compose.env -p lsb-e2e <args>``."""
    return docker(
        "compose",
        "--env-file",
        str(COMPOSE_ENV_FILE),
        "-p",
        COMPOSE_PROJECT,
        *args,
        timeout=timeout,
        check=check,
    )


def compose_up() -> None:
    compose("up", "-d", "--build", "--wait", timeout=COMPOSE_UP_TIMEOUT_S)


def compose_logs() -> str:
    result = compose("logs", "--no-color", "--timestamps", check=False)
    return result.stdout + result.stderr


def container_logs() -> str:
    """``docker logs`` of the running container: stdout and stderr."""
    result = docker("logs", CONTAINER, check=False)
    return result.stdout + result.stderr


def repo_status() -> str:
    """``git status --porcelain`` of the app repository (read-only)."""
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return run_command(
        ["git", "-C", str(REPO_ROOT), "status", "--porcelain"], env=env
    ).stdout


def empty_folder(folder: Path) -> None:
    for child in folder.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def reset_data_dir() -> None:
    """07 5.4: only ``data/e2e/`` is wiped and created again at the start.

    The two bind-mount sources are emptied, not removed: Docker Desktop (macOS) kept
    answering "bind source path does not exist" for a mount source that was deleted
    and created again under the same path, until something else looked it up.
    """
    E2E_DATA_DIR.mkdir(parents=True, exist_ok=True)
    mount_sources = {VAULT_DIR, USER_PROFILES_DIR}
    for child in E2E_DATA_DIR.iterdir():
        if child in mount_sources and child.is_dir() and not child.is_symlink():
            empty_folder(child)
        elif child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    for folder in (VAULT_DIR, USER_PROFILES_DIR, LOG_DIR):
        folder.mkdir(parents=True, exist_ok=True)


# --- vault on the host (read-only) ----------------------------------------------------

GIT_READ_ENV: Final = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_TERMINAL_PROMPT": "0",
    "LC_ALL": "C",
}


@dataclass(frozen=True)
class Commit:
    sha: str
    subject: str
    trailers: Mapping[str, str]
    files: tuple[str, ...]

    def has_prefix(self, prefix: str) -> bool:
        return self.subject.startswith(prefix)


def split_frontmatter(text: str) -> tuple[Json, str]:
    """YAML frontmatter as a mapping and the body after the closing ``---``."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 3)
    if end < 0:
        return {}, text
    data = yaml.safe_load(text[4 : end + 1]) or {}
    if not isinstance(data, dict):
        raise AssertionError(f"frontmatter is not a mapping: {data!r}")
    return data, text[end + len("\n---\n") :]


class Vault:
    """The bind-mounted vault, read on the host; ``git`` is used read-only."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, rel: str) -> Path:
        return self.root / rel

    def exists(self, rel: str) -> bool:
        return self.path(rel).is_file()

    def read_bytes(self, rel: str) -> bytes:
        return self.path(rel).read_bytes()

    def read_text(self, rel: str) -> str:
        return self.read_bytes(rel).decode("utf-8")

    def frontmatter(self, rel: str) -> Json:
        return split_frontmatter(self.read_text(rel))[0]

    def files(self, suffixes: tuple[str, ...] | None = None) -> list[str]:
        """Vault-relative NFC paths of every file outside ``.git``."""
        found: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [name for name in dirnames if name != ".git"]
            for name in filenames:
                if suffixes is not None and not name.endswith(suffixes):
                    continue
                rel = (Path(dirpath) / name).relative_to(self.root).as_posix()
                found.append(nfc(rel))
        return sorted(found)

    def hashes(self, suffixes: tuple[str, ...] | None = None) -> dict[str, str]:
        return {rel: sha256_file(self.path(rel)) for rel in self.files(suffixes)}

    def find(self, name: str) -> list[str]:
        return [rel for rel in self.files() if rel.rsplit("/", 1)[-1] == name]

    def audit_records(self) -> list[Json]:
        log = self.path(".labsb/audit_log.jsonl")
        if not log.is_file():
            return []
        lines = log.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def git(self, *args: str) -> str:
        env = dict(os.environ)
        env.update(GIT_READ_ENV)
        return run_command(
            ["git", "--no-optional-locks", "-C", str(self.root), *args], env=env
        ).stdout

    def head(self) -> str:
        return self.git("rev-parse", "HEAD").strip()

    def status_porcelain(self) -> str:
        return self.git("status", "--porcelain=v1", "--untracked-files=all")

    def commit(self, sha: str) -> Commit:
        subject = self.git("show", "-s", "--format=%s", sha).strip()
        raw_trailers = self.git(
            "show", "-s", "--format=%(trailers:only,unfold)", sha
        ).splitlines()
        trailers: dict[str, str] = {}
        for line in raw_trailers:
            key, sep, value = line.partition(":")
            if sep:
                trailers[key.strip()] = value.strip()
        names = self.git(
            "diff-tree", "--root", "-r", "--no-renames", "--no-commit-id",
            "--name-only", "-z", sha,
        )  # fmt: skip
        files = tuple(nfc(name) for name in names.split("\0") if name)
        return Commit(sha=sha, subject=subject, trailers=trailers, files=files)

    def commits(self, since: str | None = None) -> list[Commit]:
        """Commits of HEAD newest first; ``since`` (exclusive) limits the range."""
        spec = f"{since}..HEAD" if since else "HEAD"
        shas = self.git("log", "--format=%H", spec).split()
        return [self.commit(sha) for sha in shas]


# --- HTTP -----------------------------------------------------------------------------


class Api:
    """``httpx2`` client of the container (07 5.4).

    Every unsafe request carries ``Origin`` and ``X-LSB-Request: 1`` unless
    ``browser=False``; explicit ``headers`` win. Every response is checked for
    ``Access-Control-*`` headers, which P4 asserts never appear.
    """

    def __init__(self, base_url: str = BASE_URL) -> None:
        self.access_control_headers: list[str] = []
        self.responses_seen = 0
        self._client = httpx2.Client(
            base_url=base_url,
            timeout=HTTP_TIMEOUT_S,
            trust_env=False,
            event_hooks={"response": [self._inspect]},
        )

    def _inspect(self, response: httpx2.Response) -> None:
        self.responses_seen += 1
        for name in response.headers:
            if name.lower().startswith("access-control-"):
                request = response.request
                self.access_control_headers.append(
                    f"{request.method} {request.url}: {name}"
                )

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        json_body: object = None,
        headers: Mapping[str, str] | None = None,
        browser: bool = True,
        content: bytes | None = None,
    ) -> httpx2.Response:
        merged: dict[str, str] = {}
        if browser and method.upper() in UNSAFE_METHODS:
            merged.update(BROWSER_HEADERS)
        if headers:
            merged.update(headers)
        kwargs: dict[str, Any] = {"params": params, "headers": merged}
        if content is not None:
            kwargs["content"] = content
        elif json_body is not None:
            kwargs["json"] = json_body
        return self._client.request(method, path, **kwargs)

    def get(
        self,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx2.Response:
        return self.request("GET", path, params=params, headers=headers)

    def post(
        self,
        path: str,
        *,
        json_body: object = None,
        headers: Mapping[str, str] | None = None,
        browser: bool = True,
    ) -> httpx2.Response:
        return self.request(
            "POST", path, json_body=json_body, headers=headers, browser=browser
        )

    def put(
        self,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        json_body: object = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx2.Response:
        return self.request(
            "PUT", path, params=params, json_body=json_body, headers=headers
        )

    def close(self) -> None:
        self._client.close()


def expect(response: httpx2.Response, status: int) -> Json:
    """The JSON body of a response that must have ``status``."""
    assert response.status_code == status, (
        f"{response.request.method} {response.request.url} -> "
        f"{response.status_code}, expected {status}: {response.text[:2000]}"
    )
    body = response.json()
    assert isinstance(body, dict), body
    return body


def error_code(response: httpx2.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    return error.get("code") if isinstance(error, dict) else None


def if_match(sha256: str) -> dict[str, str]:
    return {"If-Match": f'"{sha256}"'}


def wait_until(
    probe: Callable[[], T | None],
    *,
    timeout_s: float,
    interval_s: float,
    what: str,
) -> T:
    """Poll ``probe`` until it returns something other than ``None``."""
    deadline = time.monotonic() + timeout_s
    while True:
        value = probe()
        if value is not None:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"timed out after {timeout_s:.0f} s waiting for {what}"
            )
        time.sleep(interval_s)


# --- shared state between test files --------------------------------------------------


class Memo:
    """Values one scenario records for a later one (the files run in order)."""

    def __init__(self) -> None:
        self._values: dict[str, object] = {}

    def put(self, key: str, value: object) -> None:
        self._values[key] = value

    def get(self, key: str, kind: type[T]) -> T:
        if key not in self._values:
            pytest.fail(f"{key!r} was not recorded: an earlier scenario did not finish")
        value = self._values[key]
        assert isinstance(value, kind), (key, value)
        return value


# --- settle wait (07 5.4) -------------------------------------------------------------


@dataclass
class SettleResult:
    elapsed_s: float
    conditions: dict[str, bool]
    details: dict[str, object] = field(default_factory=dict)


class App:
    """The running container as the tests see it."""

    def __init__(self) -> None:
        self.api = Api()
        self.vault = Vault(VAULT_DIR)
        self.memo = Memo()
        self.logs_to_save: list[tuple[str, str]] = []
        self._folders: dict[str, Json] = {}

    # jobs

    def wait_job(self, job_id: str, *, timeout_s: float = JOB_TIMEOUT_S) -> Json:
        """Poll ``GET /api/jobs/{id}`` every 0.5 s until it ends; fail after 120 s."""

        def probe() -> Json | None:
            job = expect(self.api.get(f"/api/jobs/{job_id}"), 200)["job"]
            return job if job["state"] in TERMINAL_JOB_STATES else None

        return wait_until(
            probe, timeout_s=timeout_s, interval_s=JOB_INTERVAL_S, what=f"job {job_id}"
        )

    # profile folders

    def profile(self, profile_id: str) -> Json:
        if profile_id not in self._folders:
            body = expect(self.api.get(f"/api/profiles/{profile_id}"), 200)
            self._folders[profile_id] = body["profile"]
        return self._folders[profile_id]

    def folder(self, profile_id: str, role: str) -> str:
        return str(self.profile(profile_id)["folders"][role])

    # settle

    def _status(self) -> Json | None:
        try:
            response = self.api.get("/api/status")
        except httpx2.TransportError:
            return None
        return response.json() if response.status_code == 200 else None

    def _runnable_pending(self) -> int | None:
        """Pending measurements the scan would run (``blocked`` is ``null``)."""
        try:
            response = self.api.get("/api/measurements/pending", params={"limit": 500})
        except httpx2.TransportError:
            return None
        if response.status_code != 200:
            return None
        return sum(1 for item in response.json()["items"] if item["blocked"] is None)

    def settle_conditions(
        self, *, full: bool, profile_id: str | None
    ) -> tuple[dict[str, bool], dict[str, object]]:
        status = self._status()
        pending = self._runnable_pending()
        conditions = {
            "vault_initialized_and_index_ready": status is not None
            and status["vault"] == "initialized"
            and status["index"] == "ready",
            "no_runnable_pending_measurement": pending == 0,
        }
        details: dict[str, object] = {"status": status, "runnable_pending": pending}
        if profile_id is not None:
            conditions["active_profile"] = (
                status is not None and status["active_profile"] == profile_id
            )
        if full:
            active = status["active_profile"] if status is not None else None
            dashboards = self.folder(active, "dashboards") if active else None
            audit = f"{dashboards}/Weekly_Audit_{today_in_app()}.md"
            porcelain = self.vault.status_porcelain()
            conditions |= {
                "deck_import_note": bool(
                    self.vault.find(f"{SAMPLE_DECK_NAME}.import.md")
                ),
                "deck_knowledge_note": bool(
                    self.vault.find(f"{SAMPLE_DECK_NAME}.knowledge.md")
                ),
                "weekly_audit_today": dashboards is not None
                and self.vault.exists(audit),
                "vault_worktree_clean": porcelain == "",
            }
            details |= {"weekly_audit": audit, "porcelain": porcelain}
        return conditions, details

    def settle(
        self,
        *,
        full: bool = True,
        profile_id: str | None = None,
        timeout_s: float = SETTLE_TIMEOUT_S,
    ) -> SettleResult:
        """Wait (1 s polls, 180 s) until the first work after a start or switch is done.

        ``full``: after a start (07 5.4): vault initialized and index ready, no
        pending measurement with ``blocked: null``, the sample deck's import and
        knowledge notes, today's weekly audit, and a clean vault worktree.
        ``full=False``: after a profile switch: the first two conditions. With
        ``profile_id`` the active profile must also be that one, so a listing of the
        previous profile cannot end the wait early.
        """
        started = time.monotonic()
        last: tuple[dict[str, bool], dict[str, object]] = ({}, {})

        def probe() -> SettleResult | None:
            nonlocal last
            last = self.settle_conditions(full=full, profile_id=profile_id)
            if all(last[0].values()):
                return SettleResult(time.monotonic() - started, *last)
            return None

        try:
            return wait_until(
                probe,
                timeout_s=timeout_s,
                interval_s=SETTLE_INTERVAL_S,
                what="the settle conditions of 07 5.4",
            )
        except AssertionError as error:
            raise AssertionError(f"{error}; last: {last}") from None

    def close(self) -> None:
        self.api.close()


# --- profile switches (07 6.1 scenario 6) ---------------------------------------------


@dataclass(frozen=True)
class ProfileLists:
    """What changes with the active profile: template entities, the entities Quick
    Capture offers, and preset ids."""

    profile_id: str
    entity_types: frozenset[str]
    quick_capture: frozenset[str]
    preset_ids: frozenset[str]


def profile_lists(app: App) -> ProfileLists:
    templates = expect(app.api.get("/api/templates"), 200)
    presets = expect(app.api.get("/api/tables/presets"), 200)
    assert templates["profile_id"] == presets["profile_id"]
    entities = templates["entities"]
    return ProfileLists(
        profile_id=templates["profile_id"],
        entity_types=frozenset(item["type"] for item in entities),
        quick_capture=frozenset(i["type"] for i in entities if i["quick_capture"]),
        preset_ids=frozenset(item["id"] for item in presets["items"]),
    )


# --- a user clone of the built-in profile (07 6.1 scenario 6) -------------------------

BUILTIN_PROFILE: Final = "computational-sim"
PROFILE_FILE: Final = "profile.yaml"
# The clone is changed in two places so that a switch to it is visible: one entity
# leaves Quick Capture and one preset is added (01 11: a clone is edited, not the
# built-in pack).
CLONE_UNCAPTURED_ENTITY: Final = "codebase"
CLONE_PRESET_ID: Final = "runs_by_kind"
CLONE_CAPTURE_ANCHOR: Final = f"    template: {CLONE_UNCAPTURED_ENTITY}.knap.md\n"
CLONE_CAPTURE_LINE: Final = "    quick_capture: false\n"
CLONE_PRESET_ANCHOR: Final = "\nanalysis:\n"
CLONE_PRESET_BLOCK: Final = (
    f"  - id: {CLONE_PRESET_ID}\n"
    "    title: {ko: 종류별 런 수, en: Runs by kind}\n"
    "    kind: table\n"
    "    spec:\n"
    "      entity: sim_run\n"
    "      group_by: kind\n"
    "      aggregates: [{fn: count, as: runs}]\n"
)


def customized_clone_text(text: str) -> str:
    """The clone's ``profile.yaml`` with the two changes above (each anchor once)."""
    for anchor in (CLONE_CAPTURE_ANCHOR, CLONE_PRESET_ANCHOR):
        assert text.count(anchor) == 1, f"{anchor!r} is not in profile.yaml once"
    text = text.replace(CLONE_CAPTURE_ANCHOR, CLONE_CAPTURE_ANCHOR + CLONE_CAPTURE_LINE)
    return text.replace(CLONE_PRESET_ANCHOR, CLONE_PRESET_BLOCK + CLONE_PRESET_ANCHOR)


def customize_clone(app: App, profile_id: str) -> Json:
    """Save the changed ``profile.yaml`` through ``PUT /api/profiles/{id}/file``."""
    path = f"/api/profiles/{profile_id}/file"
    current = expect(app.api.get(path, params={"path": PROFILE_FILE}), 200)
    assert current["editable"] is True, current
    return expect(
        app.api.put(
            path,
            params={"path": PROFILE_FILE},
            json_body={"text": customized_clone_text(current["text"])},
            headers=if_match(current["sha256"]),
        ),
        200,
    )


def trust_plugins(app: App, profile_id: str) -> Json:
    """``POST /api/profiles/{id}/trust`` with exactly the listed plugin files."""
    listed = expect(app.api.get(f"/api/profiles/{profile_id}/plugins"), 200)
    files = [{"path": f["path"], "sha256": f["sha256"]} for f in listed["files"]]
    return expect(
        app.api.post(f"/api/profiles/{profile_id}/trust", json_body={"files": files}),
        200,
    )


def notes_of_type(vault: Vault, note_type: str) -> dict[str, Json]:
    """Frontmatter of every vault note with ``type: note_type``, by path."""
    found: dict[str, Json] = {}
    for rel in vault.files((".md",)):
        try:
            data = vault.frontmatter(rel)
        except (yaml.YAMLError, UnicodeDecodeError):
            continue
        if data.get("type") == note_type:
            found[rel] = data
    return found


def notes_with(vault: Vault, note_type: str, key: str, value: str) -> list[str]:
    """Vault notes whose frontmatter has ``type: note_type`` and ``key: value``."""
    notes = notes_of_type(vault, note_type)
    return sorted(rel for rel, data in notes.items() if data.get(key) == value)


@dataclass(frozen=True)
class ProfileSwitch:
    """One ``PUT /api/profiles/active`` with the vault hashes around it."""

    profile_id: str
    response: Json
    awaiting_analysis: tuple[str, ...]
    before: Mapping[str, str]
    after: Mapping[str, str]
    settle: SettleResult

    @property
    def removed(self) -> set[str]:
        return set(self.before) - set(self.after)

    @property
    def added(self) -> set[str]:
        return set(self.after) - set(self.before)

    @property
    def changed(self) -> set[str]:
        return {
            rel
            for rel in set(self.before) & set(self.after)
            if self.before[rel] != self.after[rel]
        }


SWITCH_HASHED: Final = (".md", ".canvas")


def switch_profile(app: App, profile_id: str) -> ProfileSwitch:
    """Hash every ``.md``/``.canvas``, switch, wait as 07 5.4 says, hash again.

    ``awaiting_analysis`` are the notes the new profile's analysis block would pick
    up (its entity with ``state_field == pending_value``), read before the switch.
    """
    analysis = app.profile(profile_id).get("analysis")
    awaiting: list[str] = []
    if analysis:
        awaiting = notes_with(
            app.vault,
            analysis["entity"],
            analysis["state_field"],
            analysis["pending_value"],
        )
    before = app.vault.hashes(SWITCH_HASHED)
    response = expect(
        app.api.put("/api/profiles/active", json_body={"profile_id": profile_id}), 200
    )
    settle = app.settle(full=False, profile_id=profile_id)
    return ProfileSwitch(
        profile_id=profile_id,
        response=response,
        awaiting_analysis=tuple(awaiting),
        before=before,
        after=app.vault.hashes(SWITCH_HASHED),
        settle=settle,
    )


# --- fixtures -------------------------------------------------------------------------


def save_logs(name: str, text: str) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    target = LOG_DIR / name
    target.write_text(text, encoding="utf-8")
    return target


@pytest.fixture(scope="session")
def app(request: pytest.FixtureRequest) -> Iterator[App]:
    """The container of the session: wiped data, ``up --build --wait``, ``down -v``."""
    status_at_start = repo_status()
    compose("down", "-v", "--remove-orphans", check=False)
    reset_data_dir()
    try:
        compose_up()
    except AssertionError:
        save_logs("compose-up.log", compose_logs())
        compose("down", "-v", check=False)
        raise
    instance = App()
    instance.memo.put("repo_status_at_start", status_at_start)
    try:
        yield instance
    finally:
        if request.session.testsfailed:
            for name, text in instance.logs_to_save:
                save_logs(name, text)
            save_logs(f"{COMPOSE_PROJECT}.log", compose_logs())
        instance.close()
        if os.environ.get(KEEP_ENV) != "1":
            compose("down", "-v", check=False)


@pytest.fixture(scope="session")
def settled(app: App) -> App:
    """The app after the first settle wait; the result is kept for the settle test."""
    app.memo.put("first_settle", app.settle())
    return app


# --- browser (layer 3, 07 5.4) --------------------------------------------------------

VIEWPORT: Final = {"width": 1600, "height": 900}
DEVICE_SCALE_FACTOR: Final = 2
UI_LOCALE: Final = "ko-KR"
UI_TIMEOUT_MS: Final = 30_000
SCREEN_QUIET_TIMEOUT_MS: Final = 30_000
CSP_BINDING: Final = "__lsbCspViolation"
HTTP_ERROR_STATUS: Final = 400
RESPONSE_EXCERPT_CHARS: Final = 300
NETWORK_QUIET_S: Final = 0.5
NETWORK_POLL_MS: Final = 50

# Reports every Content-Security-Policy violation of the page to the test (07 5.4).
CSP_LISTENER_SCRIPT: Final = f"""
document.addEventListener('securitypolicyviolation', (event) => {{
  window.{CSP_BINDING}([event.violatedDirective, event.blockedURI,
    event.sourceFile, event.lineNumber].join(' '));
}});
"""

# True when the visible screen has finished loading: fonts are ready, every image
# in the viewport has loaded, and no skeleton, busy region or loading text is left.
SCREEN_QUIET_SCRIPT: Final = """
(loadingText) => {
  if (document.fonts.status !== 'loaded') return false;
  const inView = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0 &&
      r.top < window.innerHeight && r.left < window.innerWidth;
  };
  for (const img of document.images) {
    if (inView(img) && (!img.complete || img.naturalWidth === 0)) return false;
  }
  if (document.querySelector('[aria-busy="true"], .animate-pulse')) return false;
  return !document.body.innerText.includes(loadingText);
}
"""
LOADING_TEXT_KO: Final = "불러오는 중"
# The transient notices (bottom right) close themselves after NOTICE_TIMEOUT_MS.
NOTICES_LABEL_KO: Final = "메시지"
NOTICE_GONE_TIMEOUT_MS: Final = 10_000


class BrowserProblemsError(AssertionError):
    """Console errors, page errors or CSP violations seen during a screen test."""


class BrowserWatch:
    """Collects what 07 5.4 asserts is empty at the end of every screen test."""

    def __init__(self, page: Page) -> None:
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.csp_violations: list[str] = []
        self.failed_responses: list[str] = []
        self.in_flight = 0
        self.last_network_activity = time.monotonic()
        page.on("console", self._on_console)
        page.on("request", self._on_request_started)
        page.on("requestfinished", self._on_request_ended)
        page.on("requestfailed", self._on_request_ended)
        page.on("response", self._on_response)
        page.on("pageerror", self._on_page_error)
        page.expose_function(CSP_BINDING, self._on_csp_violation)
        page.add_init_script(CSP_LISTENER_SCRIPT)

    def _on_console(self, message: ConsoleMessage) -> None:
        if message.type == "error":
            self.console_errors.append(f"{message.text} @ {message.location}")

    def _on_page_error(self, error: Error) -> None:
        self.page_errors.append(str(error))

    def _on_request_started(self, _request: Request) -> None:
        self.in_flight += 1
        self.last_network_activity = time.monotonic()

    def _on_request_ended(self, _request: Request) -> None:
        self.in_flight = max(0, self.in_flight - 1)
        self.last_network_activity = time.monotonic()

    def network_quiet(self) -> bool:
        idle_s = time.monotonic() - self.last_network_activity
        return self.in_flight == 0 and idle_s >= NETWORK_QUIET_S

    def _on_response(self, response: Response) -> None:
        """Kept as evidence: the browser logs a failed fetch as a console error."""
        if response.status >= HTTP_ERROR_STATUS:
            request = response.request
            try:
                body = response.text()[:RESPONSE_EXCERPT_CHARS]
            except Error:
                body = "<no body>"
            self.failed_responses.append(
                f"{request.method} {request.url} -> {response.status} {body}"
            )

    def _on_csp_violation(self, report: str) -> None:
        self.csp_violations.append(report)

    def problems(self) -> list[str]:
        return [
            *(f"console error: {text}" for text in self.console_errors),
            *(f"page error: {text}" for text in self.page_errors),
            *(f"CSP violation: {text}" for text in self.csp_violations),
        ]


class Screen:
    """One test's browser page on the session container, with its watch."""

    def __init__(self, app: App, page: Page, watch: BrowserWatch) -> None:
        self.app = app
        self.page = page
        self.watch = watch

    def goto(self, path: str) -> None:
        """Open an app URL (06 2.1) and wait until the shell has drawn the route."""
        self.page.goto(path)
        self.page.get_by_role("navigation").first.wait_for()

    def wait_quiet(self) -> None:
        """Wait (bounded) until the visible screen has finished loading."""
        self.wait_network_quiet()
        self.page.wait_for_function(
            SCREEN_QUIET_SCRIPT, arg=LOADING_TEXT_KO, timeout=SCREEN_QUIET_TIMEOUT_MS
        )

    def shot(self, shot_id: str) -> Path:
        """Capture the viewport as ``data/e2e/shots/<id>.png`` (07 5.4, 10.5).

        Transient notices are let close first so they do not cover the screen.
        """
        notices = self.page.get_by_role("region", name=NOTICES_LABEL_KO)
        notices.get_by_role("listitem").first.wait_for(
            state="detached", timeout=NOTICE_GONE_TIMEOUT_MS
        )
        self.wait_quiet()
        SHOTS_DIR.mkdir(parents=True, exist_ok=True)
        target = SHOTS_DIR / f"{shot_id}.png"
        self.page.screenshot(path=str(target), animations="disabled", caret="hide")
        return target

    def wait_network_quiet(self) -> None:
        """Wait until no request has been open for ``NETWORK_QUIET_S`` (bounded).

        Events are delivered while Playwright waits, so the loop waits in the page.
        """
        deadline = time.monotonic() + SCREEN_QUIET_TIMEOUT_MS / 1000
        while not self.watch.network_quiet():
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"network still busy after {SCREEN_QUIET_TIMEOUT_MS} ms "
                    f"({self.watch.in_flight} requests open)"
                )
            self.page.wait_for_timeout(NETWORK_POLL_MS)

    def assert_clean(self) -> None:
        """07 5.4: no console error and no CSP violation report during the test.

        Requests the last action started are let finish first, so their errors count.
        """
        self.wait_network_quiet()
        problems = self.watch.problems()
        if problems:
            evidence = [f"response: {text}" for text in self.watch.failed_responses]
            raise BrowserProblemsError("\n".join([*problems, *evidence]))


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict[str, Any]) -> dict[str, Any]:
    """07 5.4: 1600x900 at scale 2; Korean, light theme, the container's time zone."""
    return {
        **browser_context_args,
        "base_url": BASE_URL,
        "viewport": VIEWPORT,
        "device_scale_factor": DEVICE_SCALE_FACTOR,
        "locale": UI_LOCALE,
        "timezone_id": str(APP_TIMEZONE),
        "color_scheme": "light",
    }


@pytest.fixture()
def screen(settled: App, page: Page) -> Screen:
    """A fresh browser page on the settled session container."""
    page.set_default_timeout(UI_TIMEOUT_MS)
    return Screen(settled, page, BrowserWatch(page))
