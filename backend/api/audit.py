"""Vault audit summary, run and reports (docs 05 3.14).

Routes are added by the later card that owns this module; ``main.py`` already
registers ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/audit", tags=["audit"])
