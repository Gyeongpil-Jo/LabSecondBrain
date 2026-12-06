"""Profiles (docs 05 3.12).

``main.py`` applies the vault precondition to non-GET methods only: the GETs
answer in every vault state (05 1.7). ``backend.api.system.profile_infos``
builds ``ProfileInfo``.

Routes are added by the later card that owns this module; ``main.py`` already
registers ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/profiles", tags=["profiles"])
