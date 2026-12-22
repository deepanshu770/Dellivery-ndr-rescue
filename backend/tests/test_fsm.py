"""Unit tests for pure domain FSM transitions across all 9 gold outcomes."""

from datetime import datetime

import pytest

from app.domain.enums import FsmState, OutcomeClass, TmsActionType
from app.domain.fsm import (
    TERMINAL_STATES,
    AddressUpdateContext,
    FsmTransitionError,
    ReattemptContext,
    escalate_to_human,
    evaluate_outcome,
    is_terminal_state,
)
from app.domain.scheduling import IST


def test_reattempt_valid_and_invalid_paths() -> None:
    now_ist = datetime(2026, 12, 24, 11, 0, tzinfo=IST)

    bad = evaluate_outcome(
        FsmState.AWAITING_USER_REPLY,
        OutcomeClass.REATTEMPT,
        reattempt=ReattemptContext(target_date="2026-12-27", slot="morning", now_ist=now_ist),
    )
    assert bad.next_state == FsmState.COLLECTING_DETAILS
    assert bad.tms_action is None
    assert bad.validation_error == "SUNDAY_NOT_ALLOWED"
    assert bad.is_terminal is False

    good = evaluate_outcome(
        FsmState.COLLECTING_DETAILS,
        OutcomeClass.REATTEMPT,
        reattempt=ReattemptContext(target_date="2026-12-26", slot="evening", note="Call first", now_ist=now_ist),
    )
    assert good.next_state == FsmState.RESOLVED_REATTEMPT
    assert good.outcome_class == OutcomeClass.REATTEMPT
    assert good.tms_action == TmsActionType.REATTEMPT
    assert good.tms_payload == {"date": "2026-12-26", "slot": "evening", "note": "Call first"}
    assert good.is_terminal is True


def test_address_update_requires_landmark_valid_serviceable_pincode_and_confirmation() -> None:
    # 1. Missing landmark -> COLLECTING_DETAILS
    missing_landmark = evaluate_outcome(
        FsmState.AWAITING_USER_REPLY,
        OutcomeClass.ADDRESS_UPDATE,
        address=AddressUpdateContext(
            line1="Flat 101, Lakeview",
            landmark="",
            city="Bengaluru",
            pincode="560038",
            pincode_valid=True,
            pincode_serviceable=True,
        ),
    )
    assert missing_landmark.next_state == FsmState.COLLECTING_DETAILS
    assert missing_landmark.validation_error == "MISSING_LANDMARK"
    assert missing_landmark.tms_action is None

    # 2. Valid 6-digit but unserviceable pincode (999999) -> COLLECTING_DETAILS
    unserviceable = evaluate_outcome(
        FsmState.COLLECTING_DETAILS,
        OutcomeClass.ADDRESS_UPDATE,
        address=AddressUpdateContext(
            line1="Flat 101, Lakeview",
            landmark="Near Metro Gate 2",
            city="Bengaluru",
            pincode="999999",
            pincode_valid=True,
            pincode_serviceable=False,
        ),
    )
    assert unserviceable.next_state == FsmState.COLLECTING_DETAILS
    assert unserviceable.validation_error == "UNSERVICEABLE_PINCODE"
    assert unserviceable.tms_action is None

    # 3. 5-digit invalid pincode (e.g. 41102) -> COLLECTING_DETAILS
    invalid_pin = evaluate_outcome(
        FsmState.COLLECTING_DETAILS,
        OutcomeClass.ADDRESS_UPDATE,
        address=AddressUpdateContext(
            line1="Flat 101, Lakeview",
            landmark="Near Metro Gate 2",
            city="Pune",
            pincode="41102",
            pincode_valid=False,
            pincode_serviceable=False,
        ),
    )
    assert invalid_pin.next_state == FsmState.COLLECTING_DETAILS
    assert invalid_pin.validation_error == "INVALID_PINCODE"
    assert invalid_pin.tms_action is None

    # 4. Complete & serviceable, not yet confirmed -> AWAITING_CONFIRMATION
    awaiting_confirm = evaluate_outcome(
        FsmState.COLLECTING_DETAILS,
        OutcomeClass.ADDRESS_UPDATE,
        address=AddressUpdateContext(
            line1="Flat 101, Lakeview",
            landmark="Near Metro Gate 2",
            city="Bengaluru",
            pincode="560038",
            pincode_valid=True,
            pincode_serviceable=True,
            confirmed=False,
        ),
    )
    assert awaiting_confirm.next_state == FsmState.AWAITING_CONFIRMATION
    assert awaiting_confirm.tms_action is None
    assert awaiting_confirm.is_terminal is False

    # 5. Confirmed in AWAITING_CONFIRMATION -> RESOLVED_ADDRESS
    resolved = evaluate_outcome(
        FsmState.AWAITING_CONFIRMATION,
        OutcomeClass.ADDRESS_UPDATE,
        address=AddressUpdateContext(
            line1="Flat 101, Lakeview",
            landmark="Near Metro Gate 2",
            city="Bengaluru",
            pincode="560038",
            pincode_valid=True,
            pincode_serviceable=True,
            confirmed=True,
        ),
    )
    assert resolved.next_state == FsmState.RESOLVED_ADDRESS
    assert resolved.outcome_class == OutcomeClass.ADDRESS_UPDATE
    assert resolved.tms_action == TmsActionType.ADDRESS
    assert resolved.tms_payload == {
        "line1": "Flat 101, Lakeview",
        "landmark": "Near Metro Gate 2",
        "city": "Bengaluru",
        "pincode": "560038",
    }
    assert resolved.is_terminal is True


def test_prepaid_and_opt_out_resolve_locally_despite_open_ndr() -> None:
    prepaid = evaluate_outcome(FsmState.AWAITING_USER_REPLY, OutcomeClass.PREPAID)
    assert prepaid.next_state == FsmState.RESOLVED_PREPAID
    assert prepaid.outcome_class == OutcomeClass.PREPAID
    assert prepaid.tms_action == TmsActionType.PAYMENT_MODE
    assert prepaid.tms_payload == {"mode": "prepaid"}
    assert prepaid.resolves_locally_despite_open_ndr is True
    assert prepaid.is_terminal is True

    opt_out = evaluate_outcome(FsmState.AWAITING_USER_REPLY, OutcomeClass.OPT_OUT)
    assert opt_out.next_state == FsmState.CLOSED_OPT_OUT
    assert opt_out.outcome_class == OutcomeClass.OPT_OUT
    assert opt_out.tms_action == TmsActionType.OPT_OUT
    assert opt_out.tms_payload == {}
    assert opt_out.resolves_locally_despite_open_ndr is True
    assert opt_out.is_terminal is True


def test_close_politely_never_calls_opt_out() -> None:
    decision = evaluate_outcome(FsmState.AWAITING_USER_REPLY, OutcomeClass.CLOSE_POLITELY)
    assert decision.next_state == FsmState.CLOSED_ABUSE
    assert decision.outcome_class == OutcomeClass.CLOSE_POLITELY
    assert decision.tms_action is None
    assert decision.is_terminal is True


def test_rto_outcome() -> None:
    decision = evaluate_outcome(
        FsmState.AWAITING_USER_REPLY,
        OutcomeClass.RTO,
        rto_reason="Customer says not ordered",
    )
    assert decision.next_state == FsmState.RESOLVED_RTO
    assert decision.outcome_class == OutcomeClass.RTO
    assert decision.tms_action == TmsActionType.RTO
    assert decision.tms_payload == {"reason": "Customer says not ordered"}
    assert decision.is_terminal is True


def test_no_reply_one_reminder_then_escalate() -> None:
    first = evaluate_outcome(
        FsmState.AWAITING_USER_REPLY,
        OutcomeClass.NO_REPLY,
        reminder_sent=False,
    )
    assert first.next_state == FsmState.AWAITING_USER_REPLY
    assert first.should_send_reminder is True
    assert first.tms_action is None
    assert first.is_terminal is False

    second = evaluate_outcome(
        FsmState.AWAITING_USER_REPLY,
        OutcomeClass.NO_REPLY,
        reminder_sent=True,
    )
    assert second.next_state == FsmState.ESCALATED_NO_REPLY
    assert second.outcome_class == OutcomeClass.NO_REPLY
    assert second.should_send_reminder is False
    assert second.tms_action is None
    assert second.is_terminal is True


@pytest.mark.parametrize("outcome", [OutcomeClass.REDIRECT, OutcomeClass.NO_PROMISE])
def test_redirect_and_no_promise_stay_non_terminal_without_tms_mutation(
    outcome: OutcomeClass,
) -> None:
    decision = evaluate_outcome(FsmState.AWAITING_USER_REPLY, outcome)
    assert decision.next_state == FsmState.AWAITING_USER_REPLY
    assert decision.outcome_class == outcome
    assert decision.tms_action is None
    assert decision.is_terminal is False


def test_terminal_states_reject_further_transitions_and_human_escalation() -> None:
    esc = escalate_to_human(FsmState.COLLECTING_DETAILS)
    assert esc.next_state == FsmState.ESCALATED_HUMAN
    assert esc.tms_action is None
    assert esc.is_terminal is True

    for state in TERMINAL_STATES:
        assert is_terminal_state(state)
        with pytest.raises(FsmTransitionError):
            evaluate_outcome(state, OutcomeClass.PREPAID)
