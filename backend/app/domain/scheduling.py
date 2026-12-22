"""IST (Asia/Kolkata) re-attempt date and delivery slot validation."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.domain.enums import DeliverySlot

IST = ZoneInfo("Asia/Kolkata")
MAX_REATTEMPT_HORIZON_DAYS = 3
SUNDAY_WEEKDAY = 6
VALID_SLOTS: frozenset[str] = frozenset(slot.value for slot in DeliverySlot)


class ScheduleValidationError(ValueError):
    """Raised when a re-attempt date or slot violates TMS scheduling rules."""

    def __init__(self, code: str, message: str, valid_dates: tuple[date, ...]) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_valid_dates = valid_dates


@dataclass(frozen=True)
class ScheduleValidationResult:
    """Outcome of validating a re-attempt date and slot in Asia/Kolkata."""

    valid: bool
    scheduled_date: date | None
    slot: DeliverySlot | None
    error_code: str | None
    message: str | None
    next_valid_dates: tuple[date, ...]


def to_ist_date(now_ist: datetime | date | None = None) -> date:
    """Convert a datetime/date (or current clock) into an IST calendar date."""
    if now_ist is None:
        return datetime.now(IST).date()
    if isinstance(now_ist, datetime):
        dt = now_ist.replace(tzinfo=IST) if now_ist.tzinfo is None else now_ist.astimezone(IST)
        return dt.date()
    return now_ist


def next_valid_dates(
    now_ist: datetime | date | None = None,
    horizon_days: int = MAX_REATTEMPT_HORIZON_DAYS,
) -> list[date]:
    """Return valid non-Sunday re-attempt dates in [today_ist .. today_ist + 3 days]."""
    today = to_ist_date(now_ist)
    return [
        candidate
        for offset in range(horizon_days + 1)
        if (candidate := today + timedelta(days=offset)).weekday() != SUNDAY_WEEKDAY
    ]


def validate_reattempt_schedule(
    target_date: date | str,
    slot: DeliverySlot | str,
    now_ist: datetime | date | None = None,
) -> ScheduleValidationResult:
    """Validate re-attempt date (IST today..+3 days, no Sundays) and delivery slot."""
    valid_dates = tuple(next_valid_dates(now_ist))
    today = to_ist_date(now_ist)
    max_date = today + timedelta(days=MAX_REATTEMPT_HORIZON_DAYS)

    try:
        parsed_slot = (
            slot
            if isinstance(slot, DeliverySlot)
            else DeliverySlot(slot.strip().lower())
        )
    except ValueError:
        return ScheduleValidationResult(
            valid=False,
            scheduled_date=None,
            slot=None,
            error_code="BAD_SLOT",
            message="Delivery slot must be one of: morning, afternoon, evening.",
            next_valid_dates=valid_dates,
        )

    if isinstance(target_date, datetime):
        parsed_date = to_ist_date(target_date)
    elif isinstance(target_date, date):
        parsed_date = target_date
    else:
        try:
            parsed_date = date.fromisoformat(target_date.strip())
        except ValueError:
            return ScheduleValidationResult(
                valid=False,
                scheduled_date=None,
                slot=parsed_slot,
                error_code="BAD_DATE",
                message="Date must be a valid YYYY-MM-DD calendar date.",
                next_valid_dates=valid_dates,
            )

    if parsed_date < today or parsed_date > max_date:
        return ScheduleValidationResult(
            valid=False,
            scheduled_date=None,
            slot=parsed_slot,
            error_code="DATE_OUT_OF_WINDOW",
            message=f"Re-attempt date must be between {today.isoformat()} and {max_date.isoformat()} IST.",
            next_valid_dates=valid_dates,
        )

    if parsed_date.weekday() == SUNDAY_WEEKDAY:
        return ScheduleValidationResult(
            valid=False,
            scheduled_date=None,
            slot=parsed_slot,
            error_code="SUNDAY_NOT_ALLOWED",
            message="Deliveries cannot be rescheduled on Sundays.",
            next_valid_dates=valid_dates,
        )

    return ScheduleValidationResult(
        valid=True,
        scheduled_date=parsed_date,
        slot=parsed_slot,
        error_code=None,
        message=None,
        next_valid_dates=valid_dates,
    )


def assert_valid_reattempt_schedule(
    target_date: date | str,
    slot: DeliverySlot | str,
    now_ist: datetime | date | None = None,
) -> tuple[date, DeliverySlot]:
    """Validate schedule and raise ScheduleValidationError on any violation."""
    result = validate_reattempt_schedule(target_date=target_date, slot=slot, now_ist=now_ist)
    if not result.valid or result.scheduled_date is None or result.slot is None:
        raise ScheduleValidationError(
            code=result.error_code or "INVALID_SCHEDULE",
            message=result.message or "Invalid re-attempt schedule.",
            valid_dates=result.next_valid_dates,
        )
    return result.scheduled_date, result.slot
