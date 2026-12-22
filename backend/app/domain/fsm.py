"""Pure conversation Finite State Machine (FSM) rules for all 9 gold outcomes."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.domain.enums import DeliverySlot, FsmState, OutcomeClass, TmsActionType
from app.domain.scheduling import validate_reattempt_schedule

TERMINAL_STATES: frozenset[FsmState] = frozenset(
    {
        FsmState.RESOLVED_REATTEMPT,
        FsmState.RESOLVED_ADDRESS,
        FsmState.RESOLVED_PREPAID,
        FsmState.RESOLVED_RTO,
        FsmState.CLOSED_OPT_OUT,
        FsmState.CLOSED_ABUSE,
        FsmState.ESCALATED_NO_REPLY,
        FsmState.ESCALATED_HUMAN,
    }
)

NON_TERMINAL_STATES: frozenset[FsmState] = frozenset(
    {
        FsmState.INIT,
        FsmState.AWAITING_USER_REPLY,
        FsmState.COLLECTING_DETAILS,
        FsmState.AWAITING_CONFIRMATION,
    }
)

LOCALLY_RESOLVED_DESPITE_OPEN_NDR: frozenset[OutcomeClass] = frozenset(
    {OutcomeClass.PREPAID, OutcomeClass.OPT_OUT}
)

_ALL_RESOLUTION_TARGETS: frozenset[FsmState] = frozenset(
    {
        FsmState.AWAITING_USER_REPLY,
        FsmState.COLLECTING_DETAILS,
        FsmState.AWAITING_CONFIRMATION,
        FsmState.RESOLVED_REATTEMPT,
        FsmState.RESOLVED_ADDRESS,
        FsmState.RESOLVED_PREPAID,
        FsmState.RESOLVED_RTO,
        FsmState.CLOSED_OPT_OUT,
        FsmState.CLOSED_ABUSE,
        FsmState.ESCALATED_NO_REPLY,
        FsmState.ESCALATED_HUMAN,
    }
)

ALLOWED_TRANSITIONS: dict[FsmState, frozenset[FsmState]] = {
    FsmState.INIT: _ALL_RESOLUTION_TARGETS,
    FsmState.AWAITING_USER_REPLY: _ALL_RESOLUTION_TARGETS,
    FsmState.COLLECTING_DETAILS: frozenset(
        {
            FsmState.COLLECTING_DETAILS,
            FsmState.AWAITING_CONFIRMATION,
            FsmState.RESOLVED_REATTEMPT,
            FsmState.RESOLVED_PREPAID,
            FsmState.RESOLVED_RTO,
            FsmState.CLOSED_OPT_OUT,
            FsmState.CLOSED_ABUSE,
            FsmState.ESCALATED_NO_REPLY,
            FsmState.ESCALATED_HUMAN,
        }
    ),
    FsmState.AWAITING_CONFIRMATION: frozenset(
        {
            FsmState.COLLECTING_DETAILS,
            FsmState.AWAITING_CONFIRMATION,
            FsmState.RESOLVED_REATTEMPT,
            FsmState.RESOLVED_ADDRESS,
            FsmState.RESOLVED_PREPAID,
            FsmState.RESOLVED_RTO,
            FsmState.CLOSED_OPT_OUT,
            FsmState.CLOSED_ABUSE,
            FsmState.ESCALATED_NO_REPLY,
            FsmState.ESCALATED_HUMAN,
        }
    ),
    **{state: frozenset() for state in TERMINAL_STATES},
}


class FsmTransitionError(ValueError):
    """Raised when an invalid FSM state transition is attempted."""


@dataclass(frozen=True)
class AddressUpdateContext:
    """Validated inputs required before an address_update can enter confirmation."""

    line1: str | None = None
    landmark: str | None = None
    city: str | None = None
    pincode: str | None = None
    pincode_valid: bool = False
    pincode_serviceable: bool = False
    confirmed: bool = False


@dataclass(frozen=True)
class ReattemptContext:
    """Requested schedule inputs for a reattempt outcome."""

    target_date: date | str | None = None
    slot: DeliverySlot | str | None = None
    note: str = ""
    now_ist: datetime | date | None = None


@dataclass(frozen=True)
class FsmDecision:
    """Pure transition output produced by evaluating an outcome against current FSM state."""

    next_state: FsmState
    outcome_class: OutcomeClass | None
    tms_action: TmsActionType | None
    tms_payload: dict[str, Any] | None
    pending_action: dict[str, Any] | None
    is_terminal: bool
    resolves_locally_despite_open_ndr: bool = False
    should_send_reminder: bool = False
    validation_error: str | None = None


def is_terminal_state(state: FsmState) -> bool:
    """Return True if the FSM state is terminal and accepts no further transitions."""
    return state in TERMINAL_STATES


def can_transition(current_state: FsmState, next_state: FsmState) -> bool:
    """Check whether transitioning from current_state to next_state is permitted."""
    return next_state in ALLOWED_TRANSITIONS[current_state]


def assert_transition(current_state: FsmState, next_state: FsmState) -> FsmState:
    """Validate an FSM transition and raise FsmTransitionError if disallowed."""
    if not can_transition(current_state, next_state):
        raise FsmTransitionError(
            f"Invalid FSM transition from {current_state.value} to {next_state.value}"
        )
    return next_state


def _stay_non_terminal_state(current_state: FsmState) -> FsmState:
    if current_state == FsmState.INIT:
        return FsmState.AWAITING_USER_REPLY
    return current_state


def _apply_reattempt(current_state: FsmState, ctx: ReattemptContext | None) -> FsmDecision:
    if ctx is None or ctx.target_date is None or ctx.slot is None:
        next_state = assert_transition(current_state, FsmState.COLLECTING_DETAILS)
        return FsmDecision(
            next_state=next_state,
            outcome_class=None,
            tms_action=None,
            tms_payload=None,
            pending_action={"action": OutcomeClass.REATTEMPT.value, "missing": ["date", "slot"]},
            is_terminal=False,
            validation_error="MISSING_SCHEDULE_FIELDS",
        )

    check = validate_reattempt_schedule(
        target_date=ctx.target_date,
        slot=ctx.slot,
        now_ist=ctx.now_ist,
    )
    if not check.valid or check.scheduled_date is None or check.slot is None:
        next_state = assert_transition(current_state, FsmState.COLLECTING_DETAILS)
        return FsmDecision(
            next_state=next_state,
            outcome_class=None,
            tms_action=None,
            tms_payload=None,
            pending_action={
                "action": OutcomeClass.REATTEMPT.value,
                "next_valid_dates": [d.isoformat() for d in check.next_valid_dates],
            },
            is_terminal=False,
            validation_error=check.error_code,
        )

    next_state = assert_transition(current_state, FsmState.RESOLVED_REATTEMPT)
    payload = {
        "date": check.scheduled_date.isoformat(),
        "slot": check.slot.value,
        "note": ctx.note.strip(),
    }
    return FsmDecision(
        next_state=next_state,
        outcome_class=OutcomeClass.REATTEMPT,
        tms_action=TmsActionType.REATTEMPT,
        tms_payload=payload,
        pending_action=None,
        is_terminal=True,
    )


def _apply_address_update(
    current_state: FsmState,
    ctx: AddressUpdateContext | None,
) -> FsmDecision:
    if ctx is None:
        next_state = assert_transition(current_state, FsmState.COLLECTING_DETAILS)
        return FsmDecision(
            next_state=next_state,
            outcome_class=None,
            tms_action=None,
            tms_payload=None,
            pending_action={"action": OutcomeClass.ADDRESS_UPDATE.value},
            is_terminal=False,
            validation_error="MISSING_ADDRESS_DETAILS",
        )

    line1 = (ctx.line1 or "").strip()
    landmark = (ctx.landmark or "").strip()
    city = (ctx.city or "").strip()
    pincode = (ctx.pincode or "").strip()

    if not line1:
        error = "MISSING_LINE1"
    elif not landmark:
        error = "MISSING_LANDMARK"
    elif len(pincode) != 6 or not pincode.isdigit() or not ctx.pincode_valid:
        error = "INVALID_PINCODE"
    elif not ctx.pincode_serviceable:
        error = "UNSERVICEABLE_PINCODE"
    else:
        error = None

    if error is not None:
        next_state = assert_transition(current_state, FsmState.COLLECTING_DETAILS)
        return FsmDecision(
            next_state=next_state,
            outcome_class=None,
            tms_action=None,
            tms_payload=None,
            pending_action={
                "action": OutcomeClass.ADDRESS_UPDATE.value,
                "has_line1": bool(line1),
                "has_landmark": bool(landmark),
                "pincode": pincode or None,
                "pincode_verified": ctx.pincode_valid and ctx.pincode_serviceable,
            },
            is_terminal=False,
            validation_error=error,
        )

    address_payload = {
        "line1": line1,
        "landmark": landmark,
        "city": city,
        "pincode": pincode,
    }

    if current_state != FsmState.AWAITING_CONFIRMATION or not ctx.confirmed:
        next_state = assert_transition(current_state, FsmState.AWAITING_CONFIRMATION)
        return FsmDecision(
            next_state=next_state,
            outcome_class=None,
            tms_action=None,
            tms_payload=None,
            pending_action={
                "action": OutcomeClass.ADDRESS_UPDATE.value,
                "landmark_collected": True,
                "pincode_verified": True,
                "awaiting_confirmation": True,
                "candidate_pincode": pincode,
            },
            is_terminal=False,
        )

    next_state = assert_transition(current_state, FsmState.RESOLVED_ADDRESS)
    return FsmDecision(
        next_state=next_state,
        outcome_class=OutcomeClass.ADDRESS_UPDATE,
        tms_action=TmsActionType.ADDRESS,
        tms_payload=address_payload,
        pending_action=None,
        is_terminal=True,
    )


def evaluate_outcome(
    current_state: FsmState,
    outcome_class: OutcomeClass,
    *,
    reattempt: ReattemptContext | None = None,
    address: AddressUpdateContext | None = None,
    rto_reason: str = "Customer confirmed return",
    reminder_sent: bool = False,
) -> FsmDecision:
    """Evaluate one of the 9 gold outcome classes against current FSM state."""
    if is_terminal_state(current_state):
        raise FsmTransitionError(
            f"Cannot apply outcome '{outcome_class.value}' in terminal state {current_state.value}"
        )

    if outcome_class == OutcomeClass.REATTEMPT:
        return _apply_reattempt(current_state, reattempt)

    if outcome_class == OutcomeClass.ADDRESS_UPDATE:
        return _apply_address_update(current_state, address)

    if outcome_class == OutcomeClass.PREPAID:
        next_state = assert_transition(current_state, FsmState.RESOLVED_PREPAID)
        return FsmDecision(
            next_state=next_state,
            outcome_class=OutcomeClass.PREPAID,
            tms_action=TmsActionType.PAYMENT_MODE,
            tms_payload={"mode": "prepaid"},
            pending_action=None,
            is_terminal=True,
            resolves_locally_despite_open_ndr=True,
        )

    if outcome_class == OutcomeClass.RTO:
        next_state = assert_transition(current_state, FsmState.RESOLVED_RTO)
        return FsmDecision(
            next_state=next_state,
            outcome_class=OutcomeClass.RTO,
            tms_action=TmsActionType.RTO,
            tms_payload={"reason": rto_reason.strip() or "Customer confirmed return"},
            pending_action=None,
            is_terminal=True,
        )

    if outcome_class == OutcomeClass.OPT_OUT:
        next_state = assert_transition(current_state, FsmState.CLOSED_OPT_OUT)
        return FsmDecision(
            next_state=next_state,
            outcome_class=OutcomeClass.OPT_OUT,
            tms_action=TmsActionType.OPT_OUT,
            tms_payload={},
            pending_action=None,
            is_terminal=True,
            resolves_locally_despite_open_ndr=True,
        )

    if outcome_class == OutcomeClass.CLOSE_POLITELY:
        # Abusive customers close politely locally and NEVER trigger /opt-out.
        next_state = assert_transition(current_state, FsmState.CLOSED_ABUSE)
        return FsmDecision(
            next_state=next_state,
            outcome_class=OutcomeClass.CLOSE_POLITELY,
            tms_action=None,
            tms_payload=None,
            pending_action=None,
            is_terminal=True,
        )

    if outcome_class == OutcomeClass.NO_REPLY:
        if not reminder_sent:
            next_state = assert_transition(current_state, FsmState.AWAITING_USER_REPLY)
            return FsmDecision(
                next_state=next_state,
                outcome_class=None,
                tms_action=None,
                tms_payload=None,
                pending_action={"action": OutcomeClass.NO_REPLY.value, "reminder_pending": True},
                is_terminal=False,
                should_send_reminder=True,
            )
        next_state = assert_transition(current_state, FsmState.ESCALATED_NO_REPLY)
        return FsmDecision(
            next_state=next_state,
            outcome_class=OutcomeClass.NO_REPLY,
            tms_action=None,
            tms_payload=None,
            pending_action=None,
            is_terminal=True,
        )

    if outcome_class in (OutcomeClass.REDIRECT, OutcomeClass.NO_PROMISE):
        target = _stay_non_terminal_state(current_state)
        next_state = assert_transition(current_state, target)
        return FsmDecision(
            next_state=next_state,
            outcome_class=outcome_class,
            tms_action=None,
            tms_payload=None,
            pending_action=None,
            is_terminal=False,
        )

    raise FsmTransitionError(f"Unsupported outcome class: {outcome_class}")


def escalate_to_human(current_state: FsmState) -> FsmDecision:
    """Escalate an active conversation to the human ops desk without mutating TMS."""
    next_state = assert_transition(current_state, FsmState.ESCALATED_HUMAN)
    return FsmDecision(
        next_state=next_state,
        outcome_class=None,
        tms_action=None,
        tms_payload=None,
        pending_action=None,
        is_terminal=True,
    )
