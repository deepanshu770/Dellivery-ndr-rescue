export type FailureReason =
  | "CUSTOMER_NOT_REACHABLE"
  | "ADDRESS_ISSUE"
  | "FUTURE_DELIVERY_REQUESTED"
  | "CUSTOMER_REFUSED"
  | "COD_NOT_READY";

export const ALL_FAILURE_REASONS: readonly FailureReason[] = [
  "CUSTOMER_NOT_REACHABLE",
  "ADDRESS_ISSUE",
  "FUTURE_DELIVERY_REQUESTED",
  "CUSTOMER_REFUSED",
  "COD_NOT_READY",
] as const;

export type DeliverySlot = "morning" | "afternoon" | "evening";

export type TmsShipmentStatus = "NDR" | "REATTEMPT_SCHEDULED" | "RTO_CONFIRMED";

export type TmsPaymentMode = "COD" | "PREPAID_PENDING";

export type FsmState =
  | "INIT"
  | "AWAITING_USER_REPLY"
  | "COLLECTING_DETAILS"
  | "AWAITING_CONFIRMATION"
  | "RESOLVED_REATTEMPT"
  | "RESOLVED_ADDRESS"
  | "RESOLVED_PREPAID"
  | "RESOLVED_RTO"
  | "CLOSED_OPT_OUT"
  | "CLOSED_ABUSE"
  | "ESCALATED_NO_REPLY"
  | "ESCALATED_HUMAN";

export const ALL_FSM_STATES: readonly FsmState[] = [
  "INIT",
  "AWAITING_USER_REPLY",
  "COLLECTING_DETAILS",
  "AWAITING_CONFIRMATION",
  "RESOLVED_REATTEMPT",
  "RESOLVED_ADDRESS",
  "RESOLVED_PREPAID",
  "RESOLVED_RTO",
  "CLOSED_OPT_OUT",
  "CLOSED_ABUSE",
  "ESCALATED_NO_REPLY",
  "ESCALATED_HUMAN",
] as const;

export const TERMINAL_FSM_STATES: ReadonlySet<FsmState> = new Set<FsmState>([
  "RESOLVED_REATTEMPT",
  "RESOLVED_ADDRESS",
  "RESOLVED_PREPAID",
  "RESOLVED_RTO",
  "CLOSED_OPT_OUT",
  "CLOSED_ABUSE",
  "ESCALATED_NO_REPLY",
  "ESCALATED_HUMAN",
]);

export type OutcomeClass =
  | "reattempt"
  | "address_update"
  | "prepaid"
  | "rto"
  | "no_reply"
  | "close_politely"
  | "redirect"
  | "no_promise"
  | "opt_out";

export const ALL_OUTCOME_CLASSES: readonly OutcomeClass[] = [
  "reattempt",
  "address_update",
  "prepaid",
  "rto",
  "no_reply",
  "close_politely",
  "redirect",
  "no_promise",
  "opt_out",
] as const;

export type HandlerMode = "BOT" | "HUMAN";

export type TmsActionType =
  | "reattempt"
  | "address"
  | "payment_mode"
  | "rto"
  | "opt_out";

export const ALL_TMS_ACTIONS: readonly TmsActionType[] = [
  "reattempt",
  "address",
  "payment_mode",
  "rto",
  "opt_out",
] as const;

export type LanguageCode = "en" | "hi" | "hinglish" | "ta";

export const ALL_LANGUAGES: readonly LanguageCode[] = [
  "en",
  "hinglish",
  "hi",
  "ta",
] as const;

export type ScriptCode = "latin" | "devanagari" | "tamil" | "mixed";

export type MessageDirection = "INBOUND" | "OUTBOUND";

export type MessageSender = "CUSTOMER" | "BOT" | "OPS" | "SYSTEM";

export type EventActor = "BOT" | "CUSTOMER" | "OPS" | "TMS" | "SYSTEM";

export interface HealthResponse {
  status: string;
  db: string;
  eval_hooks_enabled: boolean;
}

export interface OpsShipmentListItem {
  awb: string;
  ndr_id: string | null;
  brand_name: string;
  failure_reason: FailureReason;
  attempt_no: number;
  cod_amount: number;
  original_pincode: string;
  city: string;
  customer_masked_name: string;
  customer_masked_phone: string;
  live_status: string;
  live_payment_mode: string;
  conversation_id: string | null;
  fsm_state: FsmState | null;
  outcome_class: OutcomeClass | null;
  handler_mode: HandlerMode | null;
  active_language: LanguageCode | null;
  turn_count: number;
  estimated_cost_inr: number;
  updated_at: string;
}

export interface OpsShipmentListResponse {
  total: number;
  page: number;
  per_page: number;
  items: OpsShipmentListItem[];
}

export interface OpsShipmentFilters {
  failure_reason?: FailureReason | "";
  fsm_state?: FsmState | "";
  outcome_class?: OutcomeClass | "";
  handler_mode?: HandlerMode | "";
  brand_name?: string;
  language?: LanguageCode | "";
  awb?: string;
  page?: number;
  per_page?: number;
}

export interface OpsMessageOut {
  id: string;
  direction: MessageDirection;
  sender: MessageSender;
  masked_text: string;
  raw_text?: string | null;
  detected_language: string | null;
  detected_script: string | null;
  created_at: string;
}

export interface OpsEventOut {
  id: number;
  event_type: string;
  actor: EventActor;
  summary_masked: string;
  metadata_masked: Record<string, unknown>;
  created_at: string;
}

export interface OpsMutationOut {
  id: string;
  action_type: string;
  status: string;
  http_status: number | null;
  idempotent_replay: boolean;
  attempts: number;
  created_at: string;
}

export interface OpsConversationSummary {
  id: string;
  fsm_state: FsmState;
  outcome_class: OutcomeClass | null;
  handler_mode: HandlerMode;
  active_language: LanguageCode;
  active_script: string;
  pending_action: Record<string, unknown> | null;
  turn_count: number;
  reminder_sent_at: string | null;
  resolved_at: string | null;
  total_input_tokens: number;
  total_output_tokens: number;
  estimated_cost_inr: number;
}

export interface OpsShipmentDetailResponse {
  awb: string;
  ndr_id: string | null;
  brand_name: string;
  failure_reason: FailureReason;
  attempt_no: number;
  cod_amount: number;
  original_pincode: string;
  city: string;
  customer_masked_name: string;
  customer_masked_phone: string;
  original_address_masked: string;
  live_status: string;
  live_payment_mode: string;
  live_pincode: string | null;
  scheduled_date: string | null;
  scheduled_slot: string | null;
  is_opted_out: boolean;
  conversation: OpsConversationSummary | null;
  messages: OpsMessageOut[];
  events: OpsEventOut[];
  mutations: OpsMutationOut[];
}

export interface HandlerModeResponse {
  conversation_id: string;
  awb: string;
  handler_mode: HandlerMode;
  fsm_state: FsmState;
}

export interface OpsSendMessageRequest {
  text: string;
}

export interface OpsSendMessageResponse {
  id: string;
  conversation_id: string;
  direction: MessageDirection;
  sender: MessageSender;
  raw_text: string;
  masked_text: string;
  created_at: string;
}

export interface OpsMetricsResponse {
  total_shipments: number;
  contacted: number;
  resolved: number;
  rescued_count: number;
  rescued_pct: number;
  rto_count: number;
  rto_pct: number;
  opt_out_count: number;
  abuse_closed_count: number;
  escalated_count: number;
  median_time_to_resolve_sec: number | null;
  total_cost_inr: number;
  cost_per_rescued_inr: number | null;
  by_failure_reason: Record<string, number>;
  by_outcome_class: Record<string, number>;
  by_active_language: Record<string, number>;
}

export interface OpsSyncRequest {
  max_pages?: number;
  per_page?: number;
  start_page?: number;
}

export interface OpsSyncResponse {
  pages_fetched: number;
  total_seen: number;
  newly_inserted: number;
  updated_existing: number;
  last_page_fetched: number;
  next_page: number | null;
}

export interface ChatStartRequest {
  awb: string;
}

export interface ChatMessageItem {
  id: string;
  direction: MessageDirection;
  sender: MessageSender;
  text: string;
  masked_text: string;
  created_at: string;
}

export interface ChatEventItem {
  id: number;
  event_type: string;
  actor: EventActor;
  summary_masked: string;
  metadata_masked: Record<string, unknown>;
  created_at: string;
}

export interface ChatStartResponse {
  conversation_id: string;
  awb: string;
  fsm_state: FsmState;
  outcome_class: OutcomeClass | null;
  handler_mode: HandlerMode;
  active_language: LanguageCode;
  active_script: string;
  created: boolean;
  messages: ChatMessageItem[];
  events: ChatEventItem[];
}

export interface ChatSendMessageRequest {
  text: string;
}

export interface ChatOutboundText {
  text: string;
}

export interface ChatSendMessageResponse {
  conversation_id: string;
  awb: string;
  fsm_state: FsmState;
  outcome_class: OutcomeClass | null;
  handler_mode: HandlerMode;
  active_language: LanguageCode;
  active_script: string;
  new_messages: ChatOutboundText[];
  messages: ChatMessageItem[];
  events: ChatEventItem[];
}

export interface BrandConfigItem {
  brand_name: string;
  tone: string;
  allowed_actions: TmsActionType[];
  supported_languages: LanguageCode[];
  default_language: LanguageCode;
  custom_rules: Record<string, unknown>;
}

export interface BrandConfigListResponse {
  items: BrandConfigItem[];
}

export interface BrandConfigUpdateRequest {
  tone: string;
  allowed_actions: TmsActionType[];
  supported_languages: LanguageCode[];
  default_language: LanguageCode;
  custom_rules?: Record<string, unknown>;
}
