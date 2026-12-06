"""Templates and batch import (docs 05 3.4).

Routes are added by the later card that owns this module; ``main.py`` already
registers ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/templates", tags=["templates"])
