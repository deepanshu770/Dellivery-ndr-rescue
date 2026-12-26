"""Resilient multi-tenant Dellivery TMS integration package."""

from app.integrations.tms.circuit_breaker import CircuitState, TMSCircuitBreaker
from app.integrations.tms.client import MutationExecutionResult, TMSClient
from app.integrations.tms.errors import (
    TMSAuthError,
    TMSCircuitOpenError,
    TMSConflictError,
    TMSError,
    TMSNotFoundError,
    TMSRateLimitError,
    TMSTransportError,
    TMSUpstreamError,
    TMSValidationError,
    parse_retry_after,
    parse_tms_error,
)
from app.integrations.tms.ndr_sync import (
    NdrSyncResult,
    hydrate_shipment_for_eval,
    sync_open_ndrs,
)
from app.integrations.tms.pincode_service import (
    PINCODE_PATTERN,
    PincodeCheckResult,
    PincodeService,
)
from app.integrations.tms.rate_limiter import Priority, TenantRateLimiter
from app.integrations.tms.reconciler import (
    apply_live_shipment_to_model,
    is_mutation_reflected,
)

__all__ = [
    "CircuitState",
    "MutationExecutionResult",
    "NdrSyncResult",
    "PINCODE_PATTERN",
    "PincodeCheckResult",
    "PincodeService",
    "Priority",
    "TMSAuthError",
    "TMSCircuitBreaker",
    "TMSCircuitOpenError",
    "TMSClient",
    "TMSConflictError",
    "TMSError",
    "TMSNotFoundError",
    "TMSRateLimitError",
    "TMSTransportError",
    "TMSUpstreamError",
    "TMSValidationError",
    "TenantRateLimiter",
    "apply_live_shipment_to_model",
    "hydrate_shipment_for_eval",
    "is_mutation_reflected",
    "parse_retry_after",
    "parse_tms_error",
    "sync_open_ndrs",
]
