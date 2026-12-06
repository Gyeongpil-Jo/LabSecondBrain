"""The only source of "now" and "today" in the application (docs 02 10.1, D-29).

Every other module asks this one for the current time; ruff's banned-api rule
rejects ``datetime.now``, ``datetime.today`` and ``date.today`` elsewhere.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Seoul"
TIMEZONE_ENV = "TZ"

_source: Callable[[], datetime] | None = None


def local_zone() -> ZoneInfo:
    """Return the zone named by ``TZ``, or Asia/Seoul when it is unset or unknown."""
    name = os.environ.get(TIMEZONE_ENV, "").strip()
    if not name:
        return ZoneInfo(DEFAULT_TIMEZONE)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def now_local() -> datetime:
    """Return the current time as a tz-aware datetime in the local zone."""
    zone = local_zone()
    if _source is None:
        return datetime.now(zone)
    value = _source()
    if value.tzinfo is None:
        return value.replace(tzinfo=zone)
    return value.astimezone(zone)


def today_local() -> date:
    """Return today's date in the local zone."""
    return now_local().date()


def set_clock(source: Callable[[], datetime] | None) -> None:
    """Replace the time source (tests only). ``None`` restores the real clock.

    A naive datetime from ``source`` is read as local time; an aware one is
    converted to the local zone.
    """
    global _source
    _source = source
