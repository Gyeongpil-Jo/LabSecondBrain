"""No request body lets a client choose who writes (docs 05 1.1 and 1.5, D-04).

Every JSON body model of the app, the models nested in it and the models reached
through unions, refuses the keys ``actor``, ``origin`` and ``origin_detail`` as
unknown keys (``extra="forbid"``). The models are collected from the app's own
``/api`` routes, so a new route is checked without touching this file.
"""

from __future__ import annotations

import hashlib
import types
import typing
from collections.abc import Iterator
from typing import Final

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.params import Form
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import BaseModel, ValidationError

from backend.settings import Settings
from backend.tests.conftest import ApiTestClient

API_PREFIX: Final = "/api/"
ORIGIN_KEYS: Final = ("actor", "origin", "origin_detail")
FORBIDDEN_EXTRA: Final = "extra_forbidden"
ORIGIN_VALUE: Final = "agent"
SAMPLE_NOTE: Final = "10_Samples/S-261006-01.md"
NEW_NOTE: Final = "10_Samples/S-261006-90.md"


def _build_app(settings: Settings) -> FastAPI:
    """The app as ``backend.main`` assembles it (its route installers included)."""
    from backend.main import DEFAULT_ROUTE_INSTALLERS, create_app

    return create_app(settings, route_installers=DEFAULT_ROUTE_INSTALLERS)


def _body_annotations(dependant: Dependant) -> Iterator[object]:
    """The annotation of every JSON body parameter, sub-dependencies included."""
    for param in dependant.body_params:
        if not isinstance(param.field_info, Form):
            yield param.field_info.annotation
    for sub in dependant.dependencies:
        yield from _body_annotations(sub)


def _models_in(annotation: object) -> Iterator[type[BaseModel]]:
    """Models named by ``annotation``: through unions, containers, ``Annotated``."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield annotation
        return
    if typing.get_origin(annotation) is typing.Literal:
        return
    for argument in typing.get_args(annotation):
        yield from _models_in(argument)


def _with_nested(roots: list[type[BaseModel]]) -> set[type[BaseModel]]:
    """``roots`` and every model their fields reach, followed to the end."""
    found: set[type[BaseModel]] = set()
    pending = list(roots)
    while pending:
        model = pending.pop()
        if model in found:
            continue
        found.add(model)
        for field in model.model_fields.values():
            pending.extend(_models_in(field.annotation))
    return found


def request_body_models(app: FastAPI) -> dict[str, set[type[BaseModel]]]:
    """``"METHOD path"`` of each ``/api`` route that reads JSON, to its models."""
    found: dict[str, set[type[BaseModel]]] = {}
    for context in iter_route_contexts(app.routes):
        route = context.original_route
        path = context.path or ""
        if not isinstance(route, APIRoute) or not path.startswith(API_PREFIX):
            continue
        roots = [
            model
            for annotation in _body_annotations(route.dependant)
            for model in _models_in(annotation)
        ]
        if roots:
            label = f"{'/'.join(sorted(context.methods or ()))} {path}"
            found[label] = _with_nested(roots)
    return found


def _extra_key_refused(model: type[BaseModel], key: str) -> bool:
    """Whether validating ``{key: ...}`` reports ``key`` as a forbidden extra key."""
    try:
        model.model_validate({key: ORIGIN_VALUE})
    except ValidationError as error:
        return any(
            item["type"] == FORBIDDEN_EXTRA and tuple(item["loc"]) == (key,)
            for item in error.errors()
        )
    return False


def _model_name(model: type[BaseModel]) -> str:
    return f"{model.__module__}.{model.__qualname__}"


def test_request_models_forbid_origin_fields(app_settings: Settings) -> None:
    by_route = request_body_models(_build_app(app_settings))
    models = set().union(*by_route.values())

    accepting = sorted(
        f"{_model_name(model)} accepts {key!r}"
        for model in models
        for key in ORIGIN_KEYS
        if not _extra_key_refused(model, key)
    )

    assert by_route, "no JSON body route was found"
    assert accepting == []


def test_request_models_collection_reaches_nested_and_union_models(
    app_settings: Settings,
) -> None:
    """The walk is not shallow: nested models and union members are collected."""
    from backend.api.canvas import BoxBody, LineageFilterBody
    from backend.api.templates import FormRefBody
    from backend.core.profile_model import LocalizedPair

    by_route = request_body_models(_build_app(app_settings))

    assert {LineageFilterBody, BoxBody} <= by_route["POST /api/canvas/export-lineage"]
    assert FormRefBody in by_route["POST /api/templates/render"]
    assert LocalizedPair in by_route["POST /api/profiles/{profile_id}/clone"]


def test_models_in_follows_unions_and_containers() -> None:
    class Inner(BaseModel):
        value: int

    class Other(BaseModel):
        text: str

    annotation = typing.Annotated[
        list[Inner | None] | dict[str, Other] | typing.Literal["x"], "meta"
    ]

    assert set(_models_in(annotation)) == {Inner, Other}
    assert set(_models_in(types.NoneType)) == set()


def test_extra_key_refused_tells_forbidding_from_accepting_models() -> None:
    class Open(BaseModel):
        path: str

    class Closed(BaseModel):
        model_config = {"extra": "forbid"}
        path: str

    assert _extra_key_refused(Closed, "origin") is True
    assert _extra_key_refused(Open, "origin") is False


@pytest.mark.parametrize("key", ORIGIN_KEYS)
def test_create_note_body_with_origin_key_returns_422_and_writes_nothing(
    api_client: ApiTestClient, key: str
) -> None:
    vault = api_client.ctx.settings.vault_path

    response = api_client.post(
        "/api/notes", json={"path": NEW_NOTE, "text": "# x\n", key: ORIGIN_VALUE}
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert {"loc": ["body", key], "type": FORBIDDEN_EXTRA} in [
        {"loc": item["loc"], "type": item["type"]}
        for item in error["details"]["errors"]
    ]
    assert not (vault / NEW_NOTE).exists()


@pytest.mark.parametrize("key", ORIGIN_KEYS)
def test_save_note_body_with_origin_key_returns_422_and_keeps_file(
    api_client: ApiTestClient, key: str
) -> None:
    target = api_client.ctx.settings.vault_path / SAMPLE_NOTE
    before = target.read_bytes()
    sha = hashlib.sha256(before).hexdigest()

    response = api_client.put(
        "/api/notes/file",
        params={"path": SAMPLE_NOTE},
        headers={"If-Match": f'"{sha}"'},
        json={"text": "# changed\n", key: ORIGIN_VALUE},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert target.read_bytes() == before
