"""Ops Console REST API endpoints (M5) and health check."""

import statistics
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.pii_vault import mask_text
from app.agent.safety import detect_script
from app.api.deps import (
    get_app_settings,
    get_db,
    get_tms_client,
    resolve_ops_tenant_hash,
    resolve_ops_tms_api_key,
)
from app.core.config import Settings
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
    TmsActionType,
)
from app.domain.fsm import TERMINAL_STATES
from app.integrations.tms.client import TMSClient
from app.integrations.tms.ndr_sync import sync_open_ndrs
from app.models.conversation import Conversation, Message
from app.models.ledger import ShipmentEvent, TmsMutation
from app.models.shipment import Shipment
from app.models.tenant import BrandConfig
from app.repositories.conversation_repo import (
    lock_conversation_for_update,
    record_shipment_event,
)
from app.workers.outbox_worker import OUTBOX_DEAD_LETTER_PREFIX

router = APIRouter(tags=["ops"])

_RESCUED_OUTCOMES: frozenset[OutcomeClass] = frozenset(
    {
        OutcomeClass.REATTEMPT,
        OutcomeClass.ADDRESS_UPDATE,
        OutcomeClass.PREPAID,
    }
)


def _mask_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        return "[NAME]"
    return f"{cleaned[0]}***"


def _mask_phone(phone: str) -> str:
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) < 4:
        return "******"
    return f"******{digits[-4:]}"


def _extract_city(shipment: Shipment) -> str:
    snap = shipment.raw_ndr_snapshot or {}
    addr = snap.get("address")
    if isinstance(addr, dict):
        return str(addr.get("city") or "").strip()
    return ""


class HealthResponse(BaseModel):
    status: str
    db: str
    eval_hooks_enabled: bool


class OpsShipmentListItem(BaseModel):
    awb: str
    ndr_id: str | None
    brand_name: str
    failure_reason: FailureReason
    attempt_no: int
    cod_amount: int
    original_pincode: str
    city: str
    customer_masked_name: str
    customer_masked_phone: str
    live_status: str
    live_payment_mode: str
    conversation_id: str | None
    fsm_state: FsmState | None
    outcome_class: OutcomeClass | None
    handler_mode: HandlerMode | None
    active_language: LanguageCode | None
    turn_count: int
    estimated_cost_inr: float
    updated_at: datetime


class OpsShipmentListResponse(BaseModel):
    total: int
    page: int
    per_page: int
    items: list[OpsShipmentListItem]


class OpsMessageOut(BaseModel):
    id: str
    direction: MessageDirection
    sender: MessageSender
    masked_text: str
    raw_text: str | None = None
    detected_language: str | None
    detected_script: str | None
    created_at: datetime


class OpsEventOut(BaseModel):
    id: int
    event_type: str
    actor: EventActor
    summary_masked: str
    metadata_masked: dict[str, Any]
    created_at: datetime


class OpsMutationOut(BaseModel):
    id: str
    action_type: str
    status: str
    http_status: int | None
    idempotent_replay: bool
    attempts: int
    created_at: datetime


class OpsConversationSummary(BaseModel):
    id: str
    fsm_state: FsmState
    outcome_class: OutcomeClass | None
    handler_mode: HandlerMode
    active_language: LanguageCode
    active_script: str
    pending_action: dict[str, Any] | None
    turn_count: int
    reminder_sent_at: datetime | None
    resolved_at: datetime | None
    total_input_tokens: int
    total_output_tokens: int
    estimated_cost_inr: float


class OpsShipmentDetailResponse(BaseModel):
    awb: str
    ndr_id: str | None
    brand_name: str
    failure_reason: FailureReason
    attempt_no: int
    cod_amount: int
    original_pincode: str
    city: str
    customer_masked_name: str
    customer_masked_phone: str
    original_address_masked: str
    live_status: str
    live_payment_mode: str
    live_pincode: str | None
    scheduled_date: str | None
    scheduled_slot: str | None
    is_opted_out: bool
    conversation: OpsConversationSummary | None
    messages: list[OpsMessageOut]
    events: list[OpsEventOut]
    mutations: list[OpsMutationOut]


class HandlerModeResponse(BaseModel):
    conversation_id: str
    awb: str
    handler_mode: HandlerMode
    fsm_state: FsmState


class OpsSendMessageRequest(BaseModel):
    text: str = Field(min_length=1)


class OpsSendMessageResponse(BaseModel):
    id: str
    conversation_id: str
    direction: MessageDirection
    sender: MessageSender
    raw_text: str
    masked_text: str
    created_at: datetime


class OpsMetricsResponse(BaseModel):
    total_shipments: int
    contacted: int
    resolved: int
    rescued_count: int
    rescued_pct: float
    rto_count: int
    rto_pct: float
    opt_out_count: int
    abuse_closed_count: int
    escalated_count: int
    median_time_to_resolve_sec: float | None
    total_cost_inr: float
    cost_per_rescued_inr: float | None
    by_failure_reason: dict[str, int]
    by_outcome_class: dict[str, int]
    by_active_language: dict[str, int]


class OpsSyncRequest(BaseModel):
    max_pages: int = Field(default=2, ge=1, le=50)
    per_page: int = Field(default=50, ge=1, le=50)
    start_page: int = Field(default=1, ge=1)


class OpsSyncResponse(BaseModel):
    pages_fetched: int
    total_seen: int
    newly_inserted: int
    updated_existing: int
    last_page_fetched: int
    next_page: int | None


class BrandConfigOut(BaseModel):
    brand_name: str
    tone: str
    allowed_actions: list[TmsActionType]
    supported_languages: list[LanguageCode]
    default_language: LanguageCode
    custom_rules: dict[str, Any]


class BrandConfigListResponse(BaseModel):
    items: list[BrandConfigOut]


class BrandConfigUpdateRequest(BaseModel):
    tone: str = Field(min_length=1, max_length=64)
    allowed_actions: list[TmsActionType] = Field(min_length=1)
    supported_languages: list[LanguageCode] = Field(min_length=1)
    default_language: LanguageCode
    custom_rules: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _validate_default_in_supported(self) -> "BrandConfigUpdateRequest":
        if self.default_language not in self.supported_languages:
            raise ValueError("default_language must be included in supported_languages")
        return self


@router.get("/health", response_model=HealthResponse)
async def health_check(
    session: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> HealthResponse:
    """Check DB connectivity and surface eval hook enablement flag."""
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    return HealthResponse(
        status="ok",
        db="ok",
        eval_hooks_enabled=bool(settings.enable_eval_hooks),
    )


@router.get("/api/ops/shipments", response_model=OpsShipmentListResponse)
async def list_ops_shipments(
    failure_reason: FailureReason | None = Query(default=None),
    fsm_state: FsmState | None = Query(default=None),
    outcome_class: OutcomeClass | None = Query(default=None),
    handler_mode: HandlerMode | None = Query(default=None),
    brand_name: str | None = Query(default=None),
    language: LanguageCode | None = Query(default=None),
    awb: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=25, ge=1, le=100),
    tenant_hash: str = Depends(resolve_ops_tenant_hash),
    session: AsyncSession = Depends(get_db),
) -> OpsShipmentListResponse:
    """Paginated NDR shipments with masked customer summary and latest conversation state."""
    ranked_convs = (
        select(
            Conversation.id.label("conv_id"),
            Conversation.shipment_id.label("shipment_id"),
            Conversation.fsm_state.label("fsm_state"),
            Conversation.outcome_class.label("outcome_class"),
            Conversation.handler_mode.label("handler_mode"),
            Conversation.active_language.label("active_language"),
            Conversation.turn_count.label("turn_count"),
            Conversation.estimated_cost_inr.label("estimated_cost_inr"),
            func.row_number()
            .over(
                partition_by=Conversation.shipment_id,
                order_by=(Conversation.created_at.desc(), Conversation.id.desc()),
            )
            .label("rn"),
        )
        .where(Conversation.tenant_key_hash == tenant_hash)
        .subquery()
    )
    latest_conv = (
        select(ranked_convs).where(ranked_convs.c.rn == 1).subquery()
    )

    filters = [Shipment.tenant_key_hash == tenant_hash]
    if failure_reason is not None:
        filters.append(Shipment.failure_reason == failure_reason)
    if brand_name:
        filters.append(Shipment.brand_name == brand_name.strip())
    if awb and awb.strip():
        filters.append(Shipment.awb.ilike(f"%{awb.strip()}%"))
    if fsm_state is not None:
        filters.append(latest_conv.c.fsm_state == fsm_state)
    if outcome_class is not None:
        filters.append(latest_conv.c.outcome_class == outcome_class)
    if handler_mode is not None:
        filters.append(latest_conv.c.handler_mode == handler_mode)
    if language is not None:
        filters.append(latest_conv.c.active_language == language)

    base_from = Shipment.__table__.outerjoin(
        latest_conv, Shipment.id == latest_conv.c.shipment_id
    )

    total_stmt = select(func.count()).select_from(base_from).where(*filters)
    total = int((await session.execute(total_stmt)).scalar_one() or 0)

    offset = (page - 1) * per_page
    data_stmt = (
        select(
            Shipment,
            latest_conv.c.conv_id,
            latest_conv.c.fsm_state,
            latest_conv.c.outcome_class,
            latest_conv.c.handler_mode,
            latest_conv.c.active_language,
            latest_conv.c.turn_count,
            latest_conv.c.estimated_cost_inr,
        )
        .outerjoin(latest_conv, Shipment.id == latest_conv.c.shipment_id)
        .where(*filters)
        .order_by(Shipment.updated_at.desc(), Shipment.awb.asc())
        .limit(per_page)
        .offset(offset)
    )
    rows = (await session.execute(data_stmt)).all()

    items: list[OpsShipmentListItem] = []
    for (
        ship,
        conv_id,
        c_fsm,
        c_outcome,
        c_mode,
        c_lang,
        c_turns,
        c_cost,
    ) in rows:
        items.append(
            OpsShipmentListItem(
                awb=ship.awb,
                ndr_id=ship.ndr_id,
                brand_name=ship.brand_name,
                failure_reason=ship.failure_reason,
                attempt_no=ship.attempt_no,
                cod_amount=ship.cod_amount,
                original_pincode=ship.original_pincode,
                city=_extract_city(ship),
                customer_masked_name=_mask_name(ship.customer_name),
                customer_masked_phone=_mask_phone(ship.customer_phone),
                live_status=ship.live_status.value,
                live_payment_mode=ship.live_payment_mode.value,
                conversation_id=str(conv_id) if conv_id else None,
                fsm_state=c_fsm,
                outcome_class=c_outcome,
                handler_mode=c_mode,
                active_language=c_lang,
                turn_count=int(c_turns or 0),
                estimated_cost_inr=float(c_cost or 0.0),
                updated_at=ship.updated_at,
            )
        )

    return OpsShipmentListResponse(
        total=total,
        page=page,
        per_page=per_page,
        items=items,
    )


@router.get("/api/ops/shipments/{awb}", response_model=OpsShipmentDetailResponse)
async def get_ops_shipment_detail(
    awb: str,
    include_raw: bool = Query(default=False),
    tenant_hash: str = Depends(resolve_ops_tenant_hash),
    session: AsyncSession = Depends(get_db),
) -> OpsShipmentDetailResponse:
    """Return shipment snapshot, live TMS state, conversation messages, and audit timeline."""
    shipment = (
        await session.execute(
            select(Shipment).where(
                Shipment.tenant_key_hash == tenant_hash,
                Shipment.awb == awb.strip(),
            )
        )
    ).scalar_one_or_none()
    if shipment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found")

    conv = (
        await session.execute(
            select(Conversation)
            .where(
                Conversation.tenant_key_hash == tenant_hash,
                Conversation.shipment_id == shipment.id,
            )
            .order_by(Conversation.created_at.desc(), Conversation.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    messages_out: list[OpsMessageOut] = []
    if conv is not None:
        msgs = (
            await session.execute(
                select(Message)
                .where(Message.conversation_id == conv.id)
                .order_by(Message.created_at.asc(), Message.id.asc())
            )
        ).scalars().all()
        for m in msgs:
            messages_out.append(
                OpsMessageOut(
                    id=str(m.id),
                    direction=m.direction,
                    sender=m.sender,
                    masked_text=m.masked_text,
                    raw_text=m.raw_text if include_raw else None,
                    detected_language=m.detected_language,
                    detected_script=m.detected_script,
                    created_at=m.created_at,
                )
            )

    events = (
        await session.execute(
            select(ShipmentEvent)
            .where(
                ShipmentEvent.tenant_key_hash == tenant_hash,
                ShipmentEvent.shipment_id == shipment.id,
            )
            .order_by(ShipmentEvent.id.asc())
        )
    ).scalars().all()

    mutations = (
        await session.execute(
            select(TmsMutation)
            .where(
                TmsMutation.tenant_key_hash == tenant_hash,
                TmsMutation.shipment_id == shipment.id,
            )
            .order_by(TmsMutation.created_at.asc(), TmsMutation.id.asc())
        )
    ).scalars().all()

    conv_summary = (
        OpsConversationSummary(
            id=str(conv.id),
            fsm_state=conv.fsm_state,
            outcome_class=conv.outcome_class,
            handler_mode=conv.handler_mode,
            active_language=conv.active_language,
            active_script=conv.active_script.value,
            pending_action=conv.pending_action,
            turn_count=conv.turn_count,
            reminder_sent_at=conv.reminder_sent_at,
            resolved_at=conv.resolved_at,
            total_input_tokens=conv.total_input_tokens,
            total_output_tokens=conv.total_output_tokens,
            estimated_cost_inr=float(conv.estimated_cost_inr or 0.0),
        )
        if conv is not None
        else None
    )

    return OpsShipmentDetailResponse(
        awb=shipment.awb,
        ndr_id=shipment.ndr_id,
        brand_name=shipment.brand_name,
        failure_reason=shipment.failure_reason,
        attempt_no=shipment.attempt_no,
        cod_amount=shipment.cod_amount,
        original_pincode=shipment.original_pincode,
        city=_extract_city(shipment),
        customer_masked_name=_mask_name(shipment.customer_name),
        customer_masked_phone=_mask_phone(shipment.customer_phone),
        original_address_masked=f"[ORIG_ADDR], {shipment.original_pincode}",
        live_status=shipment.live_status.value,
        live_payment_mode=shipment.live_payment_mode.value,
        live_pincode=shipment.live_pincode,
        scheduled_date=shipment.scheduled_date.isoformat() if shipment.scheduled_date else None,
        scheduled_slot=shipment.scheduled_slot.value if shipment.scheduled_slot else None,
        is_opted_out=shipment.is_opted_out,
        conversation=conv_summary,
        messages=messages_out,
        events=[
            OpsEventOut(
                id=ev.id,
                event_type=ev.event_type,
                actor=ev.actor,
                summary_masked=ev.summary_masked,
                metadata_masked=dict(ev.metadata_masked or {}),
                created_at=ev.created_at,
            )
            for ev in events
        ],
        mutations=[
            OpsMutationOut(
                id=str(mut.id),
                action_type=mut.action_type.value,
                status=mut.status.value,
                http_status=mut.http_status,
                idempotent_replay=mut.idempotent_replay,
                attempts=mut.attempts,
                created_at=mut.created_at,
            )
            for mut in mutations
        ],
    )


@router.post(
    "/api/ops/conversations/{conversation_id}/takeover",
    response_model=HandlerModeResponse,
)
async def ops_takeover_conversation(
    conversation_id: uuid.UUID,
    tenant_hash: str = Depends(resolve_ops_tenant_hash),
    session: AsyncSession = Depends(get_db),
) -> HandlerModeResponse:
    """Lock conversation and flip handler_mode to HUMAN."""
    async with session.begin():
        conv = await lock_conversation_for_update(
            session, tenant_key_hash=tenant_hash, conversation_id=conversation_id
        )
        if conv is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
        conv.handler_mode = HandlerMode.HUMAN
        await record_shipment_event(
            session,
            tenant_key_hash=tenant_hash,
            shipment_id=conv.shipment_id,
            conversation_id=conv.id,
            awb=conv.awb,
            event_type="HUMAN_TAKEOVER",
            actor=EventActor.OPS,
            summary_masked=f"Ops human agent took over {conv.awb}",
            metadata_masked={"handler_mode": HandlerMode.HUMAN.value},
        )
        await session.flush()

    return HandlerModeResponse(
        conversation_id=str(conv.id),
        awb=conv.awb,
        handler_mode=conv.handler_mode,
        fsm_state=conv.fsm_state,
    )


@router.post(
    "/api/ops/conversations/{conversation_id}/release",
    response_model=HandlerModeResponse,
)
async def ops_release_conversation(
    conversation_id: uuid.UUID,
    tenant_hash: str = Depends(resolve_ops_tenant_hash),
    session: AsyncSession = Depends(get_db),
) -> HandlerModeResponse:
    """Lock conversation and release handler_mode back to BOT."""
    async with session.begin():
        conv = await lock_conversation_for_update(
            session, tenant_key_hash=tenant_hash, conversation_id=conversation_id
        )
        if conv is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
        conv.handler_mode = HandlerMode.BOT
        await record_shipment_event(
            session,
            tenant_key_hash=tenant_hash,
            shipment_id=conv.shipment_id,
            conversation_id=conv.id,
            awb=conv.awb,
            event_type="HUMAN_RELEASED",
            actor=EventActor.OPS,
            summary_masked=f"Ops released {conv.awb} back to bot",
            metadata_masked={"handler_mode": HandlerMode.BOT.value},
        )
        await session.flush()

    return HandlerModeResponse(
        conversation_id=str(conv.id),
        awb=conv.awb,
        handler_mode=conv.handler_mode,
        fsm_state=conv.fsm_state,
    )


@router.post(
    "/api/ops/conversations/{conversation_id}/messages",
    response_model=OpsSendMessageResponse,
)
async def ops_send_message(
    conversation_id: uuid.UUID,
    payload: OpsSendMessageRequest,
    tenant_hash: str = Depends(resolve_ops_tenant_hash),
    session: AsyncSession = Depends(get_db),
) -> OpsSendMessageResponse:
    """Send a manual OPS reply when handler_mode == HUMAN."""
    async with session.begin():
        conv = await lock_conversation_for_update(
            session, tenant_key_hash=tenant_hash, conversation_id=conversation_id
        )
        if conv is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )
        if conv.handler_mode != HandlerMode.HUMAN:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Conversation must be in HUMAN takeover mode before sending ops messages",
            )

        masked = await mask_text(session, conv.id, payload.text)
        script = detect_script(payload.text)
        msg = Message(
            conversation_id=conv.id,
            direction=MessageDirection.OUTBOUND,
            sender=MessageSender.OPS,
            raw_text=payload.text,
            masked_text=masked,
            detected_language=conv.active_language.value,
            detected_script=script.value,
        )
        session.add(msg)
        await session.flush()

        await record_shipment_event(
            session,
            tenant_key_hash=tenant_hash,
            shipment_id=conv.shipment_id,
            conversation_id=conv.id,
            awb=conv.awb,
            event_type="OPS_MESSAGE_SENT",
            actor=EventActor.OPS,
            summary_masked=f"Ops agent sent manual reply on {conv.awb}",
            metadata_masked={"language": conv.active_language.value},
        )
        await session.flush()

    return OpsSendMessageResponse(
        id=str(msg.id),
        conversation_id=str(conv.id),
        direction=msg.direction,
        sender=msg.sender,
        raw_text=msg.raw_text,
        masked_text=msg.masked_text,
        created_at=msg.created_at,
    )


@router.get("/api/ops/metrics", response_model=OpsMetricsResponse)
async def get_ops_metrics(
    tenant_hash: str = Depends(resolve_ops_tenant_hash),
    session: AsyncSession = Depends(get_db),
) -> OpsMetricsResponse:
    """Aggregate live NDR rescue KPIs, cost per rescue, and breakdowns for the tenant."""
    shipments = (
        await session.execute(
            select(Shipment.id, Shipment.failure_reason).where(
                Shipment.tenant_key_hash == tenant_hash
            )
        )
    ).all()
    total_shipments = len(shipments)
    by_failure_reason: dict[str, int] = {}
    for _, reason in shipments:
        key = reason.value
        by_failure_reason[key] = by_failure_reason.get(key, 0) + 1

    convs = (
        await session.execute(
            select(Conversation)
            .where(Conversation.tenant_key_hash == tenant_hash)
            .order_by(Conversation.created_at.desc(), Conversation.id.desc())
        )
    ).scalars().all()

    latest_by_shipment: dict[uuid.UUID, Conversation] = {}
    total_cost_float = 0.0
    for c in convs:
        total_cost_float += float(c.estimated_cost_inr or 0.0)
        if c.shipment_id not in latest_by_shipment:
            latest_by_shipment[c.shipment_id] = c

    latest_convs = list(latest_by_shipment.values())
    contacted = len(latest_convs)
    resolved = 0
    rescued_count = 0
    rto_count = 0
    opt_out_count = 0
    abuse_closed_count = 0
    escalated_count = 0
    resolve_durations_sec: list[float] = []
    by_outcome_class: dict[str, int] = {}
    by_active_language: dict[str, int] = {}

    for c in latest_convs:
        lang_key = c.active_language.value
        by_active_language[lang_key] = by_active_language.get(lang_key, 0) + 1

        if c.outcome_class is not None:
            oc_key = c.outcome_class.value
            by_outcome_class[oc_key] = by_outcome_class.get(oc_key, 0) + 1
            if c.outcome_class in _RESCUED_OUTCOMES:
                rescued_count += 1
            elif c.outcome_class == OutcomeClass.RTO:
                rto_count += 1
            elif c.outcome_class == OutcomeClass.OPT_OUT:
                opt_out_count += 1
            elif c.outcome_class == OutcomeClass.CLOSE_POLITELY:
                abuse_closed_count += 1

        if c.fsm_state in (FsmState.ESCALATED_NO_REPLY, FsmState.ESCALATED_HUMAN):
            escalated_count += 1

        if c.fsm_state in TERMINAL_STATES:
            resolved += 1

        if c.resolved_at is not None and c.created_at is not None:
            delta = (c.resolved_at - c.created_at).total_seconds()
            resolve_durations_sec.append(max(0.0, delta))

    rescued_pct = round((100.0 * rescued_count / contacted), 2) if contacted > 0 else 0.0
    rto_pct = round((100.0 * rto_count / contacted), 2) if contacted > 0 else 0.0
    median_resolve = (
        round(float(statistics.median(resolve_durations_sec)), 2)
        if resolve_durations_sec
        else None
    )
    total_cost_rounded = round(total_cost_float, 4)
    cost_per_rescued = (
        round(total_cost_rounded / rescued_count, 4) if rescued_count > 0 else None
    )

    return OpsMetricsResponse(
        total_shipments=total_shipments,
        contacted=contacted,
        resolved=resolved,
        rescued_count=rescued_count,
        rescued_pct=rescued_pct,
        rto_count=rto_count,
        rto_pct=rto_pct,
        opt_out_count=opt_out_count,
        abuse_closed_count=abuse_closed_count,
        escalated_count=escalated_count,
        median_time_to_resolve_sec=median_resolve,
        total_cost_inr=total_cost_rounded,
        cost_per_rescued_inr=cost_per_rescued,
        by_failure_reason=by_failure_reason,
        by_outcome_class=by_outcome_class,
        by_active_language=by_active_language,
    )


@router.post("/api/ops/sync", response_model=OpsSyncResponse)
async def ops_sync_ndrs(
    payload: OpsSyncRequest = Body(default_factory=OpsSyncRequest),
    tms_api_key: str = Depends(resolve_ops_tms_api_key),
    tms_client: TMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db),
) -> OpsSyncResponse:
    """Trigger an incremental GET /v1/ndr sync for the configured tenant."""
    async with session.begin():
        res = await sync_open_ndrs(
            session,
            tms_client,
            tms_api_key,
            max_pages=payload.max_pages,
            per_page=payload.per_page,
            start_page=payload.start_page,
        )
    return OpsSyncResponse(
        pages_fetched=res.pages_fetched,
        total_seen=res.total_seen,
        newly_inserted=res.newly_inserted,
        updated_existing=res.updated_existing,
        last_page_fetched=res.last_page_fetched,
        next_page=res.next_page,
    )


def _brand_to_out(cfg: BrandConfig) -> BrandConfigOut:
    return BrandConfigOut(
        brand_name=cfg.brand_name,
        tone=cfg.tone,
        allowed_actions=[TmsActionType(a) for a in (cfg.allowed_actions or [])],
        supported_languages=[LanguageCode(l) for l in (cfg.supported_languages or [])],
        default_language=LanguageCode(cfg.default_language),
        custom_rules=dict(cfg.custom_rules or {}),
    )


@router.get("/api/ops/brands", response_model=BrandConfigListResponse)
async def list_brand_configs(
    _: str = Depends(resolve_ops_tenant_hash),
    session: AsyncSession = Depends(get_db),
) -> BrandConfigListResponse:
    """List all per-brand tone, allowed_actions, and language configs (G2)."""
    rows = (
        await session.execute(select(BrandConfig).order_by(BrandConfig.brand_name.asc()))
    ).scalars().all()
    return BrandConfigListResponse(items=[_brand_to_out(r) for r in rows])


@router.put("/api/ops/brands/{brand_name}", response_model=BrandConfigOut)
async def upsert_brand_config(
    brand_name: str,
    payload: BrandConfigUpdateRequest,
    _: str = Depends(resolve_ops_tenant_hash),
    session: AsyncSession = Depends(get_db),
) -> BrandConfigOut:
    """Create or update a brand's tone, allowed_actions, and language settings (G2)."""
    clean_brand = brand_name.strip()
    if not clean_brand:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="brand_name must not be empty",
        )

    dedup_actions = list(dict.fromkeys(a.value for a in payload.allowed_actions))
    dedup_langs = list(dict.fromkeys(l.value for l in payload.supported_languages))

    async with session.begin():
        existing = (
            await session.execute(
                select(BrandConfig).where(BrandConfig.brand_name == clean_brand)
            )
        ).scalar_one_or_none()
        effective_rules = (
            dict(payload.custom_rules)
            if payload.custom_rules is not None
            else (dict(existing.custom_rules) if existing is not None else {})
        )
        stmt = (
            pg_insert(BrandConfig)
            .values(
                brand_name=clean_brand,
                tone=payload.tone.strip(),
                allowed_actions=dedup_actions,
                supported_languages=dedup_langs,
                default_language=payload.default_language.value,
                custom_rules=effective_rules,
            )
            .on_conflict_do_update(
                index_elements=[BrandConfig.brand_name],
                set_={
                    "tone": payload.tone.strip(),
                    "allowed_actions": dedup_actions,
                    "supported_languages": dedup_langs,
                    "default_language": payload.default_language.value,
                    "custom_rules": effective_rules,
                },
            )
            .returning(BrandConfig)
        )
        saved = (
            await session.execute(
                stmt,
                execution_options={"populate_existing": True},
            )
        ).scalar_one()

    return _brand_to_out(saved)


class OutboxRequeueResponse(BaseModel):
    requeued_count: int
    circuit_state: str


@router.post("/api/ops/outbox/requeue", response_model=OutboxRequeueResponse)
async def requeue_dead_letter_outbox(
    tenant_hash: str = Depends(resolve_ops_tenant_hash),
    tms_client: TMSClient = Depends(get_tms_client),
    session: AsyncSession = Depends(get_db),
) -> OutboxRequeueResponse:
    """Re-queue dead-lettered outbox mutations back to PENDING after an extended TMS outage."""
    async with session.begin():
        rows = (
            await session.execute(
                select(TmsMutation)
                .where(
                    TmsMutation.tenant_key_hash == tenant_hash,
                    TmsMutation.status == MutationStatus.FAILED_TERMINAL,
                    TmsMutation.last_error.startswith(OUTBOX_DEAD_LETTER_PREFIX),
                )
                .with_for_update()
            )
        ).scalars().all()
        for mut in rows:
            mut.status = MutationStatus.PENDING
            mut.attempts = 0
            mut.last_error = None
        await session.flush()

    tms_client.circuit_breaker.record_success()
    return OutboxRequeueResponse(
        requeued_count=len(rows),
        circuit_state=tms_client.circuit_breaker.state.value,
    )
