import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { OpsConsole } from "../OpsConsole";
import type {
  OpsMessageOut,
  OpsMetricsResponse,
  OpsShipmentDetailResponse,
  OpsShipmentListResponse,
} from "@/lib/types";

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const MOCK_METRICS: OpsMetricsResponse = {
  total_shipments: 10,
  contacted: 8,
  resolved: 6,
  rescued_count: 6,
  rescued_pct: 75.0,
  rto_count: 1,
  rto_pct: 12.5,
  opt_out_count: 1,
  abuse_closed_count: 0,
  escalated_count: 0,
  median_time_to_resolve_sec: 125,
  total_cost_inr: 12.5,
  cost_per_rescued_inr: 2.08,
  by_failure_reason: {
    CUSTOMER_NOT_REACHABLE: 5,
    ADDRESS_ISSUE: 3,
    COD_NOT_READY: 2,
  },
  by_outcome_class: {
    reattempt: 4,
    address_update: 2,
    rto: 1,
    opt_out: 1,
  },
  by_active_language: {
    en: 5,
    hinglish: 2,
    hi: 1,
  },
};

const MOCK_LIST: OpsShipmentListResponse = {
  total: 1,
  page: 1,
  per_page: 25,
  items: [
    {
      awb: "DLVR9001",
      ndr_id: "ndr-9001",
      brand_name: "boAt",
      failure_reason: "CUSTOMER_NOT_REACHABLE",
      attempt_no: 1,
      cod_amount: 1299,
      original_pincode: "122001",
      city: "Gurugram",
      customer_masked_name: "A***",
      customer_masked_phone: "******4321",
      live_status: "NDR",
      live_payment_mode: "COD",
      conversation_id: "conv-9001",
      fsm_state: "AWAITING_USER_REPLY",
      outcome_class: null,
      handler_mode: "BOT",
      active_language: "en",
      turn_count: 1,
      estimated_cost_inr: 0.42,
      updated_at: "2026-12-23T10:00:00Z",
    },
  ],
};

function makeDetail(mode: "BOT" | "HUMAN", extraMsg = false): OpsShipmentDetailResponse {
  const messages: OpsMessageOut[] = [
    {
      id: "msg-1",
      direction: "OUTBOUND",
      sender: "BOT",
      masked_text: "Hi [NAME], when should we reattempt DLVR9001?",
      raw_text: null,
      detected_language: "en",
      detected_script: "latin",
      created_at: "2026-12-23T10:00:00Z",
    },
  ];
  if (extraMsg) {
    messages.push({
      id: "msg-2",
      direction: "OUTBOUND",
      sender: "OPS",
      masked_text: "Human agent checking slot availability now.",
      raw_text: null,
      detected_language: "en",
      detected_script: "latin",
      created_at: "2026-12-23T10:01:00Z",
    });
  }
  return {
    awb: "DLVR9001",
    ndr_id: "ndr-9001",
    brand_name: "boAt",
    failure_reason: "CUSTOMER_NOT_REACHABLE",
    attempt_no: 1,
    cod_amount: 1299,
    original_pincode: "122001",
    city: "Gurugram",
    customer_masked_name: "A***",
    customer_masked_phone: "******4321",
    original_address_masked: "[ORIG_ADDR], 122001",
    live_status: "NDR",
    live_payment_mode: "COD",
    live_pincode: "122001",
    scheduled_date: null,
    scheduled_slot: null,
    is_opted_out: false,
    conversation: {
      id: "conv-9001",
      fsm_state: "AWAITING_USER_REPLY",
      outcome_class: null,
      handler_mode: mode,
      active_language: "en",
      active_script: "latin",
      pending_action: null,
      turn_count: 1,
      reminder_sent_at: null,
      resolved_at: null,
      total_input_tokens: 120,
      total_output_tokens: 45,
      estimated_cost_inr: 0.42,
    },
    messages,
    events: [
      {
        id: 1,
        event_type: "NDR_INGESTED",
        actor: "SYSTEM",
        summary_masked: "Synced NDR DLVR9001",
        metadata_masked: { pincode: "122001" },
        created_at: "2026-12-23T09:59:00Z",
      },
      {
        id: 2,
        event_type: "TMS_WRITE_ATTEMPTED",
        actor: "BOT",
        summary_masked: "Attempted reattempt write on DLVR9001",
        metadata_masked: { idempotency_key_prefix: "abc123def456", http_status: 200 },
        created_at: "2026-12-23T10:00:30Z",
      },
    ],
    mutations: [],
  };
}

describe("OpsConsole", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders formatted KPIs, enforces takeover gating, and displays ordered audit timeline", async () => {
    const user = userEvent.setup();
    let currentMode: "BOT" | "HUMAN" = "BOT";
    let hasOpsMsg = false;

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/ops/metrics")) {
        return new Response(JSON.stringify(MOCK_METRICS), { status: 200 });
      }
      if (url.includes("/api/ops/shipments?")) {
        return new Response(JSON.stringify(MOCK_LIST), { status: 200 });
      }
      if (url.endsWith("/api/ops/shipments/DLVR9001")) {
        return new Response(JSON.stringify(makeDetail(currentMode, hasOpsMsg)), {
          status: 200,
        });
      }
      if (url.endsWith("/api/ops/conversations/conv-9001/takeover")) {
        currentMode = "HUMAN";
        return new Response(
          JSON.stringify({
            conversation_id: "conv-9001",
            awb: "DLVR9001",
            handler_mode: "HUMAN",
            fsm_state: "AWAITING_USER_REPLY",
          }),
          { status: 200 }
        );
      }
      if (
        url.endsWith("/api/ops/conversations/conv-9001/messages") &&
        init?.method === "POST"
      ) {
        hasOpsMsg = true;
        return new Response(
          JSON.stringify({
            id: "msg-2",
            conversation_id: "conv-9001",
            direction: "OUTBOUND",
            sender: "OPS",
            raw_text: "Human agent checking slot availability now.",
            masked_text: "Human agent checking slot availability now.",
            created_at: "2026-12-23T10:01:00Z",
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ detail: "Unexpected URL" }), {
        status: 404,
      });
    });

    render(<OpsConsole />);

    // Verify KPIs
    await waitFor(() => {
      expect(screen.getByText("75.0%")).toBeInTheDocument();
    });
    expect(screen.getByText("12.5%")).toBeInTheDocument();
    expect(screen.getByText("02:05")).toBeInTheDocument();
    expect(screen.getByText("₹2.08")).toBeInTheDocument();

    // Click shipment row to open detail workspace
    await user.click(screen.getByText("DLVR9001"));

    await waitFor(() => {
      expect(screen.getByText("Immutable Audit Timeline (2)")).toBeInTheDocument();
    });

    // Audit timeline order & masked metadata expansion
    const events = screen.getAllByRole("listitem");
    expect(events).toHaveLength(2);
    expect(events[0]).toHaveTextContent("NDR_INGESTED");
    expect(events[1]).toHaveTextContent("TMS_WRITE_ATTEMPTED");

    const metaButtons = screen.getAllByRole("button", { name: /metadata_masked/i });
    await user.click(metaButtons[1]);
    expect(screen.getByText(/abc123def456/)).toBeInTheDocument();

    // Ops composer is locked while in BOT mode
    const opsInput = screen.getByLabelText("Ops reply message");
    expect(opsInput).toBeDisabled();
    expect(screen.getByText("Click Take Over to reply manually")).toBeInTheDocument();

    // Click Take Over -> unlocks input -> sends manual reply
    await user.click(screen.getByRole("button", { name: /Take Over/i }));

    await waitFor(() => {
      expect(screen.getByText(/AI Paused — Human Ops in Control/i)).toBeInTheDocument();
      expect(screen.getByLabelText("Ops reply message")).toBeEnabled();
    });

    await user.type(
      screen.getByLabelText("Ops reply message"),
      "Human agent checking slot availability now."
    );
    await user.click(screen.getByRole("button", { name: /^Send$/i }));

    await waitFor(() => {
      expect(
        screen.getByText("Human agent checking slot availability now.")
      ).toBeInTheDocument();
    });

    const postMsgCall = fetchMock.mock.calls.find(
      ([u, i]) =>
        String(u).endsWith("/api/ops/conversations/conv-9001/messages") &&
        i?.method === "POST"
    );
    expect(postMsgCall).toBeDefined();
    expect(postMsgCall?.[1]?.body).toBe(
      JSON.stringify({ text: "Human agent checking slot availability now." })
    );
  });

  it("opens Brand Configs modal, loads brands, and persists updated brand policy", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/ops/metrics")) {
        return new Response(JSON.stringify(MOCK_METRICS), { status: 200 });
      }
      if (url.includes("/api/ops/shipments?")) {
        return new Response(JSON.stringify(MOCK_LIST), { status: 200 });
      }
      if (url.endsWith("/api/ops/brands") && (!init?.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                brand_name: "boAt",
                tone: "upbeat_helpful",
                allowed_actions: ["reattempt", "address", "payment_mode", "rto", "opt_out"],
                supported_languages: ["en", "hinglish", "hi", "ta"],
                default_language: "en",
                custom_rules: {},
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/api/ops/brands/boAt") && init?.method === "PUT") {
        return new Response(
          JSON.stringify({
            brand_name: "boAt",
            tone: "polite_crisp",
            allowed_actions: ["reattempt", "address", "payment_mode", "rto", "opt_out"],
            supported_languages: ["en", "hinglish", "hi", "ta"],
            default_language: "hinglish",
            custom_rules: {},
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ detail: "Unexpected URL" }), {
        status: 404,
      });
    });

    render(<OpsConsole />);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Brand Configs/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Brand Configs/i }));

    await waitFor(() => {
      expect(screen.getByText("Per-Brand Policy Configuration (G2)")).toBeInTheDocument();
    });

    await user.selectOptions(screen.getByLabelText("Brand Tone"), "polite_crisp");
    await user.selectOptions(
      screen.getByLabelText(/Default Opening Language/i),
      "hinglish"
    );
    await user.click(screen.getByRole("button", { name: /Save Brand Config/i }));

    await waitFor(() => {
      expect(screen.getByText("Saved configuration for boAt.")).toBeInTheDocument();
    });

    const putCall = fetchMock.mock.calls.find(
      ([u, i]) => String(u).endsWith("/api/ops/brands/boAt") && i?.method === "PUT"
    );
    expect(putCall).toBeDefined();
  });
});
