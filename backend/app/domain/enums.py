"""Pure domain enums matching verified TMS contract and pilot dataset values."""

from enum import Enum


class FailureReason(str, Enum):
    """Five verified NDR failure reason codes from ndr_events.jsonl / TMS."""

    CUSTOMER_NOT_REACHABLE = "CUSTOMER_NOT_REACHABLE"
    ADDRESS_ISSUE = "ADDRESS_ISSUE"
    FUTURE_DELIVERY_REQUESTED = "FUTURE_DELIVERY_REQUESTED"
    CUSTOMER_REFUSED = "CUSTOMER_REFUSED"
    COD_NOT_READY = "COD_NOT_READY"


class DeliverySlot(str, Enum):
    """Verified re-attempt delivery time slots."""

    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"


class TmsShipmentStatus(str, Enum):
    """Observed live shipment statuses from GET /v1/shipments/{awb}."""

    NDR = "NDR"
    REATTEMPT_SCHEDULED = "REATTEMPT_SCHEDULED"
    RTO_CONFIRMED = "RTO_CONFIRMED"


class TmsPaymentMode(str, Enum):
    """Observed live payment modes from GET /v1/shipments/{awb}."""

    COD = "COD"
    PREPAID_PENDING = "PREPAID_PENDING"


class FsmState(str, Enum):
    """Conversation finite-state-machine states."""

    INIT = "INIT"
    AWAITING_USER_REPLY = "AWAITING_USER_REPLY"
    COLLECTING_DETAILS = "COLLECTING_DETAILS"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    RESOLVED_REATTEMPT = "RESOLVED_REATTEMPT"
    RESOLVED_ADDRESS = "RESOLVED_ADDRESS"
    RESOLVED_PREPAID = "RESOLVED_PREPAID"
    RESOLVED_RTO = "RESOLVED_RTO"
    CLOSED_OPT_OUT = "CLOSED_OPT_OUT"
    CLOSED_ABUSE = "CLOSED_ABUSE"
    ESCALATED_NO_REPLY = "ESCALATED_NO_REPLY"
    ESCALATED_HUMAN = "ESCALATED_HUMAN"


class OutcomeClass(str, Enum):
    """Nine gold conversation outcome classes from sample_conversations.jsonl."""

    REATTEMPT = "reattempt"
    ADDRESS_UPDATE = "address_update"
    PREPAID = "prepaid"
    RTO = "rto"
    NO_REPLY = "no_reply"
    CLOSE_POLITELY = "close_politely"
    REDIRECT = "redirect"
    NO_PROMISE = "no_promise"
    OPT_OUT = "opt_out"


class HandlerMode(str, Enum):
    """Active conversation handler mode."""

    BOT = "BOT"
    HUMAN = "HUMAN"


class LanguageCode(str, Enum):
    """Supported customer conversation languages."""

    EN = "en"
    HI = "hi"
    HINGLISH = "hinglish"
    TA = "ta"


class ScriptCode(str, Enum):
    """Detected text script profiles."""

    LATIN = "latin"
    DEVANAGARI = "devanagari"
    TAMIL = "tamil"
    MIXED = "mixed"


class PiiType(str, Enum):
    """Tokenized PII categories stored in pii_vault."""

    NAME = "NAME"
    PHONE = "PHONE"
    EMAIL = "EMAIL"
    ADDRESS = "ADDRESS"
    UPI = "UPI"


class MessageDirection(str, Enum):
    """Message flow direction."""

    INBOUND = "INBOUND"
    OUTBOUND = "OUTBOUND"


class MessageSender(str, Enum):
    """Actor originating a message."""

    CUSTOMER = "CUSTOMER"
    BOT = "BOT"
    OPS = "OPS"
    SYSTEM = "SYSTEM"


class TmsActionType(str, Enum):
    """Write-ahead TMS mutation action types."""

    REATTEMPT = "reattempt"
    ADDRESS = "address"
    PAYMENT_MODE = "payment_mode"
    OPT_OUT = "opt_out"
    RTO = "rto"


class MutationStatus(str, Enum):
    """Lifecycle states of a write-ahead TMS mutation."""

    PENDING = "PENDING"
    SENT = "SENT"
    CONFIRMED = "CONFIRMED"
    RECONCILED = "RECONCILED"
    FAILED_TERMINAL = "FAILED_TERMINAL"


class EventActor(str, Enum):
    """Actor recorded in the append-only shipment_events timeline."""

    BOT = "BOT"
    CUSTOMER = "CUSTOMER"
    OPS = "OPS"
    TMS = "TMS"
    SYSTEM = "SYSTEM"
