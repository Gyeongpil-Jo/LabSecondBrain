"""Measurement analysis (docs 05 3.7).

Routes are added by the later card that owns this module; ``main.py`` already
registers ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/measurements", tags=["measurements"])
