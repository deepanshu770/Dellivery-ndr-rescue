"""Asynchronous transactional outbox worker for retrying queued TMS mutations safely."""

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.pii_vault import get_vault_mapping, rehydrate_from_mapping
from app.agent.templates import render_opt_out_confirmation, render_resolution_success
from app.core.config import Settings, get_settings
from app.core.key_vault import TenantKeyVault
from app.core.logging import get_logger
from app.domain.enums import (
    EventActor,
    FsmState,
    HandlerMode,
    MessageDirection,
    MessageSender,
    MutationStatus,
    OutcomeClass,
    TmsActionType,
)
from app.domain.fsm import escalate_to_human, is_terminal_state
from app.integrations.tms.client import TMSClient
from app.integrations.tms.errors import TMSCircuitOpenError, TMSError
from app.integrations.tms.rate_limiter import Priority
from app.models.conversation import Conversation, Message
from app.models.ledger import TmsMutation
from app.models.shipment import Shipment
from app.repositories.conversation_repo import record_shipment_event

logger = get_logger(__name__)

OUTBOX_DEAD_LETTER_PREFIX = "OUTBOX_MAX_RETRIES_EXCEEDED:"

_ACTION_TO_RESOLUTION: dict[TmsActionType, tuple[FsmState, OutcomeClass, str]] = {
    TmsActionType.REATTEMPT: (FsmState.RESOLVED_REATTEMPT, OutcomeClass.REATTEMPT, "reattempt"),
    TmsActionType.ADDRESS: (FsmState.RESOLVED_ADDRESS, OutcomeClass.ADDRESS_UPDATE, "address_update"),
    TmsActionType.PAYMENT_MODE: (FsmState.RESOLVED_PREPAID, OutcomeClass.PREPAID, "prepaid"),
    TmsActionType.RTO: (FsmState.RESOLVED_RTO, OutcomeClass.RTO, "rto"),
    TmsActionType.OPT_OUT: (FsmState.CLOSED_OPT_OUT, OutcomeClass.OPT_OUT, "opt_out"),
}


@dataclass(frozen=True)
class OutboxSweepResult:
    """Summary of one asynchronous outbox drain pass."""

    claimed: int = 0
    confirmed: int = 0
    reconciled: int = 0
    retried: int = 0
    dead_lettered: int = 0
    skipped_backoff: int = 0
    circuit_open: bool = False
    processed_mutation_ids: list[uuid.UUID] = field(default_factory=list)


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(UTC)
    return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def compute_outbox_backoff_seconds(
    attempts: int,
    *,
    base_seconds: float,
    max_seconds: float,
) -> float:
    """Return exponential backoff delay in seconds before the next retry attempt."""
    if attempts <= 0:
        return 0.0
    delay = base_seconds * (2 ** max(0, attempts - 1))
    return min(max_seconds, delay)


async def _resolve_linked_conversation(
    session: AsyncSession,
    *,
    mutation: TmsMutation,
    response_json: dict | None,
    effective_now: datetime,
) -> None:
    if mutation.conversation_id is None:
        return
    conv = (
        await session.execute(
            select(Conversation)
            .where(Conversation.id == mutation.conversation_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if conv is None or is_terminal_state(conv.fsm_state):
        return

    next_state, outcome_cls, template_action = _ACTION_TO_RESOLUTION[mutation.action_type]
    conv.fsm_state = next_state
    conv.outcome_class = outcome_cls
    conv.pending_action = None
    conv.resolved_at = effective_now
    if mutation.action_type == TmsActionType.OPT_OUT:
        conv.opted_out_at = effective_now

    if mutation.action_type == TmsActionType.OPT_OUT:
        reply_masked = render_opt_out_confirmation(conv.active_language)
    else:
        reply_masked = render_resolution_success(
            conv.active_language,
            action=template_action,
            payload=mutation.canonical_payload or {},
            live_response=response_json,
        )

    vault_map = await get_vault_mapping(session, conv.id)
    reply_raw = rehydrate_from_mapping(reply_masked, vault_map)
    session.add(
        Message(
            conversation_id=conv.id,
            direction=MessageDirection.OUTBOUND,
            sender=MessageSender.SYSTEM,
            raw_text=reply_raw,
            masked_text=reply_masked,
            detected_language=conv.active_language.value,
            detected_script=conv.active_script.value,
            created_at=effective_now,
        )
    )
    await record_shipment_event(
        session,
        tenant_key_hash=mutation.tenant_key_hash,
        shipment_id=mutation.shipment_id,
        conversation_id=conv.id,
        awb=mutation.awb,
        event_type="TMS_OUTBOX_DRAINED",
        actor=EventActor.SYSTEM,
        summary_masked=f"Outbox synced {mutation.action_type.value} for {mutation.awb}",
        metadata_masked={
            "action_type": mutation.action_type.value,
            "idempotency_key_prefix": mutation.idempotency_key[:8],
            "attempts": mutation.attempts,
        },
    )


async def _dead_letter_mutation(
    session: AsyncSession,
    *,
    mutation: TmsMutation,
    reason: str,
    effective_now: datetime,
) -> None:
    mutation.status = MutationStatus.FAILED_TERMINAL
    mutation.last_error = f"{OUTBOX_DEAD_LETTER_PREFIX} {reason}"[:500]
    if mutation.conversation_id is not None:
        conv = (
            await session.execute(
                select(Conversation)
                .where(Conversation.id == mutation.conversation_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if conv is not None and not is_terminal_state(conv.fsm_state):
            esc = escalate_to_human(conv.fsm_state)
            conv.fsm_state = esc.next_state
            conv.handler_mode = HandlerMode.HUMAN
            conv.resolved_at = effective_now

    await record_shipment_event(
        session,
        tenant_key_hash=mutation.tenant_key_hash,
        shipment_id=mutation.shipment_id,
        conversation_id=mutation.conversation_id,
        awb=mutation.awb,
        event_type="TMS_OUTBOX_DEAD_LETTERED",
        actor=EventActor.SYSTEM,
        summary_masked=(
            f"Parked TMS {mutation.action_type.value} after max retries ({mutation.attempts}) for {mutation.awb}"
        ),
        metadata_masked={
            "action_type": mutation.action_type.value,
            "idempotency_key_prefix": mutation.idempotency_key[:8],
            "attempts": mutation.attempts,
        },
    )


async def run_outbox_sweep(
    session: AsyncSession,
    *,
    tms_client: TMSClient,
    key_vault: TenantKeyVault,
    settings: Settings | None = None,
    now_utc: datetime | None = None,
    limit: int | None = None,
) -> OutboxSweepResult:
    """Drain queued PENDING/SENT mutations with circuit breaker, backoff, and max retries."""
    cfg = settings or get_settings()
    effective_now = _ensure_utc(now_utc)
    batch_limit = max(1, limit if limit is not None else cfg.outbox_batch_limit)

    if tms_client.circuit_breaker.is_open:
        return OutboxSweepResult(circuit_open=True)

    async def _impl() -> OutboxSweepResult:
        rows = (
            await session.execute(
                select(TmsMutation)
                .where(TmsMutation.status.in_((MutationStatus.PENDING, MutationStatus.SENT)))
                .order_by(TmsMutation.created_at.asc(), TmsMutation.id.asc())
                .limit(batch_limit)
                .with_for_update(skip_locked=True)
            )
        ).scalars().all()

        claimed = len(rows)
        confirmed = 0
        reconciled = 0
        retried = 0
        dead_lettered = 0
        skipped_backoff = 0
        circuit_open = False
        processed_ids: list[uuid.UUID] = []

        for mutation in rows:
            if tms_client.circuit_breaker.is_open:
                circuit_open = True
                break

            if mutation.attempts >= max(1, cfg.outbox_max_attempts):
                await _dead_letter_mutation(
                    session,
                    mutation=mutation,
                    reason=f"Reached max attempts ({mutation.attempts}/{cfg.outbox_max_attempts})",
                    effective_now=effective_now,
                )
                dead_lettered += 1
                processed_ids.append(mutation.id)
                continue

            wait_sec = compute_outbox_backoff_seconds(
                mutation.attempts,
                base_seconds=cfg.outbox_backoff_base_seconds,
                max_seconds=cfg.outbox_backoff_max_seconds,
            )
            updated_at = _ensure_utc(mutation.updated_at)
            if effective_now < updated_at + timedelta(seconds=wait_sec):
                skipped_backoff += 1
                continue

            api_key = await key_vault.resolve_key(session, mutation.tenant_key_hash)
            if api_key is None:
                mutation.attempts += 1
                mutation.status = MutationStatus.PENDING
                mutation.last_error = "TENANT_KEY_UNAVAILABLE"
                retried += 1
                continue

            shipment = await session.get(Shipment, mutation.shipment_id)
            if shipment is None:
                await _dead_letter_mutation(
                    session,
                    mutation=mutation,
                    reason="Missing shipment snapshot",
                    effective_now=effective_now,
                )
                dead_lettered += 1
                processed_ids.append(mutation.id)
                continue

            try:
                res = await tms_client.replay_single_mutation(
                    session,
                    api_key,
                    shipment,
                    mutation,
                    priority=Priority.LOW,
                )
                if res.reconciled:
                    reconciled += 1
                else:
                    confirmed += 1
                processed_ids.append(mutation.id)
                await _resolve_linked_conversation(
                    session,
                    mutation=mutation,
                    response_json=res.response_json,
                    effective_now=effective_now,
                )
            except TMSCircuitOpenError:
                circuit_open = True
                break
            except TMSError as exc:
                if not exc.retryable:
                    dead_lettered += 1
                    processed_ids.append(mutation.id)
                    if mutation.conversation_id is not None:
                        conv = (
                            await session.execute(
                                select(Conversation)
                                .where(Conversation.id == mutation.conversation_id)
                                .with_for_update()
                            )
                        ).scalar_one_or_none()
                        if conv is not None and not is_terminal_state(conv.fsm_state):
                            esc = escalate_to_human(conv.fsm_state)
                            conv.fsm_state = esc.next_state
                            conv.handler_mode = HandlerMode.HUMAN
                            conv.resolved_at = effective_now
                else:
                    retried += 1
                    processed_ids.append(mutation.id)
                    if mutation.attempts >= max(1, cfg.outbox_max_attempts):
                        await _dead_letter_mutation(
                            session,
                            mutation=mutation,
                            reason=f"Reached max attempts ({mutation.attempts}/{cfg.outbox_max_attempts})",
                            effective_now=effective_now,
                        )
                        dead_lettered += 1
                    if tms_client.circuit_breaker.is_open:
                        circuit_open = True
                        break

        await session.flush()
        return OutboxSweepResult(
            claimed=claimed,
            confirmed=confirmed,
            reconciled=reconciled,
            retried=retried,
            dead_lettered=dead_lettered,
            skipped_backoff=skipped_backoff,
            circuit_open=circuit_open,
            processed_mutation_ids=processed_ids,
        )

    if session.in_transaction():
        return await _impl()
    async with session.begin():
        return await _impl()


async def outbox_loop(
    session_factory: async_sessionmaker[AsyncSession],
    tms_client: TMSClient,
    key_vault: TenantKeyVault,
    settings: Settings,
    stop_event: asyncio.Event,
) -> None:
    """Periodic background outbox sweeper stopped cleanly via stop_event."""
    interval = max(1, int(settings.outbox_sweep_interval_seconds))
    while not stop_event.is_set():
        try:
            async with session_factory() as session:
                res = await run_outbox_sweep(
                    session,
                    tms_client=tms_client,
                    key_vault=key_vault,
                    settings=settings,
                    now_utc=datetime.now(UTC),
                )
                if res.confirmed or res.reconciled or res.dead_lettered or res.circuit_open:
                    logger.info(
                        "Outbox sweep processed",
                        extra={
                            "claimed": res.claimed,
                            "confirmed": res.confirmed,
                            "reconciled": res.reconciled,
                            "retried": res.retried,
                            "dead_lettered": res.dead_lettered,
                            "circuit_open": res.circuit_open,
                        },
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Outbox sweep iteration failed")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except TimeoutError:
            continue
