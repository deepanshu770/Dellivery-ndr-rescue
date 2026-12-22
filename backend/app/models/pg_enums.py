"""PostgreSQL ENUM type helpers bound to pure domain enums."""

from enum import Enum

from sqlalchemy.dialects.postgresql import ENUM as PgEnum

from app.domain.enums import (
    DeliverySlot,
    EventActor,
    FailureReason,
    FsmState,
    HandlerMode,
    LanguageCode,
    MessageDirection,
    MessageSender,
    MutationStatus,
    OutcomeClass,
    PiiType,
    ScriptCode,
    TmsActionType,
    TmsPaymentMode,
    TmsShipmentStatus,
)


def pg_enum(enum_cls: type[Enum], name: str) -> PgEnum:
    """Create a PostgreSQL ENUM storing exact enum .value strings."""
    return PgEnum(
        enum_cls,
        name=name,
        values_callable=lambda members: [m.value for m in members],
        create_type=True,
    )


FAILURE_REASON_ENUM = pg_enum(FailureReason, "failure_reason_enum")
DELIVERY_SLOT_ENUM = pg_enum(DeliverySlot, "delivery_slot_enum")
TMS_STATUS_ENUM = pg_enum(TmsShipmentStatus, "tms_shipment_status_enum")
TMS_PAYMENT_MODE_ENUM = pg_enum(TmsPaymentMode, "tms_payment_mode_enum")
FSM_STATE_ENUM = pg_enum(FsmState, "fsm_state_enum")
OUTCOME_CLASS_ENUM = pg_enum(OutcomeClass, "outcome_class_enum")
HANDLER_MODE_ENUM = pg_enum(HandlerMode, "handler_mode_enum")
LANGUAGE_CODE_ENUM = pg_enum(LanguageCode, "language_code_enum")
SCRIPT_CODE_ENUM = pg_enum(ScriptCode, "script_code_enum")
PII_TYPE_ENUM = pg_enum(PiiType, "pii_type_enum")
MESSAGE_DIRECTION_ENUM = pg_enum(MessageDirection, "message_direction_enum")
MESSAGE_SENDER_ENUM = pg_enum(MessageSender, "message_sender_enum")
TMS_ACTION_TYPE_ENUM = pg_enum(TmsActionType, "tms_action_type_enum")
MUTATION_STATUS_ENUM = pg_enum(MutationStatus, "mutation_status_enum")
EVENT_ACTOR_ENUM = pg_enum(EventActor, "event_actor_enum")
