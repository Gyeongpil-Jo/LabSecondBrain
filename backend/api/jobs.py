"""Background jobs (docs 05 3.1, 1.6).

These routes answer in every vault state (05 1.7).

Routes are added by the later card that owns this module; ``main.py`` already
registers ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/jobs", tags=["jobs"])
