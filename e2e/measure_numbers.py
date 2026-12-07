"""Measure the numbers of ``docs/presentation/numbers.md`` (docs 07 10.6).

Run from the repository root with the key emptied, the same way as the end-to-end
tests (it uses their compose project ``lsb-e2e`` and their ``data/e2e/`` folder, so
never run it while ``pytest e2e`` runs)::

    ANTHROPIC_API_KEY= .venv/bin/python -m e2e.measure_numbers --runs 3 \
        --out <file.json>

Each run starts the container from an empty vault (seeding), waits for the settle
conditions of 07 5.4, reads the sample counts, analyses a new Raman note, rolls that
batch back, then removes the state volume and starts again to time the index
rebuild (P9). ``--first-screen <empty folder>`` also clones the repository's
committed ``HEAD`` into that folder and times ``docker compose up -d --build --wait``
plus the first Overview screen in headless Chromium (project ``lsb-smoke``, port
18081; the clone's env file is ``data/compose.env``, never ``.env``).

Everything talks to 127.0.0.1 or runs ``docker``/``git`` locally.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

import httpx2
from playwright.sync_api import sync_playwright

from e2e.conftest import (
    APP_TIMEZONE,
    COMMAND_TIMEOUT_S,
    COMPOSE_UP_TIMEOUT_S,
    COMPOSE_VALUES,
    REPO_ROOT,
    SAMPLE_DECK_NAME,
    UI_LOCALE,
    VIEWPORT,
    App,
    Json,
    compose,
    docker,
    docker_env,
    expect,
    reset_data_dir,
    run_command,
)
from e2e.test_api_03_ppt_candidate_approval import knowledge_links

IMAGE: Final = "lab-second-brain-web:local"
PROFILE: Final = "evidence-lab"
FAST_POLL_S: Final = 0.1
STATUS_TIMEOUT_S: Final = 5.0
SEED_RAW_NOTES: Final = (
    "20_Measurements/Raman/Raman-261007-01.md",
    "20_Measurements/Raman/Raman-261007-02.md",
)
NEW_MEASUREMENT: Final = {
    "form": {"kind": "entity", "id": "measurement"},
    "values": {
        "technique": "Raman",
        "sample": "S-261006-01",
        "raw_path": "raman/practice.csv",
    },
}
SMOKE_PROJECT: Final = "lsb-smoke"
SMOKE_PORT: Final = 18081
SMOKE_ENV_NAME: Final = "compose.env"
FIRST_SCREEN_HEADING: Final = "개요"
FIRST_SCREEN_TIMEOUT_MS: Final = 120_000


# --- pure helpers ---


def summarize(values: Sequence[float]) -> Json:
    """Median, min and max of a series of measurements, rounded to 0.1."""
    if not values:
        return {"median": None, "min": None, "max": None, "values": []}
    return {
        "median": round(statistics.median(values), 1),
        "min": round(min(values), 1),
        "max": round(max(values), 1),
        "values": [round(value, 1) for value in values],
    }


def filled_fields(fields: Sequence[Mapping[str, object]]) -> list[str]:
    """Keys of ``GET /api/measurements/result``'s ``fields`` that have a value."""
    return [str(item["key"]) for item in fields if item.get("value") is not None]


def smoke_env_text(template: str, overrides: Mapping[str, str]) -> str:
    """``env.example`` with some values replaced and the missing keys appended."""
    lines: list[str] = []
    seen: set[str] = set()
    for line in template.splitlines():
        key, sep, _ = line.partition("=")
        name = key.strip()
        if sep and not name.startswith("#") and name in overrides:
            lines.append(f"{name}={overrides[name]}")
            seen.add(name)
        else:
            lines.append(line)
    lines.extend(f"{k}={v}" for k, v in overrides.items() if k not in seen)
    return "\n".join(lines) + "\n"


def now_text() -> str:
    return datetime.fromtimestamp(time.time(), APP_TIMEZONE).isoformat(
        timespec="seconds"
    )


# --- container helpers ---


def status_of(client: httpx2.Client) -> Json | None:
    try:
        response = client.get("/api/status", timeout=STATUS_TIMEOUT_S)
    except httpx2.TransportError:
        return None
    return response.json() if response.status_code == 200 else None


def timed_start(
    args: Sequence[str], base_url: str, cwd: Path = REPO_ROOT
) -> tuple[dict[str, float], float]:
    """Run ``docker compose ... up`` and poll the app while it runs.

    Returns seconds from the command's start, ``up`` (the command returned) and
    ``index_ready`` (``GET /api/status`` first answered ``index: ready``), and the
    ``time.monotonic()`` value of that start.
    """
    started = time.monotonic()
    process = subprocess.Popen(
        ["docker", *args],
        cwd=cwd,
        env=docker_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    marks: dict[str, float] = {}
    deadline = started + COMPOSE_UP_TIMEOUT_S
    with httpx2.Client(base_url=base_url, trust_env=False) as client:
        while "index_ready" not in marks or "up" not in marks:
            if "up" not in marks and process.poll() is not None:
                marks["up"] = time.monotonic() - started
                if process.returncode != 0:
                    output = process.stdout.read() if process.stdout else ""
                    raise AssertionError(f"docker {' '.join(args)}: {output[-4000:]}")
            if "index_ready" not in marks:
                status = status_of(client)
                if status is not None and status["index"] == "ready":
                    marks["index_ready"] = time.monotonic() - started
            if time.monotonic() >= deadline:
                process.kill()
                raise AssertionError(f"start not finished after {COMPOSE_UP_TIMEOUT_S}")
            time.sleep(FAST_POLL_S)
    return marks, started


def e2e_up_args() -> list[str]:
    return [
        "compose",
        "--env-file",
        str(REPO_ROOT / "e2e" / "compose.env"),
        "-p",
        "lsb-e2e",
        "up",
        "-d",
        "--wait",
    ]


def timed_call(action: Callable[[], Json]) -> tuple[Json, float]:
    started = time.monotonic()
    result = action()
    return result, time.monotonic() - started


# --- one measurement run ---


def measure_analysis(app: App) -> Json:
    """N-09: the seed's automatic analyses and one run on a new note."""
    seeds = {}
    for path in SEED_RAW_NOTES:
        result = expect(
            app.api.get("/api/measurements/result", params={"path": path}), 200
        )
        seeds[path] = {
            "duration_ms": result["last_run"]["duration_ms"],
            "origin": result["last_run"]["origin"],
            "filled_fields": filled_fields(result["fields"]),
        }
    created = expect(
        app.api.post("/api/templates/render", json_body=NEW_MEASUREMENT), 201
    )
    path = created["path"]
    started = time.monotonic()
    run = expect(
        app.api.post("/api/measurements/run", json_body={"paths": [path]}), 202
    )
    job = app.wait_job(run["jobs"][0]["id"])
    wall_s = time.monotonic() - started
    if job["state"] != "succeeded":
        raise AssertionError(f"analysis job did not succeed: {job}")
    result = expect(app.api.get("/api/measurements/result", params={"path": path}), 200)
    return {
        "seed": seeds,
        "new_note": path,
        "new_duration_ms": result["last_run"]["duration_ms"],
        "new_job_wall_s": round(wall_s, 2),
        "new_filled_fields": filled_fields(result["fields"]),
        "new_outcome": result["last_run"]["outcome"],
        "batch_id": job["batch_ids"][0],
    }


def measure_rollback(app: App, batch_id: str) -> Json:
    """N-10: preview, then time ``POST /api/git/rollback`` of the analysis batch."""
    preview = expect(
        app.api.get("/api/git/rollback/preview", params={"batch_id": batch_id}), 200
    )
    result, elapsed = timed_call(
        lambda: expect(
            app.api.post("/api/git/rollback", json_body={"batch_id": batch_id}), 200
        )
    )
    return {
        "preview_reverted": len(preview["reverted"]),
        "reverted": len(result["reverted"]),
        "request_s": round(elapsed, 3),
        "commit": result["commit"],
    }


def measure_sample(app: App) -> Json:
    """N-07 and N-08 counts after the settle wait."""
    vault = app.vault
    deck = vault.find(f"{SAMPLE_DECK_NAME}.import.md")
    knowledge = vault.find(f"{SAMPLE_DECK_NAME}.knowledge.md")
    if len(deck) != 1 or len(knowledge) != 1:
        raise AssertionError(f"deck notes not found: {deck} {knowledge}")
    knowledge_data = vault.frontmatter(knowledge[0])
    pending = expect(app.api.get("/api/approvals", params={"decision": "pending"}), 200)
    return {
        "md_files": len(vault.files((".md",))),
        "canvas_files": len(vault.files((".canvas",))),
        "deck_slide_count": vault.frontmatter(deck[0])["slide_count"],
        "track_a_link_count": knowledge_data.get("link_count"),
        "track_a_links": [
            list(link) for link in knowledge_links(vault.read_text(knowledge[0]))
        ],
        "pending_candidates": len(pending["items"]),
        "pending_count_field": pending["counts"]["pending"],
    }


def measure_run(index: int) -> Json:
    """One run: seeded start, settle, sample counts, analysis, rollback, restart."""
    compose("down", "-v", "--remove-orphans", check=False)
    reset_data_dir()
    base_url = f"http://127.0.0.1:{COMPOSE_VALUES['APP_PORT']}"
    record: Json = {"run": index, "started_at": now_text()}
    first, started = timed_start(e2e_up_args(), base_url)
    app = App()
    try:
        settle = app.settle()
        record["first_start"] = {
            "up_wait_s": round(first["up"], 2),
            "index_ready_s": round(first["index_ready"], 2),
            "settle_after_up_s": round(settle.elapsed_s, 1),
            "settle_from_up_start_s": round(time.monotonic() - started, 1),
        }
        record["sample"] = measure_sample(app)
        record["analysis"] = measure_analysis(app)
        record["rollback"] = measure_rollback(app, record["analysis"]["batch_id"])
    finally:
        app.close()
    compose("down", "-v", timeout=COMMAND_TIMEOUT_S)
    restart, _ = timed_start(e2e_up_args(), base_url)
    record["restart_without_state"] = {
        "up_wait_s": round(restart["up"], 2),
        "index_ready_s": round(restart["index_ready"], 2),
    }
    compose("down", "-v", timeout=COMMAND_TIMEOUT_S)
    return record


def image_info() -> Json:
    """N-05: ``docker image inspect -f '{{.Size}}'`` and the architecture."""
    out = docker(
        "image", "inspect", "-f", "{{.Size}} {{.Architecture}} {{.Id}}", IMAGE
    ).stdout.split()
    size = int(out[0])
    return {
        "image": IMAGE,
        "size_bytes": size,
        "size_gb": round(size / 1e9, 2),
        "architecture": out[1],
        "id": out[2],
    }


# --- first screen from a fresh clone (N-11) ---


def smoke_compose(clone: Path, *args: str, check: bool = True) -> None:
    run_command(
        [
            "docker",
            "compose",
            "--env-file",
            str(clone / "data" / SMOKE_ENV_NAME),
            "-p",
            SMOKE_PROJECT,
            *args,
        ],
        cwd=clone,
        env=docker_env(),
        timeout=COMPOSE_UP_TIMEOUT_S,
        check=check,
    )


def measure_first_screen(clone: Path) -> Json:
    """Clone ``HEAD``, start it with a build, and time the first Overview screen."""
    if clone.exists() and any(clone.iterdir()):
        raise SystemExit(f"{clone} must be empty or absent")
    started = time.monotonic()
    run_command(
        ["git", "clone", "--quiet", "--no-hardlinks", str(REPO_ROOT), str(clone)]
    )
    for folder in ("data/vault", "data/user_profiles"):
        (clone / folder).mkdir(parents=True, exist_ok=True)
    template = (clone / "env.example").read_text(encoding="utf-8")
    overrides = {"APP_PORT": str(SMOKE_PORT), "LSB_CONTAINER_NAME": SMOKE_PROJECT}
    (clone / "data" / SMOKE_ENV_NAME).write_text(
        smoke_env_text(template, overrides), encoding="utf-8"
    )
    prepared_s = time.monotonic() - started
    base_url = f"http://127.0.0.1:{SMOKE_PORT}"
    up_args = [
        "compose",
        "--env-file",
        str(clone / "data" / SMOKE_ENV_NAME),
        "-p",
        SMOKE_PROJECT,
        "up",
        "-d",
        "--build",
        "--wait",
    ]
    try:
        marks, up_started = timed_start(up_args, base_url, cwd=clone)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            # Korean like the screen tests: the heading below is the Korean one.
            page = browser.new_page(locale=UI_LOCALE, viewport=VIEWPORT)
            page.goto(base_url + "/")
            page.get_by_role("heading", name=FIRST_SCREEN_HEADING, level=1).wait_for(
                timeout=FIRST_SCREEN_TIMEOUT_MS
            )
            screen_s = time.monotonic() - started
            screen_from_up_s = time.monotonic() - up_started
            browser.close()
    finally:
        smoke_compose(clone, "down", "-v", check=False)
    return {
        "clone_and_env_s": round(prepared_s, 2),
        "up_build_wait_s": round(marks["up"], 2),
        "first_screen_s": round(screen_s, 1),
        "first_screen_from_up_s": round(screen_from_up_s, 1),
        "commit": run_command(
            ["git", "-C", str(clone), "rev-parse", "--short", "HEAD"]
        ).stdout.strip(),
    }


# --- entry point ---


def summary(runs: Sequence[Json]) -> Json:
    """Median, min and max of every timed value over the runs."""

    def series(group: str, key: str) -> Json:
        return summarize([float(run[group][key]) for run in runs])

    return {
        "startup_seed_up_wait_s": series("first_start", "up_wait_s"),
        "startup_restart_up_wait_s": series("restart_without_state", "up_wait_s"),
        "first_index_ready_s": series("first_start", "index_ready_s"),
        "reindex_index_ready_s": series("restart_without_state", "index_ready_s"),
        "settle_after_up_s": series("first_start", "settle_after_up_s"),
        "settle_from_up_start_s": series("first_start", "settle_from_up_start_s"),
        "analysis_new_duration_ms": series("analysis", "new_duration_ms"),
        "analysis_new_job_wall_s": series("analysis", "new_job_wall_s"),
        "rollback_request_s": series("rollback", "request_s"),
    }


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--first-screen", type=Path, default=None)
    args = parser.parse_args(argv)
    if os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("run with ANTHROPIC_API_KEY empty (07 5.4)")
    head = run_command(["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"])
    report: Json = {
        "measured_at": now_text(),
        "repo_head": head.stdout.strip(),
        "image": image_info(),
        "runs": [],
    }
    for index in range(1, args.runs + 1):
        report["runs"].append(measure_run(index))
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    report["summary"] = summary(report["runs"])
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    if args.first_screen is not None:
        report["first_screen"] = measure_first_screen(args.first_screen.resolve())
    report["finished_at"] = now_text()
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
