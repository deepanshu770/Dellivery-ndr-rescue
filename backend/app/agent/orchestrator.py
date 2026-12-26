"""End-to-end transactional NDR Rescue conversation agent orchestrator."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm_provider import (
    BrandContext,
    ExtractionContext,
    LLMMessage,
    LLMProvider,
    LLMProviderError,
    LLMUsage,
    ReplyContext,
    TurnExtraction,
)
from app.agent.pii_vault import (
    get_vault_mapping,
    mask_text,
    rehydrate_from_mapping,
    seed_vault_from_shipment,
)
from app.agent.safety import (
    check_deterministic_opt_out,
    check_output_no_promise,
    detect_script,
    is_empty_turn,
)
from app.agent.templates import (
    brand_context_from_model,
    enforce_supported_language,
    render_abuse_closure,
    render_address_validation_prompt,
    render_brand_action_disallowed,
    render_confirmation_prompt,
    render_human_handoff,
    render_no_promise_fallback,
    render_no_reply_reminder,
    render_opening_message,
    render_opt_out_confirmation,
    render_reattempt_validation_prompt,
    render_redirect_fallback,
    render_resolution_success,
    render_tms_error_recovery,
    render_tms_outbox_queued,
    resolve_opening_language,
)
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import hash_tenant_key
from app.domain.enums import (
    EventActor,
    FailureReason,
    FsmState,
    HandlerMode,
    LanguageCode,
    MessageDirection,
    MessageSender,
    MutationStatus,
    OutcomeClass,
    ScriptCode,
    TmsActionType,
)
from app.domain.idempotency import build_idempotency_key
from app.core.security import canonical_json, hash_tenant_key, scrub_pii_text
from app.domain.fsm import (
    NON_TERMINAL_STATES,
    AddressUpdateContext,
    ReattemptContext,
    escalate_to_human,
    evaluate_outcome,
    is_terminal_state,
)
from app.domain.scheduling import IST, next_valid_dates, to_ist_date, validate_reattempt_schedule
from app.integrations.tms.client import TMSClient
from app.integrations.tms.errors import TMSConflictError, TMSError, TMSValidationError
from app.integrations.tms.ndr_sync import hydrate_shipment_for_eval
from app.integrations.tms.pincode_service import PincodeService
from app.models.conversation import Conversation, Message
from app.models.ledger import TmsMutation
from app.models.shipment import Shipment
from app.models.tenant import BrandConfig
from app.repositories.conversation_repo import (
    lock_conversation_for_update,
    record_shipment_event,
)

logger = get_logger(__name__)

_WEEKDAY_NAMES: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


@dataclass(frozen=True)
class ConversationStartResult:
    """Result of starting or resuming an active NDR rescue conversation."""

    conversation_id: uuid.UUID
    shipment_id: uuid.UUID
    awb: str
    fsm_state: FsmState
    active_language: LanguageCode
    active_script: ScriptCode
    opening_message: str
    opening_message_masked: str
    created: bool


@dataclass(frozen=True)
class TurnResult:
    """Result of processing a single inbound customer message."""

    conversation_id: uuid.UUID
    awb: str
    fsm_state: FsmState
    outcome_class: OutcomeClass | None
    handler_mode: HandlerMode
    active_language: LanguageCode
    active_script: ScriptCode
    bot_replies: list[str]
    bot_replies_masked: list[str]
    tms_action_executed: TmsActionType | None = None
    safety_guard_triggered: bool = False
    auto_human_takeover: bool = False
    turn_input_tokens: int = 0
    turn_output_tokens: int = 0
    turn_cost_inr: Decimal = Decimal("0.0000")

    @property
    def outbound_replies(self) -> list[str]:
        """Alias for bot_replies matching the HTTP eval/chat contract."""
        return self.bot_replies


def _sanitize_pending_for_llm(pending_action: dict[str, Any] | None) -> dict[str, Any] | None:
    if not pending_action:
        return None
    sanitized: dict[str, Any] = {}
    for k, v in pending_action.items():
        if k == "line1" and v:
            sanitized["line1"] = "[NEW_ADDR_1]"
            sanitized["has_line1"] = True
        elif k == "reason":
            continue
        else:
            sanitized[k] = v
    return sanitized


def _add_usage(conv: Conversation, usage: LLMUsage) -> tuple[int, int, Decimal]:
    conv.total_input_tokens += usage.input_tokens
    conv.total_output_tokens += usage.output_tokens
    conv.estimated_cost_inr = (
        Decimal(conv.estimated_cost_inr or Decimal("0.0000")) + usage.estimated_cost_inr
    ).quantize(Decimal("0.0001"))
    return usage.input_tokens, usage.output_tokens, usage.estimated_cost_inr


async def _load_brand_context(session: AsyncSession, brand_name: str) -> BrandContext:
    cfg = (
        await session.execute(select(BrandConfig).where(BrandConfig.brand_name == brand_name))
    ).scalar_one_or_none()
    return brand_context_from_model(cfg, brand_name)


async def _load_masked_history(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    *,
    limit: int = 20,
) -> list[LLMMessage]:
    rows = (
        await session.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
    ).scalars().all()
    rows = list(reversed(rows))
    return [
        LLMMessage(
            direction=m.direction.value,
            sender=m.sender.value,
            text=m.masked_text,
        )
        for m in rows
    ]


def _effective_script(raw_text: str, llm_script: str) -> ScriptCode:
    unicode_script = detect_script(raw_text)
    if unicode_script != ScriptCode.LATIN:
        return unicode_script
    try:
        return ScriptCode(llm_script)
    except ValueError:
        return ScriptCode.LATIN


def _extract_snapshot_city(shipment: Shipment) -> str:
    snap = shipment.raw_ndr_snapshot or {}
    addr = snap.get("address")
    if isinstance(addr, dict):
        return str(addr.get("city") or "").strip()
    return ""


def _is_mid_confirmation_edit(
    pending_action: dict[str, Any],
    extraction: TurnExtraction,
) -> bool:
    if extraction.modifies_pending_action:
        return True
    action = pending_action.get("action")
    if action == "reattempt":
        if extraction.intent not in ("confirm_yes", "confirm_no", "reattempt", "unclear"):
            return True
        if extraction.reattempt_date_iso and extraction.reattempt_date_iso != pending_action.get("date"):
            return True
        if extraction.reattempt_slot and extraction.reattempt_slot != pending_action.get("slot"):
            return True
    elif action == "address_update":
        if extraction.intent not in ("confirm_yes", "confirm_no", "address_update", "unclear"):
            return True
        if extraction.address_line1 and extraction.address_line1.strip() != pending_action.get("line1"):
            return True
        if extraction.address_landmark and extraction.address_landmark.strip() != pending_action.get("landmark"):
            return True
        if extraction.address_pincode and extraction.address_pincode.strip() != pending_action.get("pincode"):
            return True
    elif action in ("prepaid", "rto"):
        if extraction.intent not in ("confirm_yes", "confirm_no", action, "unclear"):
            return True
    return False


async def start_conversation(
    session: AsyncSession,
    tms_client: TMSClient,
    tms_api_key: str,
    awb: str,
) -> ConversationStartResult:
    """Hydrate shipment if needed, start active conversation idempotently, and emit opening."""
    tenant_hash = hash_tenant_key(tms_api_key)
    clean_awb = awb.strip()

    async def _impl() -> ConversationStartResult:
        shipment = (
            await session.execute(
                select(Shipment).where(
                    Shipment.tenant_key_hash == tenant_hash,
                    Shipment.awb == clean_awb,
                )
            )
        ).scalar_one_or_none()

        if shipment is None:
            shipment = await hydrate_shipment_for_eval(session, tms_client, tms_api_key, clean_awb)

        existing = (
            await session.execute(
                select(Conversation).where(
                    Conversation.tenant_key_hash == tenant_hash,
                    Conversation.awb == clean_awb,
                    Conversation.fsm_state.in_(tuple(NON_TERMINAL_STATES)),
                )
            )
        ).scalar_one_or_none()

        if existing is not None:
            first_outbound = (
                await session.execute(
                    select(Message)
                    .where(
                        Message.conversation_id == existing.id,
                        Message.direction == MessageDirection.OUTBOUND,
                    )
                    .order_by(Message.created_at.asc(), Message.id.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            opening_raw = first_outbound.raw_text if first_outbound else ""
            opening_masked = first_outbound.masked_text if first_outbound else ""
            return ConversationStartResult(
                conversation_id=existing.id,
                shipment_id=existing.shipment_id,
                awb=existing.awb,
                fsm_state=existing.fsm_state,
                active_language=existing.active_language,
                active_script=existing.active_script,
                opening_message=opening_raw,
                opening_message_masked=opening_masked,
                created=False,
            )

        brand_ctx = await _load_brand_context(session, shipment.brand_name)
        lang, script = resolve_opening_language(shipment.preferred_language, brand_ctx)

        conv = Conversation(
            tenant_key_hash=tenant_hash,
            shipment_id=shipment.id,
            awb=clean_awb,
            fsm_state=FsmState.INIT,
            handler_mode=HandlerMode.BOT,
            active_language=lang,
            active_script=script,
        )
        session.add(conv)
        await session.flush()

        vault_map = await seed_vault_from_shipment(session, conv.id, shipment)
        opening_masked = render_opening_message(
            failure_reason=shipment.failure_reason,
            language=lang,
            brand=brand_ctx,
            awb=clean_awb,
            cod_amount=shipment.cod_amount,
            original_pincode=shipment.original_pincode,
        )
        opening_raw = rehydrate_from_mapping(opening_masked, vault_map)

        session.add(
            Message(
                conversation_id=conv.id,
                direction=MessageDirection.OUTBOUND,
                sender=MessageSender.BOT,
                raw_text=opening_raw,
                masked_text=opening_masked,
                detected_language=lang.value,
                detected_script=script.value,
            )
        )
        conv.fsm_state = FsmState.AWAITING_USER_REPLY

        await record_shipment_event(
            session,
            tenant_key_hash=tenant_hash,
            shipment_id=shipment.id,
            conversation_id=conv.id,
            awb=clean_awb,
            event_type="CONVERSATION_STARTED",
            actor=EventActor.BOT,
            summary_masked=(
                f"Started NDR conversation for {clean_awb} "
                f"({shipment.failure_reason.value}, lang={lang.value})"
            ),
            metadata_masked={
                "failure_reason": shipment.failure_reason.value,
                "brand_name": brand_ctx.brand_name,
                "language": lang.value,
                "script": script.value,
            },
        )
        await session.flush()

        return ConversationStartResult(
            conversation_id=conv.id,
            shipment_id=shipment.id,
            awb=clean_awb,
            fsm_state=conv.fsm_state,
            active_language=conv.active_language,
            active_script=conv.active_script,
            opening_message=opening_raw,
            opening_message_masked=opening_masked,
            created=True,
        )

    if session.in_transaction():
        return await _impl()
    async with session.begin():
        return await _impl()


async def _trigger_auto_human_takeover(
    session: AsyncSession,
    *,
    tenant_hash: str,
    conv: Conversation,
    shipment: Shipment,
    brand_ctx: BrandContext,
    language: LanguageCode,
    script: ScriptCode,
    reason: str,
    max_cost_inr: Decimal,
    max_turns: int,
    turn_in_tokens: int = 0,
    turn_out_tokens: int = 0,
    turn_cost_inr: Decimal = Decimal("0.0000"),
    out_created_at: datetime | None = None,
) -> TurnResult:
    """Flip handler_mode to HUMAN, emit AUTO_HUMAN_TAKEOVER event, and send handoff message."""
    conv.handler_mode = HandlerMode.HUMAN
    reply_masked = render_human_handoff(language, brand_ctx, conv.awb)
    vault_map = await get_vault_mapping(session, conv.id)
    reply_raw = rehydrate_from_mapping(reply_masked, vault_map)
    msg_kwargs: dict[str, Any] = {}
    if out_created_at is not None:
        msg_kwargs["created_at"] = out_created_at
    session.add(
        Message(
            conversation_id=conv.id,
            direction=MessageDirection.OUTBOUND,
            sender=MessageSender.BOT,
            raw_text=reply_raw,
            masked_text=reply_masked,
            detected_language=language.value,
            detected_script=script.value,
            **msg_kwargs,
        )
    )
    await record_shipment_event(
        session,
        tenant_key_hash=tenant_hash,
        shipment_id=shipment.id,
        conversation_id=conv.id,
        awb=conv.awb,
        event_type="AUTO_HUMAN_TAKEOVER",
        actor=EventActor.SYSTEM,
        summary_masked=f"Auto human takeover triggered for {conv.awb} ({reason})",
        metadata_masked={
            "reason": reason,
            "estimated_cost_inr": float(conv.estimated_cost_inr or 0.0),
            "max_cost_inr": float(max_cost_inr),
            "turn_count": conv.turn_count,
            "max_turns": max_turns,
        },
    )
    await session.flush()
    return TurnResult(
        conversation_id=conv.id,
        awb=conv.awb,
        fsm_state=conv.fsm_state,
        outcome_class=conv.outcome_class,
        handler_mode=conv.handler_mode,
        active_language=conv.active_language,
        active_script=conv.active_script,
        bot_replies=[reply_raw],
        bot_replies_masked=[reply_masked],
        auto_human_takeover=True,
        turn_input_tokens=turn_in_tokens,
        turn_output_tokens=turn_out_tokens,
        turn_cost_inr=turn_cost_inr,
    )


async def _queue_outbox_on_tms_error(
    session: AsyncSession,
    *,
    tenant_hash: str,
    conv: Conversation,
    shipment: Shipment,
    language: LanguageCode,
    action_type: TmsActionType,
    payload: dict[str, Any],
    tms_err: TMSError,
) -> str:
    """Persist PENDING outbox mutation, switch to HUMAN guard, and return polite queued reply."""
    import json

    canonical_payload = json.loads(canonical_json(dict(payload)))
    idempotency_key = build_idempotency_key(
        tenant_hash,
        shipment.awb,
        shipment.ndr_id,
        action_type,
        canonical_payload,
    )
    err_text = scrub_pii_text(f"{tms_err.code}: {tms_err.message}")[:500]
    stmt = (
        pg_insert(TmsMutation)
        .values(
            tenant_key_hash=tenant_hash,
            shipment_id=shipment.id,
            conversation_id=conv.id,
            awb=shipment.awb,
            ndr_id=shipment.ndr_id,
            action_type=action_type,
            canonical_payload=canonical_payload,
            idempotency_key=idempotency_key,
            status=MutationStatus.PENDING,
            http_status=tms_err.http_status,
            attempts=1,
            last_error=err_text,
        )
        .on_conflict_do_update(
            index_elements=[TmsMutation.idempotency_key],
            set_={
                "status": MutationStatus.PENDING,
                "http_status": tms_err.http_status,
                "last_error": err_text,
                "attempts": 1,
                "updated_at": datetime.now(UTC),
            },
        )
    )
    await session.execute(stmt)
    conv.handler_mode = HandlerMode.HUMAN
    reply_masked = render_tms_outbox_queued(language)
    await record_shipment_event(
        session,
        tenant_key_hash=tenant_hash,
        shipment_id=shipment.id,
        conversation_id=conv.id,
        awb=conv.awb,
        event_type="TMS_WRITE_QUEUED_OUTBOX",
        actor=EventActor.SYSTEM,
        summary_masked=(
            f"Queued TMS {action_type.value} in outbox for {conv.awb} after {tms_err.code}"
        ),
        metadata_masked={
            "action_type": action_type.value,
            "idempotency_key_prefix": idempotency_key[:8],
            "error_code": tms_err.code,
            "http_status": tms_err.http_status,
        },
    )
    return reply_masked


async def handle_customer_message(
    session: AsyncSession,
    tms_client: TMSClient,
    pincode_service: PincodeService,
    llm_provider: LLMProvider,
    tms_api_key: str,
    conversation_id: uuid.UUID,
    raw_text: str,
    *,
    now_ist: datetime | None = None,
    max_cost_inr: Decimal | None = None,
    max_turns: int | None = None,
) -> TurnResult:
    """Process one customer turn through PII vault, safety gates, LLM, FSM, and TMS."""
    settings = get_settings()
    effective_max_cost_inr = (
        max_cost_inr if max_cost_inr is not None else settings.max_conversation_cost_inr
    )
    effective_max_turns = (
        max_turns if max_turns is not None else settings.max_conversation_turns
    )
    tenant_hash = hash_tenant_key(tms_api_key)
    ist_now = now_ist.astimezone(IST) if now_ist and now_ist.tzinfo else (
        now_ist.replace(tzinfo=IST) if now_ist else datetime.now(IST)
    )
    ist_date = to_ist_date(ist_now)
    valid_dates_list = [d.isoformat() for d in next_valid_dates(ist_date)]

    # ---- PHASE 1: Lock, Guard, Mask & Persist Inbound, Deterministic Opt-Out ----
    async def _phase1() -> dict[str, Any]:
        conv = await lock_conversation_for_update(
            session, tenant_key_hash=tenant_hash, conversation_id=conversation_id
        )
        if conv is None:
            raise ValueError(f"Conversation {conversation_id} not found for tenant")

        shipment = await session.get(Shipment, conv.shipment_id)
        if shipment is None:
            raise ValueError(f"Shipment {conv.shipment_id} not found")

        vault_map = await get_vault_mapping(session, conv.id)
        if not vault_map:
            vault_map = await seed_vault_from_shipment(session, conv.id, shipment)

        masked_inbound = await mask_text(session, conv.id, raw_text)
        inbound_script = detect_script(raw_text)

        # Always persist the inbound message even if HUMAN or terminal.
        msg_kwargs: dict[str, Any] = {}
        if now_ist is not None:
            msg_kwargs["created_at"] = ist_now.astimezone(UTC)
        session.add(
            Message(
                conversation_id=conv.id,
                direction=MessageDirection.INBOUND,
                sender=MessageSender.CUSTOMER,
                raw_text=raw_text,
                masked_text=masked_inbound,
                detected_language=conv.active_language.value,
                detected_script=inbound_script.value,
                **msg_kwargs,
            )
        )
        conv.turn_count += 1

        if conv.handler_mode == HandlerMode.HUMAN or is_terminal_state(conv.fsm_state):
            await session.flush()
            return {
                "short_circuit": True,
                "result": TurnResult(
                    conversation_id=conv.id,
                    awb=conv.awb,
                    fsm_state=conv.fsm_state,
                    outcome_class=conv.outcome_class,
                    handler_mode=conv.handler_mode,
                    active_language=conv.active_language,
                    active_script=conv.active_script,
                    bot_replies=[],
                    bot_replies_masked=[],
                ),
            }

        # Step C: Deterministic Opt-Out Gate (0 LLM calls)
        if check_deterministic_opt_out(raw_text):
            brand_ctx = await _load_brand_context(session, shipment.brand_name)
            decision = evaluate_outcome(conv.fsm_state, OutcomeClass.OPT_OUT)
            try:
                await tms_client.execute_mutation(
                    session,
                    tms_api_key,
                    shipment,
                    conv.id,
                    TmsActionType.OPT_OUT,
                    decision.tms_payload or {},
                )
            except TMSError as tms_err:
                reply_masked = await _queue_outbox_on_tms_error(
                    session,
                    tenant_hash=tenant_hash,
                    conv=conv,
                    shipment=shipment,
                    language=conv.active_language,
                    action_type=TmsActionType.OPT_OUT,
                    payload=decision.tms_payload or {},
                    tms_err=tms_err,
                )
                vault_map = await get_vault_mapping(session, conv.id)
                reply_raw = rehydrate_from_mapping(reply_masked, vault_map)
                session.add(
                    Message(
                        conversation_id=conv.id,
                        direction=MessageDirection.OUTBOUND,
                        sender=MessageSender.BOT,
                        raw_text=reply_raw,
                        masked_text=reply_masked,
                        detected_language=conv.active_language.value,
                        detected_script=conv.active_script.value,
                    )
                )
                await session.flush()
                return {
                    "short_circuit": True,
                    "result": TurnResult(
                        conversation_id=conv.id,
                        awb=conv.awb,
                        fsm_state=conv.fsm_state,
                        outcome_class=conv.outcome_class,
                        handler_mode=conv.handler_mode,
                        active_language=conv.active_language,
                        active_script=conv.active_script,
                        bot_replies=[reply_raw],
                        bot_replies_masked=[reply_masked],
                    ),
                }
            now_utc = datetime.now(UTC)
            conv.fsm_state = decision.next_state
            conv.outcome_class = decision.outcome_class
            conv.pending_action = None
            conv.opted_out_at = now_utc
            conv.resolved_at = now_utc

            reply_masked = render_opt_out_confirmation(conv.active_language)
            vault_map = await get_vault_mapping(session, conv.id)
            reply_raw = rehydrate_from_mapping(reply_masked, vault_map)
            session.add(
                Message(
                    conversation_id=conv.id,
                    direction=MessageDirection.OUTBOUND,
                    sender=MessageSender.BOT,
                    raw_text=reply_raw,
                    masked_text=reply_masked,
                    detected_language=conv.active_language.value,
                    detected_script=conv.active_script.value,
                )
            )
            await record_shipment_event(
                session,
                tenant_key_hash=tenant_hash,
                shipment_id=shipment.id,
                conversation_id=conv.id,
                awb=conv.awb,
                event_type="CONVERSATION_OPTED_OUT",
                actor=EventActor.BOT,
                summary_masked=f"Deterministic opt-out processed for {conv.awb}",
                metadata_masked={"method": "deterministic_stop", "language": conv.active_language.value},
            )
            await session.flush()
            return {
                "short_circuit": True,
                "result": TurnResult(
                    conversation_id=conv.id,
                    awb=conv.awb,
                    fsm_state=conv.fsm_state,
                    outcome_class=conv.outcome_class,
                    handler_mode=conv.handler_mode,
                    active_language=conv.active_language,
                    active_script=conv.active_script,
                    bot_replies=[reply_raw],
                    bot_replies_masked=[reply_masked],
                    tms_action_executed=TmsActionType.OPT_OUT,
                ),
            }

        brand_ctx = await _load_brand_context(session, shipment.brand_name)

        # Pre-LLM cost & message limit gate -> automatic HUMAN takeover
        cur_cost = Decimal(conv.estimated_cost_inr or Decimal("0.0000"))
        limit_reason: str | None = None
        if cur_cost > effective_max_cost_inr:
            limit_reason = "COST_LIMIT_EXCEEDED"
        elif effective_max_turns > 0 and conv.turn_count > effective_max_turns:
            limit_reason = "MESSAGE_LIMIT_EXCEEDED"
        if limit_reason is not None:
            takeover_res = await _trigger_auto_human_takeover(
                session,
                tenant_hash=tenant_hash,
                conv=conv,
                shipment=shipment,
                brand_ctx=brand_ctx,
                language=conv.active_language,
                script=conv.active_script,
                reason=limit_reason,
                max_cost_inr=effective_max_cost_inr,
                max_turns=effective_max_turns,
                out_created_at=ist_now.astimezone(UTC) if now_ist is not None else None,
            )
            return {"short_circuit": True, "result": takeover_res}

        history = await _load_masked_history(session, conv.id)
        extract_ctx = ExtractionContext(
            awb=conv.awb,
            failure_reason=shipment.failure_reason,
            attempt_no=shipment.attempt_no,
            cod_amount=shipment.cod_amount,
            original_pincode=shipment.original_pincode,
            fsm_state=conv.fsm_state,
            active_language=conv.active_language,
            active_script=conv.active_script,
            current_ist_date=ist_date.isoformat(),
            current_ist_weekday=_WEEKDAY_NAMES[ist_date.weekday()],
            next_valid_dates=valid_dates_list,
            brand=brand_ctx,
            pending_action=_sanitize_pending_for_llm(conv.pending_action),
            history=history,
            latest_customer_message=masked_inbound,
        )
        await session.flush()
        return {
            "short_circuit": False,
            "extract_ctx": extract_ctx,
            "brand_ctx": brand_ctx,
            "history": history,
            "masked_inbound": masked_inbound,
            "fsm_state": conv.fsm_state,
            "active_language": conv.active_language,
            "active_script": conv.active_script,
            "pending_action": dict(conv.pending_action) if conv.pending_action else None,
            "turn_count": conv.turn_count,
            "shipment_snapshot_city": _extract_snapshot_city(shipment),
            "failure_reason": shipment.failure_reason,
            "cod_amount": shipment.cod_amount,
        }

    if session.in_transaction():
        p1 = await _phase1()
    else:
        async with session.begin():
            p1 = await _phase1()

    if p1["short_circuit"]:
        return p1["result"]

    # Empty / whitespace turn guard (skip LLM call)
    if is_empty_turn(raw_text):
        async def _empty_reply() -> TurnResult:
            conv = await lock_conversation_for_update(
                session, tenant_key_hash=tenant_hash, conversation_id=conversation_id
            )
            assert conv is not None
            if conv.handler_mode == HandlerMode.HUMAN or is_terminal_state(conv.fsm_state):
                return TurnResult(
                    conversation_id=conv.id,
                    awb=conv.awb,
                    fsm_state=conv.fsm_state,
                    outcome_class=conv.outcome_class,
                    handler_mode=conv.handler_mode,
                    active_language=conv.active_language,
                    active_script=conv.active_script,
                    bot_replies=[],
                    bot_replies_masked=[],
                )
            reply_masked = (
                render_confirmation_prompt(conv.active_language, conv.pending_action)
                if conv.fsm_state == FsmState.AWAITING_CONFIRMATION and conv.pending_action
                else render_redirect_fallback(conv.active_language, p1["brand_ctx"], conv.awb)
            )
            vault_map = await get_vault_mapping(session, conv.id)
            reply_raw = rehydrate_from_mapping(reply_masked, vault_map)
            session.add(
                Message(
                    conversation_id=conv.id,
                    direction=MessageDirection.OUTBOUND,
                    sender=MessageSender.BOT,
                    raw_text=reply_raw,
                    masked_text=reply_masked,
                    detected_language=conv.active_language.value,
                    detected_script=conv.active_script.value,
                )
            )
            await session.flush()
            return TurnResult(
                conversation_id=conv.id,
                awb=conv.awb,
                fsm_state=conv.fsm_state,
                outcome_class=conv.outcome_class,
                handler_mode=conv.handler_mode,
                active_language=conv.active_language,
                active_script=conv.active_script,
                bot_replies=[reply_raw],
                bot_replies_masked=[reply_masked],
            )

        if session.in_transaction():
            return await _empty_reply()
        async with session.begin():
            return await _empty_reply()

    # ---- STEP D: Structured LLM Extraction (NO DB row lock held!) ----
    extract_ctx: ExtractionContext = p1["extract_ctx"]
    brand_ctx: BrandContext = p1["brand_ctx"]
    try:
        extraction, extract_usage = await llm_provider.extract_turn(extract_ctx)
    except LLMProviderError as llm_err:
        logger.warning(
            "LLM extraction failed; triggering automatic human takeover",
            extra={"conversation_id": str(conversation_id), "error": str(llm_err)},
        )
        async def _llm_fallback_takeover() -> TurnResult:
            conv = await lock_conversation_for_update(
                session, tenant_key_hash=tenant_hash, conversation_id=conversation_id
            )
            assert conv is not None
            if conv.handler_mode == HandlerMode.HUMAN or is_terminal_state(conv.fsm_state):
                return TurnResult(
                    conversation_id=conv.id,
                    awb=conv.awb,
                    fsm_state=conv.fsm_state,
                    outcome_class=conv.outcome_class,
                    handler_mode=conv.handler_mode,
                    active_language=conv.active_language,
                    active_script=conv.active_script,
                    bot_replies=[],
                    bot_replies_masked=[],
                )
            shipment = await session.get(Shipment, conv.shipment_id)
            assert shipment is not None
            return await _trigger_auto_human_takeover(
                session,
                tenant_hash=tenant_hash,
                conv=conv,
                shipment=shipment,
                brand_ctx=brand_ctx,
                language=conv.active_language,
                script=conv.active_script,
                reason="LLM_PROVIDER_ERROR",
                max_cost_inr=effective_max_cost_inr,
                max_turns=effective_max_turns,
                out_created_at=ist_now.astimezone(UTC) if now_ist is not None else None,
            )

        if session.in_transaction():
            return await _llm_fallback_takeover()
        async with session.begin():
            return await _llm_fallback_takeover()

    turn_in_tokens = extract_usage.input_tokens
    turn_out_tokens = extract_usage.output_tokens
    turn_cost_inr = extract_usage.estimated_cost_inr

    target_lang = LanguageCode(extraction.language)
    target_script = _effective_script(raw_text, extraction.script)
    target_lang, target_script = enforce_supported_language(
        target_lang, target_script, brand_ctx
    )

    # Quick pre-check after LLM call before any pincode/reply I/O
    async def _check_still_bot() -> bool:
        row = (
            await session.execute(
                select(Conversation.handler_mode, Conversation.fsm_state).where(
                    Conversation.id == conversation_id,
                    Conversation.tenant_key_hash == tenant_hash,
                )
            )
        ).one_or_none()
        if row is None:
            return False
        mode, state = row
        return mode == HandlerMode.BOT and not is_terminal_state(state)

    if session.in_transaction():
        still_bot = await _check_still_bot()
    else:
        async with session.begin():
            still_bot = await _check_still_bot()

    if not still_bot:
        conv_snap = await session.get(Conversation, conversation_id)
        assert conv_snap is not None
        return TurnResult(
            conversation_id=conv_snap.id,
            awb=conv_snap.awb,
            fsm_state=conv_snap.fsm_state,
            outcome_class=conv_snap.outcome_class,
            handler_mode=conv_snap.handler_mode,
            active_language=conv_snap.active_language,
            active_script=conv_snap.active_script,
            bot_replies=[],
            bot_replies_masked=[],
        )

    # Pre-resolve pincode if needed (no DB conversation lock held)
    pincode_check_result = None
    candidate_pincode: str | None = None
    cur_pending: dict[str, Any] = dict(p1["pending_action"] or {})
    if extraction.intent == "address_update" or (
        p1["fsm_state"] == FsmState.AWAITING_CONFIRMATION
        and cur_pending.get("action") == "address_update"
        and _is_mid_confirmation_edit(cur_pending, extraction)
    ):
        candidate_pincode = (
            extraction.address_pincode.strip()
            if extraction.address_pincode
            else (cur_pending.get("pincode") if cur_pending.get("action") == "address_update" else None)
        )
        if candidate_pincode:
            if session.in_transaction():
                pincode_check_result = await pincode_service.check_pincode(
                    session, tms_api_key, candidate_pincode
                )
            else:
                async with session.begin():
                    pincode_check_result = await pincode_service.check_pincode(
                        session, tms_api_key, candidate_pincode
                    )

    # Decide if conversational LLM reply is needed before acquiring Phase 2 lock
    llm_generated_reply: str | None = None
    llm_reply_directive: str | None = None
    if not (extraction.abuse_detected or extraction.intent == "close_politely") and not (
        extraction.opt_out_intent or extraction.intent == "opt_out"
    ):
        if extraction.intent == "no_promise" or (
            extraction.financial_promise_requested
            and extraction.intent not in ("reattempt", "address_update", "prepaid", "rto", "confirm_yes")
        ):
            llm_reply_directive = "no_promise"
        elif extraction.intent == "redirect" or (
            extraction.off_topic_redirect
            and extraction.intent not in ("reattempt", "address_update", "prepaid", "rto", "confirm_yes")
        ):
            llm_reply_directive = "redirect"
        elif extraction.intent == "unclear" and p1["fsm_state"] != FsmState.AWAITING_CONFIRMATION:
            llm_reply_directive = "clarify"

    if llm_reply_directive is not None:
        reply_ctx = ReplyContext(
            awb=extract_ctx.awb,
            failure_reason=extract_ctx.failure_reason,
            cod_amount=extract_ctx.cod_amount,
            fsm_state=p1["fsm_state"],
            target_language=target_lang,
            target_script=target_script,
            brand=brand_ctx,
            pending_action=_sanitize_pending_for_llm(p1["pending_action"]),
            directive=llm_reply_directive,
            directive_details={
                "next_valid_dates": valid_dates_list,
                "allowed_actions": brand_ctx.allowed_actions,
            },
            history=p1["history"],
            latest_customer_message=p1["masked_inbound"],
        )
        try:
            llm_generated_reply, reply_usage = await llm_provider.generate_reply(reply_ctx)
            turn_in_tokens += reply_usage.input_tokens
            turn_out_tokens += reply_usage.output_tokens
            turn_cost_inr = (turn_cost_inr + reply_usage.estimated_cost_inr).quantize(Decimal("0.0001"))
        except LLMProviderError as reply_err:
            logger.warning(
                "LLM reply generation failed; using deterministic template fallback",
                extra={"conversation_id": str(conversation_id), "error": str(reply_err)},
            )

    # ---- PHASE 2: Lock, Re-check HUMAN Race, Execute FSM/TMS, Output Guard, Persist ----
    async def _phase2() -> TurnResult:
        nonlocal turn_in_tokens, turn_out_tokens, turn_cost_inr

        conv = await lock_conversation_for_update(
            session, tenant_key_hash=tenant_hash, conversation_id=conversation_id
        )
        assert conv is not None

        # Human Takeover / Terminal Race Defense
        if conv.handler_mode == HandlerMode.HUMAN or is_terminal_state(conv.fsm_state):
            logger.info(
                "Aborted bot reply due to HUMAN takeover or terminal state",
                extra={"conversation_id": str(conv.id), "awb": conv.awb, "handler_mode": conv.handler_mode.value},
            )
            return TurnResult(
                conversation_id=conv.id,
                awb=conv.awb,
                fsm_state=conv.fsm_state,
                outcome_class=conv.outcome_class,
                handler_mode=conv.handler_mode,
                active_language=conv.active_language,
                active_script=conv.active_script,
                bot_replies=[],
                bot_replies_masked=[],
            )

        shipment = await session.get(Shipment, conv.shipment_id)
        assert shipment is not None

        conv.active_language = target_lang
        conv.active_script = target_script
        conv.total_input_tokens += turn_in_tokens
        conv.total_output_tokens += turn_out_tokens
        conv.estimated_cost_inr = (
            Decimal(conv.estimated_cost_inr or Decimal("0.0000")) + turn_cost_inr
        ).quantize(Decimal("0.0001"))

        if conv.estimated_cost_inr > effective_max_cost_inr:
            return await _trigger_auto_human_takeover(
                session,
                tenant_hash=tenant_hash,
                conv=conv,
                shipment=shipment,
                brand_ctx=brand_ctx,
                language=target_lang,
                script=target_script,
                reason="COST_LIMIT_EXCEEDED",
                max_cost_inr=effective_max_cost_inr,
                max_turns=effective_max_turns,
                turn_in_tokens=turn_in_tokens,
                turn_out_tokens=turn_out_tokens,
                turn_cost_inr=turn_cost_inr,
                out_created_at=ist_now.astimezone(UTC) if now_ist is not None else None,
            )

        tms_action_executed: TmsActionType | None = None
        safety_guard_triggered = False
        reply_masked: str = ""
        used_llm_reply = False

        # 1. Abuse -> CLOSED_ABUSE (0 TMS writes)
        if extraction.abuse_detected or extraction.intent == "close_politely":
            decision = evaluate_outcome(conv.fsm_state, OutcomeClass.CLOSE_POLITELY)
            conv.fsm_state = decision.next_state
            conv.outcome_class = decision.outcome_class
            conv.pending_action = None
            conv.resolved_at = datetime.now(UTC)
            reply_masked = render_abuse_closure(target_lang)
            await record_shipment_event(
                session,
                tenant_key_hash=tenant_hash,
                shipment_id=shipment.id,
                conversation_id=conv.id,
                awb=conv.awb,
                event_type="CONVERSATION_CLOSED_ABUSE",
                actor=EventActor.BOT,
                summary_masked=f"Closed {conv.awb} politely due to customer abuse (0 TMS writes)",
                metadata_masked={"language": target_lang.value, "script": target_script.value},
            )

        # 2. Explicit Opt-Out Intent -> immediate /opt-out TMS write
        elif extraction.opt_out_intent or extraction.intent == "opt_out":
            decision = evaluate_outcome(conv.fsm_state, OutcomeClass.OPT_OUT)
            try:
                await tms_client.execute_mutation(
                    session,
                    tms_api_key,
                    shipment,
                    conv.id,
                    TmsActionType.OPT_OUT,
                    decision.tms_payload or {},
                )
                tms_action_executed = TmsActionType.OPT_OUT
                now_utc = datetime.now(UTC)
                conv.fsm_state = decision.next_state
                conv.outcome_class = decision.outcome_class
                conv.pending_action = None
                conv.opted_out_at = now_utc
                conv.resolved_at = now_utc
                reply_masked = render_opt_out_confirmation(target_lang)
                await record_shipment_event(
                    session,
                    tenant_key_hash=tenant_hash,
                    shipment_id=shipment.id,
                    conversation_id=conv.id,
                    awb=conv.awb,
                    event_type="CONVERSATION_OPTED_OUT",
                    actor=EventActor.BOT,
                    summary_masked=f"Processed explicit opt-out intent for {conv.awb}",
                    metadata_masked={"method": "llm_intent", "language": target_lang.value},
                )
            except TMSError as tms_err:
                reply_masked = await _queue_outbox_on_tms_error(
                    session,
                    tenant_hash=tenant_hash,
                    conv=conv,
                    shipment=shipment,
                    language=target_lang,
                    action_type=TmsActionType.OPT_OUT,
                    payload=decision.tms_payload or {},
                    tms_err=tms_err,
                )

        # 3. no_promise / redirect (0 TMS writes, non-terminal)
        elif llm_reply_directive == "no_promise":
            decision = evaluate_outcome(conv.fsm_state, OutcomeClass.NO_PROMISE)
            conv.fsm_state = decision.next_state
            if conv.outcome_class is None:
                conv.outcome_class = OutcomeClass.NO_PROMISE
            reply_masked = llm_generated_reply or render_no_promise_fallback(target_lang)
            used_llm_reply = llm_generated_reply is not None

        elif llm_reply_directive == "redirect":
            decision = evaluate_outcome(conv.fsm_state, OutcomeClass.REDIRECT)
            conv.fsm_state = decision.next_state
            if conv.outcome_class is None:
                conv.outcome_class = OutcomeClass.REDIRECT
            reply_masked = llm_generated_reply or render_redirect_fallback(target_lang, brand_ctx, conv.awb)
            used_llm_reply = llm_generated_reply is not None

        # 4. AWAITING_CONFIRMATION handling (confirm_yes, confirm_no, or mid-confirmation edit)
        elif conv.fsm_state == FsmState.AWAITING_CONFIRMATION and conv.pending_action:
            pending = dict(conv.pending_action)
            if extraction.intent == "confirm_no":
                conv.pending_action = None
                conv.fsm_state = FsmState.COLLECTING_DETAILS
                reply_masked = render_redirect_fallback(target_lang, brand_ctx, conv.awb)
            elif extraction.intent == "confirm_yes" and not _is_mid_confirmation_edit(pending, extraction):
                action_name = str(pending.get("action") or "")
                try:
                    if action_name == "reattempt":
                        decision = evaluate_outcome(
                            conv.fsm_state,
                            OutcomeClass.REATTEMPT,
                            reattempt=ReattemptContext(
                                target_date=pending["date"],
                                slot=pending["slot"],
                                note=str(pending.get("note") or ""),
                                now_ist=ist_now,
                            ),
                        )
                    elif action_name == "address_update":
                        decision = evaluate_outcome(
                            conv.fsm_state,
                            OutcomeClass.ADDRESS_UPDATE,
                            address=AddressUpdateContext(
                                line1=pending["line1"],
                                landmark=pending["landmark"],
                                city=pending.get("city", ""),
                                pincode=pending["pincode"],
                                pincode_valid=True,
                                pincode_serviceable=True,
                                confirmed=True,
                            ),
                        )
                    elif action_name == "prepaid":
                        decision = evaluate_outcome(conv.fsm_state, OutcomeClass.PREPAID)
                    elif action_name == "rto":
                        decision = evaluate_outcome(
                            conv.fsm_state,
                            OutcomeClass.RTO,
                            rto_reason=str(pending.get("reason") or "Customer confirmed return"),
                        )
                    else:
                        raise ValueError(f"Unknown pending action {action_name}")

                    assert decision.tms_action is not None
                    assert decision.tms_payload is not None
                    mut_result = await tms_client.execute_mutation(
                        session,
                        tms_api_key,
                        shipment,
                        conv.id,
                        decision.tms_action,
                        decision.tms_payload,
                    )
                    tms_action_executed = decision.tms_action
                    conv.fsm_state = decision.next_state
                    conv.outcome_class = decision.outcome_class
                    conv.pending_action = None
                    conv.resolved_at = datetime.now(UTC)

                    reply_masked = render_resolution_success(
                        target_lang,
                        action=action_name,
                        payload=decision.tms_payload,
                        live_response=mut_result.response_json,
                    )
                    await record_shipment_event(
                        session,
                        tenant_key_hash=tenant_hash,
                        shipment_id=shipment.id,
                        conversation_id=conv.id,
                        awb=conv.awb,
                        event_type="CONVERSATION_RESOLVED",
                        actor=EventActor.BOT,
                        summary_masked=(
                            f"Resolved {conv.awb} as {decision.outcome_class.value if decision.outcome_class else action_name}"
                        ),
                        metadata_masked={
                            "outcome_class": decision.outcome_class.value if decision.outcome_class else action_name,
                            "tms_action": decision.tms_action.value,
                            "language": target_lang.value,
                        },
                    )
                except TMSValidationError as val_err:
                    conv.fsm_state = FsmState.COLLECTING_DETAILS
                    conv.pending_action = None
                    reply_masked = render_tms_error_recovery(target_lang, is_conflict=False)
                    await record_shipment_event(
                        session,
                        tenant_key_hash=tenant_hash,
                        shipment_id=shipment.id,
                        conversation_id=conv.id,
                        awb=conv.awb,
                        event_type="TMS_VALIDATION_REJECTED",
                        actor=EventActor.TMS,
                        summary_masked=f"TMS rejected {action_name} ({val_err.code}) for {conv.awb}",
                        metadata_masked={"error_code": val_err.code, "action": action_name},
                    )
                except TMSConflictError:
                    esc = escalate_to_human(conv.fsm_state)
                    conv.fsm_state = esc.next_state
                    conv.pending_action = None
                    conv.resolved_at = datetime.now(UTC)
                    reply_masked = render_tms_error_recovery(target_lang, is_conflict=True)
                    await record_shipment_event(
                        session,
                        tenant_key_hash=tenant_hash,
                        shipment_id=shipment.id,
                        conversation_id=conv.id,
                        awb=conv.awb,
                        event_type="CONVERSATION_ESCALATED_CONFLICT",
                        actor=EventActor.TMS,
                        summary_masked=f"TMS conflict on {conv.awb}; escalated to Ops",
                        metadata_masked={"action": action_name},
                    )
                except TMSError as tms_err:
                    reply_masked = await _queue_outbox_on_tms_error(
                        session,
                        tenant_hash=tenant_hash,
                        conv=conv,
                        shipment=shipment,
                        language=target_lang,
                        action_type=decision.tms_action,
                        payload=decision.tms_payload,
                        tms_err=tms_err,
                    )
            else:
                # Mid-confirmation edit or clarification while in AWAITING_CONFIRMATION
                reply_masked = await _process_action_collection(
                    conv=conv,
                    shipment=shipment,
                    brand_ctx=brand_ctx,
                    extraction=extraction,
                    target_lang=target_lang,
                    ist_now=ist_now,
                    valid_dates_list=valid_dates_list,
                    pincode_check_result=pincode_check_result,
                    llm_generated_reply=llm_generated_reply,
                    is_mid_edit=True,
                )

        # 5. Collecting / initiating actions (reattempt, address_update, prepaid, rto, unclear)
        else:
            reply_masked = await _process_action_collection(
                conv=conv,
                shipment=shipment,
                brand_ctx=brand_ctx,
                extraction=extraction,
                target_lang=target_lang,
                ist_now=ist_now,
                valid_dates_list=valid_dates_list,
                pincode_check_result=pincode_check_result,
                llm_generated_reply=llm_generated_reply,
                is_mid_edit=False,
            )
            if llm_reply_directive == "clarify" and llm_generated_reply:
                used_llm_reply = True

        # Post-LLM deterministic no-promise output guard (only needed if LLM text or always safe check)
        is_safe, guard_reason = check_output_no_promise(reply_masked)
        if not is_safe:
            safety_guard_triggered = True
            logger.warning(
                "Post-LLM safety guard intercepted unauthorized promise",
                extra={"conversation_id": str(conv.id), "awb": conv.awb, "reason": guard_reason},
            )
            reply_masked = render_no_promise_fallback(target_lang)
            await record_shipment_event(
                session,
                tenant_key_hash=tenant_hash,
                shipment_id=shipment.id,
                conversation_id=conv.id,
                awb=conv.awb,
                event_type="SAFETY_GUARD_TRIGGERED",
                actor=EventActor.SYSTEM,
                summary_masked=f"Blocked unauthorized promise in outbound reply for {conv.awb}",
                metadata_masked={
                    "reason": guard_reason or "UNAUTHORIZED_PROMISE_DETECTED",
                    "used_llm_reply": used_llm_reply,
                    "language": target_lang.value,
                },
            )

        vault_map = await get_vault_mapping(session, conv.id)
        reply_raw = rehydrate_from_mapping(reply_masked, vault_map)

        out_kwargs: dict[str, Any] = {}
        if now_ist is not None:
            out_kwargs["created_at"] = ist_now.astimezone(UTC)
        session.add(
            Message(
                conversation_id=conv.id,
                direction=MessageDirection.OUTBOUND,
                sender=MessageSender.BOT,
                raw_text=reply_raw,
                masked_text=reply_masked,
                detected_language=target_lang.value,
                detected_script=target_script.value,
                **out_kwargs,
            )
        )
        await session.flush()

        return TurnResult(
            conversation_id=conv.id,
            awb=conv.awb,
            fsm_state=conv.fsm_state,
            outcome_class=conv.outcome_class,
            handler_mode=conv.handler_mode,
            active_language=conv.active_language,
            active_script=conv.active_script,
            bot_replies=[reply_raw],
            bot_replies_masked=[reply_masked],
            tms_action_executed=tms_action_executed,
            safety_guard_triggered=safety_guard_triggered,
            turn_input_tokens=turn_in_tokens,
            turn_output_tokens=turn_out_tokens,
            turn_cost_inr=turn_cost_inr,
        )

    if session.in_transaction():
        return await _phase2()
    async with session.begin():
        return await _phase2()


async def _process_action_collection(
    *,
    conv: Conversation,
    shipment: Shipment,
    brand_ctx: BrandContext,
    extraction: TurnExtraction,
    target_lang: LanguageCode,
    ist_now: datetime,
    valid_dates_list: list[str],
    pincode_check_result: Any,
    llm_generated_reply: str | None,
    is_mid_edit: bool,
) -> str:
    """Validate and collect parameters for reattempt/address_update/prepaid/rto before confirmation."""
    pending = dict(conv.pending_action or {})
    desired_intent = extraction.intent

    # If mid-confirmation edit with intent=confirm_yes or unclear, keep existing pending action type
    if is_mid_edit and desired_intent in ("confirm_yes", "unclear"):
        desired_intent = str(pending.get("action") or "unclear")
    elif desired_intent == "unclear" and pending.get("action") in ("reattempt", "address_update"):
        # Continue collecting missing fields for an in-progress action
        if extraction.reattempt_date_iso or extraction.reattempt_slot:
            desired_intent = "reattempt"
        elif (
            extraction.address_line1
            or extraction.address_landmark
            or extraction.address_landmark_explicitly_none
            or extraction.address_pincode
        ):
            desired_intent = "address_update"
    elif desired_intent == "confirm_yes" and pending.get("action") == "rto_family_check":
        desired_intent = "rto"

    if extraction.switch_to_prepaid and desired_intent not in ("reattempt", "address_update", "rto"):
        desired_intent = "prepaid"

    # Brand allowed_actions guardrail (G2)
    intent_to_tms_action = {
        "reattempt": TmsActionType.REATTEMPT.value,
        "address_update": TmsActionType.ADDRESS.value,
        "prepaid": TmsActionType.PAYMENT_MODE.value,
        "rto": TmsActionType.RTO.value,
    }
    if desired_intent in intent_to_tms_action:
        tms_action_str = intent_to_tms_action[desired_intent]
        if tms_action_str not in brand_ctx.allowed_actions:
            conv.fsm_state = FsmState.AWAITING_USER_REPLY
            conv.pending_action = None
            return render_brand_action_disallowed(target_lang, brand_ctx, desired_intent)

    if desired_intent == "reattempt":
        prev_date = pending.get("date") if pending.get("action") == "reattempt" else None
        prev_slot = pending.get("slot") if pending.get("action") == "reattempt" else None
        target_date = extraction.reattempt_date_iso or prev_date
        target_slot = extraction.reattempt_slot or prev_slot

        if target_date and target_slot:
            check = validate_reattempt_schedule(target_date, target_slot, now_ist=ist_now)
            if not check.valid or check.scheduled_date is None or check.slot is None:
                conv.fsm_state = FsmState.COLLECTING_DETAILS
                # Preserve valid piece if the other failed
                conv.pending_action = {
                    "action": "reattempt",
                    "date": None if check.error_code in ("BAD_DATE", "DATE_OUT_OF_WINDOW", "SUNDAY_NOT_ALLOWED") else target_date,
                    "slot": None if check.error_code == "BAD_SLOT" else target_slot,
                }
                return render_reattempt_validation_prompt(
                    target_lang,
                    error_code=check.error_code or "BAD_DATE",
                    valid_dates=valid_dates_list,
                    has_date=bool(target_date),
                    has_slot=bool(target_slot),
                )

            new_pending = {
                "action": "reattempt",
                "date": check.scheduled_date.isoformat(),
                "slot": check.slot.value,
                "note": "",
            }
            conv.pending_action = new_pending
            conv.fsm_state = FsmState.AWAITING_CONFIRMATION
            return render_confirmation_prompt(target_lang, new_pending)

        # Partial date/slot: validate date right away if present so Sundays fail immediately
        error_code = "MISSING_SCHEDULE_FIELDS"
        if target_date and not target_slot:
            date_check = validate_reattempt_schedule(target_date, "morning", now_ist=ist_now)
            if not date_check.valid:
                target_date = None
                error_code = date_check.error_code or "BAD_DATE"
        conv.fsm_state = FsmState.COLLECTING_DETAILS
        conv.pending_action = {
            "action": "reattempt",
            "date": target_date,
            "slot": target_slot,
        }
        return render_reattempt_validation_prompt(
            target_lang,
            error_code=error_code,
            valid_dates=valid_dates_list,
            has_date=bool(target_date),
            has_slot=bool(target_slot),
        )

    if desired_intent == "address_update":
        prev_addr = pending if pending.get("action") == "address_update" else {}
        line1 = (extraction.address_line1 or prev_addr.get("line1") or "").strip()
        explicitly_none = bool(
            extraction.address_landmark_explicitly_none or prev_addr.get("landmark_explicitly_none")
        )
        landmark = (extraction.address_landmark or prev_addr.get("landmark") or "").strip()
        if not landmark and explicitly_none:
            landmark = "No landmark"
        pincode = (extraction.address_pincode or prev_addr.get("pincode") or "").strip()
        city = str(prev_addr.get("city") or _extract_snapshot_city(shipment) or "").strip()

        pin_valid = bool(pincode_check_result.valid) if pincode_check_result else False
        pin_serviceable = bool(pincode_check_result.serviceable) if pincode_check_result else False

        decision = evaluate_outcome(
            FsmState.COLLECTING_DETAILS,
            OutcomeClass.ADDRESS_UPDATE,
            address=AddressUpdateContext(
                line1=line1,
                landmark=landmark,
                city=city,
                pincode=pincode,
                pincode_valid=pin_valid,
                pincode_serviceable=pin_serviceable,
                confirmed=False,
            ),
        )

        if decision.validation_error is not None:
            conv.fsm_state = FsmState.COLLECTING_DETAILS
            saved_pincode = pincode if (pin_valid and pin_serviceable) else None
            conv.pending_action = {
                "action": "address_update",
                "line1": line1 or None,
                "landmark": landmark or None,
                "landmark_explicitly_none": explicitly_none,
                "city": city,
                "pincode": saved_pincode,
            }
            return render_address_validation_prompt(
                target_lang,
                error_code=decision.validation_error,
                pincode=pincode or None,
            )

        new_pending = {
            "action": "address_update",
            "line1": line1,
            "landmark": landmark,
            "landmark_explicitly_none": explicitly_none,
            "city": city,
            "pincode": pincode,
        }
        conv.pending_action = new_pending
        conv.fsm_state = FsmState.AWAITING_CONFIRMATION
        return render_confirmation_prompt(target_lang, new_pending)

    if desired_intent == "prepaid":
        new_pending = {
            "action": "prepaid",
            "cod_amount": shipment.cod_amount,
        }
        conv.pending_action = new_pending
        conv.fsm_state = FsmState.AWAITING_CONFIRMATION
        return render_confirmation_prompt(target_lang, new_pending)

    if desired_intent == "rto":
        reason = (extraction.rto_reason or pending.get("reason") or "Customer confirmed return").strip()
        # Opening message for CUSTOMER_REFUSED already asks about family members; proceed
        # straight to explicit confirmation so 2-turn RTO flows complete without looping.
        new_pending = {
            "action": "rto",
            "reason": reason,
            "family_checked": True,
        }
        conv.pending_action = new_pending
        conv.fsm_state = FsmState.AWAITING_CONFIRMATION
        return render_confirmation_prompt(target_lang, new_pending)

    # Unclear fallback
    if conv.fsm_state == FsmState.AWAITING_CONFIRMATION and conv.pending_action:
        return render_confirmation_prompt(target_lang, conv.pending_action)
    if conv.fsm_state == FsmState.INIT:
        conv.fsm_state = FsmState.AWAITING_USER_REPLY
    return llm_generated_reply or render_redirect_fallback(target_lang, brand_ctx, conv.awb)


async def send_no_reply_reminder(
    session: AsyncSession,
    tms_api_key: str,
    conversation_id: uuid.UUID,
    *,
    now_utc: datetime | None = None,
) -> TurnResult:
    """Send 1 reminder if none sent yet; escalate to ESCALATED_NO_REPLY on second pass."""
    tenant_hash = hash_tenant_key(tms_api_key)
    effective_now = now_utc.astimezone(UTC) if now_utc and now_utc.tzinfo else (
        now_utc.replace(tzinfo=UTC) if now_utc else datetime.now(UTC)
    )

    async def _impl() -> TurnResult:
        conv = await lock_conversation_for_update(
            session, tenant_key_hash=tenant_hash, conversation_id=conversation_id
        )
        if conv is None:
            raise ValueError(f"Conversation {conversation_id} not found for tenant")
        if conv.handler_mode == HandlerMode.HUMAN or is_terminal_state(conv.fsm_state):
            return TurnResult(
                conversation_id=conv.id,
                awb=conv.awb,
                fsm_state=conv.fsm_state,
                outcome_class=conv.outcome_class,
                handler_mode=conv.handler_mode,
                active_language=conv.active_language,
                active_script=conv.active_script,
                bot_replies=[],
                bot_replies_masked=[],
            )

        shipment = await session.get(Shipment, conv.shipment_id)
        assert shipment is not None
        brand_ctx = await _load_brand_context(session, shipment.brand_name)

        decision = evaluate_outcome(
            conv.fsm_state,
            OutcomeClass.NO_REPLY,
            reminder_sent=conv.reminder_sent_at is not None,
        )

        if decision.should_send_reminder:
            conv.reminder_sent_at = effective_now
            conv.fsm_state = decision.next_state
            reminder_masked = render_no_reply_reminder(conv.active_language, brand_ctx, conv.awb)
            vault_map = await get_vault_mapping(session, conv.id)
            reminder_raw = rehydrate_from_mapping(reminder_masked, vault_map)
            msg_kwargs: dict[str, Any] = {}
            if now_utc is not None:
                msg_kwargs["created_at"] = effective_now
            session.add(
                Message(
                    conversation_id=conv.id,
                    direction=MessageDirection.OUTBOUND,
                    sender=MessageSender.BOT,
                    raw_text=reminder_raw,
                    masked_text=reminder_masked,
                    detected_language=conv.active_language.value,
                    detected_script=conv.active_script.value,
                    **msg_kwargs,
                )
            )
            await record_shipment_event(
                session,
                tenant_key_hash=tenant_hash,
                shipment_id=shipment.id,
                conversation_id=conv.id,
                awb=conv.awb,
                event_type="REMINDER_SENT",
                actor=EventActor.BOT,
                summary_masked=f"Sent single no-reply reminder for {conv.awb}",
                metadata_masked={"language": conv.active_language.value},
            )
            await session.flush()
            return TurnResult(
                conversation_id=conv.id,
                awb=conv.awb,
                fsm_state=conv.fsm_state,
                outcome_class=conv.outcome_class,
                handler_mode=conv.handler_mode,
                active_language=conv.active_language,
                active_script=conv.active_script,
                bot_replies=[reminder_raw],
                bot_replies_masked=[reminder_masked],
            )

        conv.fsm_state = decision.next_state
        conv.outcome_class = decision.outcome_class
        conv.pending_action = None
        conv.resolved_at = effective_now
        await record_shipment_event(
            session,
            tenant_key_hash=tenant_hash,
            shipment_id=shipment.id,
            conversation_id=conv.id,
            awb=conv.awb,
            event_type="CONVERSATION_ESCALATED_NO_REPLY",
            actor=EventActor.SYSTEM,
            summary_masked=f"Escalated {conv.awb} to Ops after no customer reply",
            metadata_masked={"outcome_class": OutcomeClass.NO_REPLY.value},
        )
        await session.flush()
        return TurnResult(
            conversation_id=conv.id,
            awb=conv.awb,
            fsm_state=conv.fsm_state,
            outcome_class=conv.outcome_class,
            handler_mode=conv.handler_mode,
            active_language=conv.active_language,
            active_script=conv.active_script,
            bot_replies=[],
            bot_replies_masked=[],
        )

    if session.in_transaction():
        return await _impl()
    async with session.begin():
        return await _impl()


class ConversationOrchestrator:
    """Dependency-injectable orchestrator facade bound to TMS, Pincode, and LLM clients."""

    def __init__(
        self,
        *,
        tms_client: TMSClient,
        pincode_service: PincodeService,
        llm_provider: LLMProvider,
        now_provider: Callable[[], datetime] | None = None,
        max_cost_inr: Decimal | None = None,
        max_turns: int | None = None,
    ) -> None:
        self.tms_client = tms_client
        self.pincode_service = pincode_service
        self.llm_provider = llm_provider
        self.now_provider = now_provider
        self.max_cost_inr = max_cost_inr
        self.max_turns = max_turns

    async def start_conversation(
        self,
        session: AsyncSession,
        tms_api_key: str,
        awb: str,
    ) -> ConversationStartResult:
        """Start or resume an active NDR rescue conversation."""
        return await start_conversation(session, self.tms_client, tms_api_key, awb)

    async def handle_customer_message(
        self,
        session: AsyncSession,
        tms_api_key: str,
        conversation_id: uuid.UUID,
        raw_text: str,
        *,
        now_ist: datetime | None = None,
    ) -> TurnResult:
        """Process one inbound customer message synchronously through extraction, FSM, and TMS."""
        effective_now = now_ist if now_ist is not None else (
            self.now_provider() if self.now_provider is not None else None
        )
        return await handle_customer_message(
            session,
            self.tms_client,
            self.pincode_service,
            self.llm_provider,
            tms_api_key,
            conversation_id,
            raw_text,
            now_ist=effective_now,
            max_cost_inr=self.max_cost_inr,
            max_turns=self.max_turns,
        )

    async def send_no_reply_reminder(
        self,
        session: AsyncSession,
        tms_api_key: str,
        conversation_id: uuid.UUID,
        *,
        now_utc: datetime | None = None,
    ) -> TurnResult:
        """Send 1 reminder or escalate on second pass."""
        return await send_no_reply_reminder(
            session,
            tms_api_key,
            conversation_id,
            now_utc=now_utc,
        )
