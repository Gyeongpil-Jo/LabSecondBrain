"""Tests for the single time source (docs 02 section 10.1, D-29)."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from backend.core import clock
from backend.tests.conftest import FrozenClock

SEOUL = ZoneInfo("Asia/Seoul")


def test_now_local_without_override_is_timezone_aware_in_seoul() -> None:
    clock.set_clock(None)

    now = clock.now_local()

    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(hours=9)


def test_set_clock_fixes_now_and_today() -> None:
    fixed = datetime(2026, 10, 6, 9, 30, tzinfo=SEOUL)

    clock.set_clock(lambda: fixed)

    assert clock.now_local() == fixed
    assert clock.today_local() == date(2026, 10, 6)


def test_set_clock_none_restores_real_clock() -> None:
    clock.set_clock(lambda: datetime(2000, 1, 1, tzinfo=SEOUL))

    clock.set_clock(None)

    assert clock.now_local().year > 2000


def test_today_local_after_utc_evening_is_next_local_date() -> None:
    utc_evening = datetime(2026, 10, 5, 20, 0, tzinfo=UTC)

    clock.set_clock(lambda: utc_evening)

    assert clock.today_local() == date(2026, 10, 6)
    assert clock.now_local().tzinfo is not None
    assert clock.now_local().utcoffset() == timedelta(hours=9)


def test_naive_source_value_is_interpreted_as_local_time() -> None:
    clock.set_clock(lambda: datetime(2026, 10, 6, 23, 59))

    now = clock.now_local()

    assert now.utcoffset() == timedelta(hours=9)
    assert (now.hour, now.minute) == (23, 59)


def test_now_local_follows_tz_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", "UTC")
    clock.set_clock(lambda: datetime(2026, 10, 6, 1, 0, tzinfo=SEOUL))

    assert clock.now_local().utcoffset() == timedelta(0)
    assert clock.today_local() == date(2026, 10, 5)


@pytest.mark.parametrize("bad_tz", ["Not/AZone", ":/etc/localtime", ""])
def test_invalid_tz_environment_falls_back_to_seoul(
    monkeypatch: pytest.MonkeyPatch, bad_tz: str
) -> None:
    monkeypatch.setenv("TZ", bad_tz)
    clock.set_clock(None)

    assert clock.now_local().utcoffset() == timedelta(hours=9)


def test_frozen_clock_fixture_fixes_time_and_can_advance(
    frozen_clock: FrozenClock,
) -> None:
    first = clock.now_local()

    frozen_clock.advance(timedelta(days=1))

    assert clock.now_local() - first == timedelta(days=1)
