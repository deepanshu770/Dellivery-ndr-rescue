import type {
  BrandConfigItem,
  BrandConfigListResponse,
  BrandConfigUpdateRequest,
  ChatSendMessageRequest,
  ChatSendMessageResponse,
  ChatStartRequest,
  ChatStartResponse,
  HandlerModeResponse,
  HealthResponse,
  OpsMetricsResponse,
  OpsSendMessageRequest,
  OpsSendMessageResponse,
  OpsShipmentDetailResponse,
  OpsShipmentFilters,
  OpsShipmentListResponse,
  OpsSyncRequest,
  OpsSyncResponse,
} from "./types";

export interface ApiErrorDetail {
  status: number;
  message: string;
  detail: unknown;
  aborted?: boolean;
}

export type ApiResult<T> =
  | { ok: true; status: number; data: T }
  | { ok: false; status: number; error: ApiErrorDetail };

export interface RequestOptions {
  signal?: AbortSignal;
  baseUrl?: string;
}

export function getApiBaseUrl(override?: string): string {
  const raw =
    override ??
    process.env.NEXT_PUBLIC_API_BASE_URL ??
    "http://localhost:8000";
  return raw.replace(/\/+$/, "");
}

export function serializeShipmentFilters(filters?: OpsShipmentFilters): string {
  if (!filters) {
    return "";
  }
  const params = new URLSearchParams();
  const entries: Array<[keyof OpsShipmentFilters, string | number | undefined]> = [
    ["awb", filters.awb?.trim()],
    ["failure_reason", filters.failure_reason],
    ["fsm_state", filters.fsm_state],
    ["outcome_class", filters.outcome_class],
    ["handler_mode", filters.handler_mode],
    ["brand_name", filters.brand_name?.trim()],
    ["language", filters.language],
    ["page", filters.page],
    ["per_page", filters.per_page],
  ];
  for (const [key, value] of entries) {
    if (value !== undefined && value !== "") {
      params.set(key, String(value));
    }
  }
  const query = params.toString();
  return query ? `?${query}` : "";
}

export function parseFastApiErrorMessage(
  payload: unknown,
  fallbackStatus: number,
  fallbackStatusText?: string
): { message: string; detail: unknown } {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return { message: detail, detail };
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const formatted = detail
        .map((item) => {
          if (item && typeof item === "object") {
            const loc = Array.isArray((item as { loc?: unknown }).loc)
              ? (item as { loc: unknown[] }).loc.slice(1).join(".")
              : "";
            const msg =
              typeof (item as { msg?: unknown }).msg === "string"
                ? (item as { msg: string }).msg
                : JSON.stringify(item);
            return loc ? `${loc}: ${msg}` : msg;
          }
          return String(item);
        })
        .join("; ");
      return { message: formatted || `HTTP ${fallbackStatus}`, detail };
    }
    if (detail !== undefined && detail !== null) {
      return { message: JSON.stringify(detail), detail };
    }
  }
  if (typeof payload === "string" && payload.trim()) {
    return { message: payload.trim(), detail: payload };
  }
  const suffix = fallbackStatusText ? ` ${fallbackStatusText}` : "";
  return { message: `Request failed (HTTP ${fallbackStatus}${suffix})`, detail: payload };
}

async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
  options: RequestOptions = {}
): Promise<ApiResult<T>> {
  const url = `${getApiBaseUrl(options.baseUrl)}${path}`;
  const headers = new Headers(init.headers);
  if (init.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  try {
    const response = await fetch(url, {
      ...init,
      headers,
      signal: options.signal ?? init.signal,
    });

    const rawText = await response.text();
    let parsed: unknown = null;
    if (rawText) {
      try {
        parsed = JSON.parse(rawText);
      } catch {
        parsed = rawText;
      }
    }

    if (!response.ok) {
      const { message, detail } = parseFastApiErrorMessage(
        parsed,
        response.status,
        response.statusText
      );
      return {
        ok: false,
        status: response.status,
        error: { status: response.status, message, detail },
      };
    }

    return {
      ok: true,
      status: response.status,
      data: parsed as T,
    };
  } catch (err: unknown) {
    const isAbort =
      err instanceof DOMException
        ? err.name === "AbortError"
        : typeof err === "object" &&
          err !== null &&
          "name" in err &&
          (err as { name: string }).name === "AbortError";

    return {
      ok: false,
      status: 0,
      error: {
        status: 0,
        message: isAbort
          ? "Request aborted"
          : err instanceof Error
            ? err.message
            : "Network error",
        detail: null,
        aborted: isAbort,
      },
    };
  }
}

export function fetchHealth(
  options?: RequestOptions
): Promise<ApiResult<HealthResponse>> {
  return apiFetch<HealthResponse>("/health", { method: "GET" }, options);
}

export function fetchOpsMetrics(
  options?: RequestOptions
): Promise<ApiResult<OpsMetricsResponse>> {
  return apiFetch<OpsMetricsResponse>("/api/ops/metrics", { method: "GET" }, options);
}

export function fetchOpsShipments(
  filters?: OpsShipmentFilters,
  options?: RequestOptions
): Promise<ApiResult<OpsShipmentListResponse>> {
  const query = serializeShipmentFilters(filters);
  return apiFetch<OpsShipmentListResponse>(
    `/api/ops/shipments${query}`,
    { method: "GET" },
    options
  );
}

export function fetchOpsShipmentDetail(
  awb: string,
  includeRaw = false,
  options?: RequestOptions
): Promise<ApiResult<OpsShipmentDetailResponse>> {
  const encodedAwb = encodeURIComponent(awb.trim());
  const suffix = includeRaw ? "?include_raw=true" : "";
  return apiFetch<OpsShipmentDetailResponse>(
    `/api/ops/shipments/${encodedAwb}${suffix}`,
    { method: "GET" },
    options
  );
}

export function syncOpsNdrs(
  payload: OpsSyncRequest = {},
  options?: RequestOptions
): Promise<ApiResult<OpsSyncResponse>> {
  return apiFetch<OpsSyncResponse>(
    "/api/ops/sync",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    options
  );
}

export function takeoverConversation(
  conversationId: string,
  options?: RequestOptions
): Promise<ApiResult<HandlerModeResponse>> {
  return apiFetch<HandlerModeResponse>(
    `/api/ops/conversations/${encodeURIComponent(conversationId)}/takeover`,
    { method: "POST" },
    options
  );
}

export function releaseConversation(
  conversationId: string,
  options?: RequestOptions
): Promise<ApiResult<HandlerModeResponse>> {
  return apiFetch<HandlerModeResponse>(
    `/api/ops/conversations/${encodeURIComponent(conversationId)}/release`,
    { method: "POST" },
    options
  );
}

export function sendOpsMessage(
  conversationId: string,
  text: string,
  options?: RequestOptions
): Promise<ApiResult<OpsSendMessageResponse>> {
  const body: OpsSendMessageRequest = { text };
  return apiFetch<OpsSendMessageResponse>(
    `/api/ops/conversations/${encodeURIComponent(conversationId)}/messages`,
    {
      method: "POST",
      body: JSON.stringify(body),
    },
    options
  );
}

export function startChatConversation(
  awb: string,
  options?: RequestOptions
): Promise<ApiResult<ChatStartResponse>> {
  const body: ChatStartRequest = { awb: awb.trim() };
  return apiFetch<ChatStartResponse>(
    "/api/chat/conversations",
    {
      method: "POST",
      body: JSON.stringify(body),
    },
    options
  );
}

export function sendChatMessage(
  conversationId: string,
  text: string,
  options?: RequestOptions
): Promise<ApiResult<ChatSendMessageResponse>> {
  const body: ChatSendMessageRequest = { text };
  return apiFetch<ChatSendMessageResponse>(
    `/api/chat/conversations/${encodeURIComponent(conversationId)}/messages`,
    {
      method: "POST",
      body: JSON.stringify(body),
    },
    options
  );
}

export function fetchBrandConfigs(
  options?: RequestOptions
): Promise<ApiResult<BrandConfigListResponse>> {
  return apiFetch<BrandConfigListResponse>("/api/ops/brands", { method: "GET" }, options);
}

export function updateBrandConfig(
  brandName: string,
  payload: BrandConfigUpdateRequest,
  options?: RequestOptions
): Promise<ApiResult<BrandConfigItem>> {
  return apiFetch<BrandConfigItem>(
    `/api/ops/brands/${encodeURIComponent(brandName.trim())}`,
    {
      method: "PUT",
      body: JSON.stringify(payload),
    },
    options
  );
}
