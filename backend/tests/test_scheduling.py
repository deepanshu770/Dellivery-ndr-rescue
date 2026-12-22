"""Unit tests for IST re-attempt date window and Sunday exclusion rules."""

from datetime import UTC, date, datetime

import pytest

from app.domain.enums import DeliverySlot
from app.domain.scheduling import (
    IST,
    ScheduleValidationError,
    assert_valid_reattempt_schedule,
    next_valid_dates,
    validate_reattempt_schedule,
)


def test_window_accepts_today_and_plus_three_days_non_sunday() -> None:
    # Tuesday 2026-12-22 15:30 IST -> window is Dec 22..25 (Tue, Wed, Thu, Fri - no Sunday)
    now_ist = datetime(2026, 12, 22, 15, 30, tzinfo=IST)

    res_today = validate_reattempt_schedule("2026-12-22", "morning", now_ist=now_ist)
    assert res_today.valid is True
    assert res_today.scheduled_date == date(2026, 12, 22)
    assert res_today.slot == DeliverySlot.MORNING

    res_plus3 = validate_reattempt_schedule(date(2026, 12, 25), "Evening", now_ist=now_ist)
    assert res_plus3.valid is True
    assert res_plus3.scheduled_date == date(2026, 12, 25)
    assert res_plus3.slot == DeliverySlot.EVENING


def test_window_rejects_past_and_beyond_three_days() -> None:
    now_ist = datetime(2026, 12, 22, 15, 30, tzinfo=IST)

    past = validate_reattempt_schedule("2026-12-21", "afternoon", now_ist=now_ist)
    assert past.valid is False
    assert past.error_code == "DATE_OUT_OF_WINDOW"

    too_far = validate_reattempt_schedule("2026-12-26", "afternoon", now_ist=now_ist)
    assert too_far.valid is False
    assert too_far.error_code == "DATE_OUT_OF_WINDOW"


def test_sunday_rejected_with_next_valid_dates() -> None:
    # Thursday 2026-12-24 IST -> window Dec 24 (Thu), Dec 25 (Fri), Dec 26 (Sat), Dec 27 (Sun)
    now_ist = datetime(2026, 12, 24, 10, 0, tzinfo=IST)
    sunday = date(2026, 12, 27)
    assert sunday.weekday() == 6

    res = validate_reattempt_schedule(sunday, "afternoon", now_ist=now_ist)
    assert res.valid is False
    assert res.error_code == "SUNDAY_NOT_ALLOWED"
    assert res.next_valid_dates == (
        date(2026, 12, 24),
        date(2026, 12, 25),
        date(2026, 12, 26),
    )
    assert sunday not in next_valid_dates(now_ist)


def test_utc_to_ist_midnight_boundary() -> None:
    # 2026-12-23 20:00 UTC == 2026-12-24 01:30 IST
    now_utc = datetime(2026, 12, 23, 20, 0, tzinfo=UTC)
    assert next_valid_dates(now_utc)[0] == date(2026, 12, 24)

    stale_utc_date = validate_reattempt_schedule("2026-12-23", "morning", now_ist=now_utc)
    assert stale_utc_date.valid is False
    assert stale_utc_date.error_code == "DATE_OUT_OF_WINDOW"


def test_invalid_slot_and_bad_date_and_exception_helper() -> None:
    now_ist = datetime(2026, 12, 22, 12, 0, tzinfo=IST)

    bad_slot = validate_reattempt_schedule("2026-12-23", "midnight", now_ist=now_ist)
    assert bad_slot.valid is False
    assert bad_slot.error_code == "BAD_SLOT"

    bad_date = validate_reattempt_schedule("2026-02-30", "morning", now_ist=now_ist)
    assert bad_date.valid is False
    assert bad_date.error_code == "BAD_DATE"

    with pytest.raises(ScheduleValidationError) as exc_info:
        assert_valid_reattempt_schedule("2026-12-27", "morning", now_ist=datetime(2026, 12, 25, tzinfo=IST))
    assert exc_info.value.code == "SUNDAY_NOT_ALLOWED"
    assert date(2026, 12, 27) not in exc_info.value.next_valid_dates
