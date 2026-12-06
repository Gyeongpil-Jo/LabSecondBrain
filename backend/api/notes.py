"""Notes, search and pending files (docs 05 3.2).

The prefix is ``/api`` because the section owns ``/api/notes/*``,
``/api/search`` and ``/api/pending/*``.

Routes are added by the later card that owns this module; ``main.py`` already
registers ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["notes"])
