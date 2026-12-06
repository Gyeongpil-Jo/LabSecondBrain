"""Git snapshots and rollback (docs 05 3.13).

Routes are added by the later card that owns this module; ``main.py`` already
registers ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/git", tags=["git"])
