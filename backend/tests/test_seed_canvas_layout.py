"""The seed ``.canvas`` files are stored in the layout the app writes (05 5.3).

Moving one node then changes one line of the file in Git, from the very first save,
instead of rewriting a seed written in another layout.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from backend.core.jsoncanvas import dumps_canvas, loads_canvas
from backend.tests.conftest import ApiTestClient

if TYPE_CHECKING:
    import httpx2 as httpx

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
SAMPLE_VAULT: Final = REPO_ROOT / "sample_vault"
SEED_CANVASES: Final = sorted(SAMPLE_VAULT.rglob("*.canvas"))
SEED_CANVAS: Final = "90_Dashboards/Simulation lineage.canvas"
MOVE_STEP_X: Final = 40
LINE_SEPARATOR: Final = "\n"
FOREIGN_INDENT: Final = "\t"


def _vault_relative(path: Path) -> str:
    return path.relative_to(SAMPLE_VAULT).as_posix()


def _etag(data: bytes) -> str:
    return f'"{hashlib.sha256(data).hexdigest()}"'


def _put_canvas(
    client: ApiTestClient, rel: str, document: object, before: bytes
) -> httpx.Response:
    return client.put(
        "/api/canvas/file",
        params={"path": rel},
        json={"document": document},
        headers={"If-Match": _etag(before)},
    )


def _changed_line_pairs(before: bytes, after: bytes) -> list[tuple[str, str]]:
    old_lines = before.decode("utf-8").split(LINE_SEPARATOR)
    new_lines = after.decode("utf-8").split(LINE_SEPARATOR)
    assert len(old_lines) == len(new_lines)
    return [
        (old, new) for old, new in zip(old_lines, new_lines, strict=True) if old != new
    ]


def _element_of_line(line: str) -> object:
    return json.loads(line.strip().rstrip(","))


def test_sample_vault_has_seed_canvases_to_check() -> None:
    assert SEED_CANVAS in [_vault_relative(path) for path in SEED_CANVASES]


@pytest.mark.parametrize("path", SEED_CANVASES, ids=_vault_relative)
def test_seed_canvas_bytes_are_what_the_serializer_writes(path: Path) -> None:
    data = path.read_bytes()

    assert dumps_canvas(loads_canvas(data)).encode("utf-8") == data


def test_seed_canvas_first_save_after_moving_one_node_changes_one_line(
    api_client: ApiTestClient,
) -> None:
    target = api_client.ctx.settings.vault_path / SEED_CANVAS
    before = target.read_bytes()
    assert before == (SAMPLE_VAULT / SEED_CANVAS).read_bytes()
    document = loads_canvas(before)
    moved = document["nodes"][0]
    moved["x"] += MOVE_STEP_X

    response = _put_canvas(api_client, SEED_CANVAS, document, before)

    assert response.status_code == 200
    assert response.json()["changed"] is True
    changed = _changed_line_pairs(before, target.read_bytes())
    assert len(changed) == 1, changed
    assert _element_of_line(changed[0][1]) == moved


def test_unchanged_save_of_canvas_in_foreign_layout_keeps_its_bytes(
    api_client: ApiTestClient,
) -> None:
    target = api_client.ctx.settings.vault_path / SEED_CANVAS
    document = loads_canvas(target.read_bytes())
    foreign = json.dumps(document, ensure_ascii=False, indent=FOREIGN_INDENT).encode()
    target.write_bytes(foreign)

    response = _put_canvas(api_client, SEED_CANVAS, document, foreign)

    assert response.status_code == 200
    assert response.json()["changed"] is False
    assert target.read_bytes() == foreign
