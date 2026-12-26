"""Async multi-tenant Dellivery TMS HTTP client and write-ahead mutation executor."""

import json
import random
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import canonical_json, hash_tenant_key, scrub_pii_text
from app.domain.enums import EventActor, MutationStatus, TmsActionType
from app.domain.idempotency import build_idempotency_key
from app.integrations.tms.circuit_breaker import CircuitState, TMSCircuitBreaker
from app.integrations.tms.errors import (
    TMSCircuitOpenError,
    TMSError,
    TMSRateLimitError,
    TMSTransportError,
    TMSUpstreamError,
    parse_tms_error,
)
from app.integrations.tms.rate_limiter import Priority, TenantRateLimiter
from app.integrations.tms.reconciler import (
    apply_live_shipment_to_model,
    is_mutation_reflected,
)
from app.models.ledger import TmsMutation
from app.models.shipment import Shipment
from app.repositories.conversation_repo import record_shipment_event

logger = get_logger(__name__)

_ACTION_ENDPOINTS: dict[TmsActionType, str] = {
    TmsActionType.REATTEMPT: "/v1/shipments/{awb}/reattempt",
    TmsActionType.ADDRESS: "/v1/shipments/{awb}/address",
    TmsActionType.PAYMENT_MODE: "/v1/shipments/{awb}/payment-mode",
    TmsActionType.RTO: "/v1/shipments/{awb}/rto",
    TmsActionType.OPT_OUT: "/v1/shipments/{awb}/opt-out",
}


def _normalize_bearer_token(tms_api_key: str) -> str:
    raw = tms_api_key.strip()
    if raw.lower() == "bearer":
        raw = ""
    elif raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    if not raw:
        raise ValueError("tms_api_key must not be empty")
    return raw


@dataclass(frozen=True)
class MutationExecutionResult:
    """Outcome of executing an idempotent write-ahead TMS mutation."""

    mutation: TmsMutation
    idempotency_key: str
    status: MutationStatus
    idempotent_replay: bool
    short_circuited: bool
    reconciled: bool
    response_json: dict[str, Any] | None


class TMSClient:
    """Resilient, multi-tenant async client for the Dellivery TMS API."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        rate_limiter: TenantRateLimiter | None = None,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        max_read_attempts: int | None = None,
        max_mutation_attempts: int | None = None,
        backoff_base_seconds: float | None = None,
        backoff_max_seconds: float | None = None,
        sleeper: Callable[[float], Awaitable[None]] | None = None,
        rng: random.Random | None = None,
        circuit_breaker: TMSCircuitBreaker | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.tms_base_url).rstrip("/")
        self.rate_limiter = rate_limiter or TenantRateLimiter()
        self.circuit_breaker = circuit_breaker or TMSCircuitBreaker(
            failure_threshold=settings.tms_circuit_failure_threshold,
            cooldown_seconds=settings.tms_circuit_cooldown_seconds,
            max_cooldown_seconds=settings.tms_circuit_max_cooldown_seconds,
        )
        self.max_read_attempts = (
            max_read_attempts if max_read_attempts is not None else settings.tms_max_read_attempts
        )
        self.max_mutation_attempts = (
            max_mutation_attempts
            if max_mutation_attempts is not None
            else settings.tms_max_mutation_attempts
        )
        self._backoff_base = (
            backoff_base_seconds
            if backoff_base_seconds is not None
            else settings.tms_backoff_base_seconds
        )
        self._backoff_max = (
            backoff_max_seconds
            if backoff_max_seconds is not None
            else settings.tms_backoff_max_seconds
        )
        self._sleeper = sleeper or self.rate_limiter.sleeper
        self._rng = rng or random.Random()

        if http_client is not None:
            self._client = http_client
            self._owns_client = False
        else:
            timeout = httpx.Timeout(
                connect=settings.tms_connect_timeout_seconds,
                read=settings.tms_read_timeout_seconds,
                write=settings.tms_read_timeout_seconds,
                pool=settings.tms_connect_timeout_seconds,
            )
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=timeout,
                transport=transport,
            )
            self._owns_client = True

    async def aclose(self) -> None:
        """Close the underlying httpx.AsyncClient if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> "TMSClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    def _compute_backoff(self, attempt: int) -> float:
        base = self._backoff_base * (2 ** max(0, attempt - 1))
        jitter = self._rng.uniform(0.0, base * 0.25)
        return min(self._backoff_max, base + jitter)

    async def _send_request(
        self,
        *,
        method: str,
        path: str,
        tms_api_key: str,
        priority: Priority,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        token = _normalize_bearer_token(tms_api_key)
        await self.rate_limiter.acquire(token, priority=priority)

        headers: dict[str, str] = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        if json_body is not None:
            headers["Content-Type"] = "application/json"
        if extra_headers:
            headers.update(extra_headers)

        try:
            return await self._client.request(
                method=method,
                url=path,
                params=params,
                json=dict(json_body) if json_body is not None else None,
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            raise TMSTransportError("TIMEOUT", f"TMS request timed out: {type(exc).__name__}") from exc
        except httpx.TransportError as exc:
            raise TMSTransportError("TRANSPORT_ERROR", f"TMS transport failure: {exc}") from exc

    async def _request_with_read_retries(
        self,
        *,
        method: str,
        path: str,
        tms_api_key: str,
        priority: Priority,
        params: Mapping[str, Any] | None = None,
        allow_404: bool = False,
    ) -> httpx.Response:
        tenant_hash = hash_tenant_key(tms_api_key)
        attempts = max(1, self.max_read_attempts)

        for attempt in range(1, attempts + 1):
            try:
                response = await self._send_request(
                    method=method,
                    path=path,
                    tms_api_key=tms_api_key,
                    priority=priority,
                    params=params,
                )
            except TMSTransportError:
                if attempt >= attempts:
                    raise
                await self._sleeper(self._compute_backoff(attempt))
                continue

            if 200 <= response.status_code < 300:
                return response
            if allow_404 and response.status_code == 404:
                return response

            err = parse_tms_error(response)
            if isinstance(err, TMSRateLimitError):
                delay = (
                    err.retry_after_seconds
                    if err.retry_after_seconds is not None
                    else self._compute_backoff(attempt)
                )
                self.rate_limiter.notify_rate_limited(tenant_hash, delay)
                if attempt >= attempts:
                    raise err
                await self._sleeper(delay)
                continue

            if err.retryable and attempt < attempts:
                await self._sleeper(self._compute_backoff(attempt))
                continue

            raise err

        raise TMSUpstreamError("RETRY_EXHAUSTED", "TMS read retries exhausted", http_status=500)

    async def get_shipment(
        self,
        tms_api_key: str,
        awb: str,
        *,
        priority: Priority = Priority.HIGH,
    ) -> dict[str, Any]:
        """Fetch live shipment state from GET /v1/shipments/{awb}."""
        resp = await self._request_with_read_retries(
            method="GET",
            path=f"/v1/shipments/{awb.strip()}",
            tms_api_key=tms_api_key,
            priority=priority,
        )
        data = resp.json()
        if not isinstance(data, dict):
            raise TMSUpstreamError("INVALID_JSON", "Expected JSON object from shipment endpoint", http_status=resp.status_code)
        return data

    async def list_ndrs(
        self,
        tms_api_key: str,
        *,
        status: str | None = "open",
        page: int = 1,
        per_page: int = 50,
        awb: str | None = None,
        priority: Priority = Priority.LOW,
    ) -> dict[str, Any]:
        """Fetch paginated NDR items from GET /v1/ndr (proactively clamped to per_page <= 50)."""
        clamped_per_page = max(1, min(int(per_page), 50))
        params: dict[str, Any] = {
            "page": max(1, int(page)),
            "per_page": clamped_per_page,
        }
        if status is not None:
            params["status"] = status
        if awb is not None:
            params["awb"] = awb.strip()

        resp = await self._request_with_read_retries(
            method="GET",
            path="/v1/ndr",
            tms_api_key=tms_api_key,
            priority=priority,
            params=params,
        )
        data = resp.json()
        if not isinstance(data, dict):
            raise TMSUpstreamError("INVALID_JSON", "Expected JSON object from NDR list endpoint", http_status=resp.status_code)
        return data

    async def check_pincode_remote(
        self,
        tms_api_key: str,
        pincode: str,
        *,
        priority: Priority = Priority.HIGH,
    ) -> tuple[bool, bool]:
        """Check remote pincode serviceability via GET /v1/pincodes/{pincode}."""
        resp = await self._request_with_read_retries(
            method="GET",
            path=f"/v1/pincodes/{pincode.strip()}",
            tms_api_key=tms_api_key,
            priority=priority,
            allow_404=True,
        )
        if resp.status_code == 404:
            return False, False
        data = resp.json()
        if not isinstance(data, dict):
            return False, False
        return bool(data.get("valid", False)), bool(data.get("serviceable", False))

    async def execute_mutation(
        self,
        session: AsyncSession,
        tms_api_key: str,
        shipment: Shipment,
        conversation_id: uuid.UUID | None,
        action_type: TmsActionType | str,
        payload: Mapping[str, Any],
    ) -> MutationExecutionResult:
        """Execute a write-ahead, idempotent TMS mutation with lost-response reconciliation."""
        tenant_hash = hash_tenant_key(tms_api_key)
        if shipment.tenant_key_hash != tenant_hash:
            raise ValueError("Shipment tenant_key_hash does not match TMS API key")

        action = TmsActionType(action_type)
        canonical_payload: dict[str, Any] = json.loads(canonical_json(dict(payload)))
        idempotency_key = build_idempotency_key(
            tenant_hash,
            shipment.awb,
            shipment.ndr_id,
            action,
            canonical_payload,
        )

        # Atomic upsert-or-select + row lock on tms_mutations
        insert_stmt = (
            pg_insert(TmsMutation)
            .values(
                tenant_key_hash=tenant_hash,
                shipment_id=shipment.id,
                conversation_id=conversation_id,
                awb=shipment.awb,
                ndr_id=shipment.ndr_id,
                action_type=action,
                canonical_payload=canonical_payload,
                idempotency_key=idempotency_key,
                status=MutationStatus.PENDING,
            )
            .on_conflict_do_nothing(index_elements=[TmsMutation.idempotency_key])
        )
        await session.execute(insert_stmt)

        mutation = (
            await session.execute(
                select(TmsMutation)
                .where(TmsMutation.idempotency_key == idempotency_key)
                .with_for_update()
            )
        ).scalar_one()

        if mutation.status in (MutationStatus.CONFIRMED, MutationStatus.RECONCILED):
            return MutationExecutionResult(
                mutation=mutation,
                idempotency_key=idempotency_key,
                status=mutation.status,
                idempotent_replay=mutation.idempotent_replay,
                short_circuited=True,
                reconciled=(mutation.status == MutationStatus.RECONCILED),
                response_json=None,
            )

        await record_shipment_event(
            session,
            tenant_key_hash=tenant_hash,
            shipment_id=shipment.id,
            conversation_id=conversation_id,
            awb=shipment.awb,
            event_type="TMS_WRITE_ATTEMPTED",
            actor=EventActor.SYSTEM,
            summary_masked=f"Prepared TMS {action.value} mutation for {shipment.awb}",
            metadata_masked={
                "action_type": action.value,
                "idempotency_key_prefix": idempotency_key[:8],
            },
        )

        endpoint = _ACTION_ENDPOINTS[action].format(awb=shipment.awb)
        max_attempts = max(1, self.max_mutation_attempts)

        self.circuit_breaker.before_call()

        for attempt in range(1, max_attempts + 1):
            mutation.attempts += 1
            mutation.status = MutationStatus.SENT
            await session.flush()

            try:
                response = await self._send_request(
                    method="POST",
                    path=endpoint,
                    tms_api_key=tms_api_key,
                    priority=Priority.HIGH,
                    json_body=canonical_payload,
                    extra_headers={"Idempotency-Key": idempotency_key},
                )
            except TMSTransportError as exc:
                self.circuit_breaker.record_upstream_failure()
                mutation.http_status = None
                mutation.last_error = scrub_pii_text(f"{exc.code}: {exc.message}")[:500]
                await session.flush()

                reconciled_result = await self._try_reconcile(
                    session=session,
                    tms_api_key=tms_api_key,
                    tenant_hash=tenant_hash,
                    shipment=shipment,
                    conversation_id=conversation_id,
                    mutation=mutation,
                    action=action,
                    canonical_payload=canonical_payload,
                    idempotency_key=idempotency_key,
                    original_error=exc,
                    attempt=attempt,
                    max_attempts=max_attempts,
                )
                if reconciled_result is not None:
                    self.circuit_breaker.record_success()
                    return reconciled_result
                if attempt >= max_attempts or self.circuit_breaker.is_open:
                    raise
                await self._sleeper(self._compute_backoff(attempt))
                continue

            if 200 <= response.status_code < 300:
                self.circuit_breaker.record_success()
                idempotent_replay = (
                    response.headers.get("idempotent-replay", "").strip().lower() == "true"
                )
                resp_json = response.json()
                mutation.status = MutationStatus.CONFIRMED
                mutation.http_status = response.status_code
                mutation.idempotent_replay = idempotent_replay
                mutation.last_error = None

                if isinstance(resp_json, dict) and "status" in resp_json:
                    apply_live_shipment_to_model(shipment, resp_json)
                else:
                    live = await self.get_shipment(tms_api_key, shipment.awb, priority=Priority.HIGH)
                    apply_live_shipment_to_model(shipment, live)

                await record_shipment_event(
                    session,
                    tenant_key_hash=tenant_hash,
                    shipment_id=shipment.id,
                    conversation_id=conversation_id,
                    awb=shipment.awb,
                    event_type="TMS_WRITE_CONFIRMED",
                    actor=EventActor.TMS,
                    summary_masked=(
                        f"TMS {action.value} confirmed for {shipment.awb} "
                        f"(replay={idempotent_replay})"
                    ),
                    metadata_masked={
                        "action_type": action.value,
                        "idempotency_key_prefix": idempotency_key[:8],
                        "http_status": response.status_code,
                        "attempts": mutation.attempts,
                        "idempotent_replay": idempotent_replay,
                    },
                )
                await session.flush()
                return MutationExecutionResult(
                    mutation=mutation,
                    idempotency_key=idempotency_key,
                    status=MutationStatus.CONFIRMED,
                    idempotent_replay=idempotent_replay,
                    short_circuited=False,
                    reconciled=False,
                    response_json=resp_json if isinstance(resp_json, dict) else None,
                )

            err = parse_tms_error(response)
            mutation.http_status = response.status_code
            mutation.last_error = scrub_pii_text(f"{err.code}: {err.message}")[:500]

            if isinstance(err, TMSRateLimitError):
                delay = (
                    err.retry_after_seconds
                    if err.retry_after_seconds is not None
                    else self._compute_backoff(attempt)
                )
                self.rate_limiter.notify_rate_limited(tenant_hash, delay)
                await session.flush()
                if attempt >= max_attempts:
                    raise err
                await self._sleeper(delay)
                continue

            if not err.retryable:
                mutation.status = MutationStatus.FAILED_TERMINAL
                await record_shipment_event(
                    session,
                    tenant_key_hash=tenant_hash,
                    shipment_id=shipment.id,
                    conversation_id=conversation_id,
                    awb=shipment.awb,
                    event_type="TMS_WRITE_FAILED",
                    actor=EventActor.TMS,
                    summary_masked=(
                        f"TMS {action.value} failed terminally ({err.code}) for {shipment.awb}"
                    ),
                    metadata_masked={
                        "action_type": action.value,
                        "idempotency_key_prefix": idempotency_key[:8],
                        "http_status": err.http_status,
                        "error_code": err.code,
                        "attempts": mutation.attempts,
                    },
                )
                await session.flush()
                raise err

            # Retryable 5xx: read live shipment state BEFORE retrying POST (lost-response defense)
            self.circuit_breaker.record_upstream_failure()
            await session.flush()
            reconciled_result = await self._try_reconcile(
                session=session,
                tms_api_key=tms_api_key,
                tenant_hash=tenant_hash,
                shipment=shipment,
                conversation_id=conversation_id,
                mutation=mutation,
                action=action,
                canonical_payload=canonical_payload,
                idempotency_key=idempotency_key,
                original_error=err,
                attempt=attempt,
                max_attempts=max_attempts,
            )
            if reconciled_result is not None:
                self.circuit_breaker.record_success()
                return reconciled_result
            if attempt >= max_attempts or self.circuit_breaker.is_open:
                raise err
            await self._sleeper(self._compute_backoff(attempt))

        raise TMSUpstreamError("RETRY_EXHAUSTED", "TMS mutation retries exhausted", http_status=500)

    async def _try_reconcile(
        self,
        *,
        session: AsyncSession,
        tms_api_key: str,
        tenant_hash: str,
        shipment: Shipment,
        conversation_id: uuid.UUID | None,
        mutation: TmsMutation,
        action: TmsActionType,
        canonical_payload: Mapping[str, Any],
        idempotency_key: str,
        original_error: TMSError,
        attempt: int,
        max_attempts: int,
    ) -> MutationExecutionResult | None:
        """Inspect GET /v1/shipments/{awb} before retrying an ambiguous POST failure."""
        try:
            live_shipment = await self.get_shipment(
                tms_api_key,
                shipment.awb,
                priority=Priority.HIGH,
            )
        except TMSError as read_err:
            logger.warning(
                "Reconciliation read failed",
                extra={"awb": shipment.awb, "error_code": read_err.code},
            )
            if not read_err.retryable:
                raise
            if attempt >= max_attempts:
                raise original_error from read_err
            return None

        if not is_mutation_reflected(action, canonical_payload, live_shipment):
            return None

        mutation.status = MutationStatus.RECONCILED
        apply_live_shipment_to_model(shipment, live_shipment)
        await record_shipment_event(
            session,
            tenant_key_hash=tenant_hash,
            shipment_id=shipment.id,
            conversation_id=conversation_id,
            awb=shipment.awb,
            event_type="TMS_WRITE_RECONCILED",
            actor=EventActor.TMS,
            summary_masked=(
                f"TMS {action.value} reconciled from live shipment state for {shipment.awb}"
            ),
            metadata_masked={
                "action_type": action.value,
                "idempotency_key_prefix": idempotency_key[:8],
                "attempts": mutation.attempts,
                "reconciled": True,
            },
        )
        await session.flush()
        return MutationExecutionResult(
            mutation=mutation,
            idempotency_key=idempotency_key,
            status=MutationStatus.RECONCILED,
            idempotent_replay=False,
            short_circuited=False,
            reconciled=True,
            response_json=live_shipment,
        )

    async def replay_single_mutation(
        self,
        session: AsyncSession,
        tms_api_key: str,
        shipment: Shipment,
        mutation: TmsMutation,
        *,
        priority: Priority = Priority.LOW,
    ) -> MutationExecutionResult:
        """Perform one circuit-breaker-guarded reconcile-or-POST attempt for an outbox row."""
        tenant_hash = hash_tenant_key(tms_api_key)
        action = mutation.action_type
        canonical_payload = dict(mutation.canonical_payload or {})
        idempotency_key = mutation.idempotency_key

        if mutation.status in (MutationStatus.CONFIRMED, MutationStatus.RECONCILED):
            return MutationExecutionResult(
                mutation=mutation,
                idempotency_key=idempotency_key,
                status=mutation.status,
                idempotent_replay=mutation.idempotent_replay,
                short_circuited=True,
                reconciled=(mutation.status == MutationStatus.RECONCILED),
                response_json=None,
            )

        self.circuit_breaker.before_call()

        # Reconcile first before issuing another POST in case an earlier attempt landed.
        reconciled = await self._try_reconcile(
            session=session,
            tms_api_key=tms_api_key,
            tenant_hash=tenant_hash,
            shipment=shipment,
            conversation_id=mutation.conversation_id,
            mutation=mutation,
            action=action,
            canonical_payload=canonical_payload,
            idempotency_key=idempotency_key,
            original_error=TMSUpstreamError("OUTBOX_PROBE", "Outbox reconciliation check", http_status=500),
            attempt=1,
            max_attempts=2,
        )
        if reconciled is not None:
            self.circuit_breaker.record_success()
            return reconciled

        endpoint = _ACTION_ENDPOINTS[action].format(awb=shipment.awb)
        mutation.attempts += 1
        mutation.status = MutationStatus.SENT
        await session.flush()

        try:
            response = await self._send_request(
                method="POST",
                path=endpoint,
                tms_api_key=tms_api_key,
                priority=priority,
                json_body=canonical_payload,
                extra_headers={"Idempotency-Key": idempotency_key},
            )
        except TMSTransportError as exc:
            self.circuit_breaker.record_upstream_failure()
            mutation.status = MutationStatus.PENDING
            mutation.http_status = None
            mutation.last_error = scrub_pii_text(f"{exc.code}: {exc.message}")[:500]
            await session.flush()
            raise

        if 200 <= response.status_code < 300:
            self.circuit_breaker.record_success()
            idempotent_replay = (
                response.headers.get("idempotent-replay", "").strip().lower() == "true"
            )
            resp_json = response.json()
            mutation.status = MutationStatus.CONFIRMED
            mutation.http_status = response.status_code
            mutation.idempotent_replay = idempotent_replay
            mutation.last_error = None
            if isinstance(resp_json, dict) and "status" in resp_json:
                apply_live_shipment_to_model(shipment, resp_json)
            else:
                live = await self.get_shipment(tms_api_key, shipment.awb, priority=priority)
                apply_live_shipment_to_model(shipment, live)
            await record_shipment_event(
                session,
                tenant_key_hash=tenant_hash,
                shipment_id=shipment.id,
                conversation_id=mutation.conversation_id,
                awb=shipment.awb,
                event_type="TMS_WRITE_CONFIRMED",
                actor=EventActor.TMS,
                summary_masked=f"TMS outbox {action.value} confirmed for {shipment.awb} (replay={idempotent_replay})",
                metadata_masked={
                    "action_type": action.value,
                    "idempotency_key_prefix": idempotency_key[:8],
                    "http_status": response.status_code,
                    "attempts": mutation.attempts,
                    "idempotent_replay": idempotent_replay,
                    "from_outbox": True,
                },
            )
            await session.flush()
            return MutationExecutionResult(
                mutation=mutation,
                idempotency_key=idempotency_key,
                status=MutationStatus.CONFIRMED,
                idempotent_replay=idempotent_replay,
                short_circuited=False,
                reconciled=False,
                response_json=resp_json if isinstance(resp_json, dict) else None,
            )

        err = parse_tms_error(response)
        mutation.http_status = response.status_code
        mutation.last_error = scrub_pii_text(f"{err.code}: {err.message}")[:500]

        if isinstance(err, TMSRateLimitError):
            delay = (
                err.retry_after_seconds
                if err.retry_after_seconds is not None
                else self._compute_backoff(mutation.attempts)
            )
            self.rate_limiter.notify_rate_limited(tenant_hash, delay)
            mutation.status = MutationStatus.PENDING
            await session.flush()
            raise err

        if not err.retryable:
            mutation.status = MutationStatus.FAILED_TERMINAL
            await record_shipment_event(
                session,
                tenant_key_hash=tenant_hash,
                shipment_id=shipment.id,
                conversation_id=mutation.conversation_id,
                awb=shipment.awb,
                event_type="TMS_WRITE_FAILED",
                actor=EventActor.TMS,
                summary_masked=f"TMS outbox {action.value} failed terminally ({err.code}) for {shipment.awb}",
                metadata_masked={
                    "action_type": action.value,
                    "idempotency_key_prefix": idempotency_key[:8],
                    "http_status": err.http_status,
                    "error_code": err.code,
                    "attempts": mutation.attempts,
                },
            )
            await session.flush()
            raise err

        self.circuit_breaker.record_upstream_failure()
        mutation.status = MutationStatus.PENDING
        await session.flush()
        raise err
