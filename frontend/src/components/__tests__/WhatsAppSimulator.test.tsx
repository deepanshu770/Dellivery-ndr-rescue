import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { WhatsAppSimulator } from "../WhatsAppSimulator";
import type {
  ChatSendMessageResponse,
  ChatStartResponse,
  OpsShipmentDetailResponse,
} from "@/lib/types";

const mockSearchParams = vi.fn(() => new URLSearchParams(""));

vi.mock("next/navigation", () => ({
  useSearchParams: () => mockSearchParams(),
}));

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

const MOCK_START: ChatStartResponse = {
  conversation_id: "conv-sim-1",
  awb: "DLVR5001",
  fsm_state: "AWAITING_USER_REPLY",
  outcome_class: null,
  handler_mode: "BOT",
  active_language: "en",
  active_script: "latin",
  created: true,
  messages: [
    {
      id: "m1",
      direction: "OUTBOUND",
      sender: "BOT",
      text: "Hello! Your boAt order DLVR5001 could not be delivered. When should we reattempt?",
      masked_text:
        "Hello! Your boAt order DLVR5001 could not be delivered. When should we reattempt?",
      created_at: "2026-12-23T10:00:00Z",
    },
  ],
  events: [
    {
      id: 1,
      event_type: "CONVERSATION_STARTED",
      actor: "BOT",
      summary_masked: "Started conversation for DLVR5001",
      metadata_masked: {},
      created_at: "2026-12-23T10:00:00Z",
    },
  ],
};

function makeDetail(
  fsmState: OpsShipmentDetailResponse["conversation"] extends infer T
    ? T extends { fsm_state: infer S }
      ? S
      : never
    : never,
  outcomeClass: "reattempt" | "opt_out" | null
): OpsShipmentDetailResponse {
  return {
    awb: "DLVR5001",
    ndr_id: "ndr-5001",
    brand_name: "boAt",
    failure_reason: "CUSTOMER_NOT_REACHABLE",
    attempt_no: 1,
    cod_amount: 999,
    original_pincode: "122001",
    city: "Gurugram",
    customer_masked_name: "R***",
    customer_masked_phone: "******1122",
    original_address_masked: "[ORIG_ADDR], 122001",
    live_status: outcomeClass === "reattempt" ? "REATTEMPT_SCHEDULED" : "NDR",
    live_payment_mode: "COD",
    live_pincode: "122001",
    scheduled_date: outcomeClass === "reattempt" ? "2026-12-24" : null,
    scheduled_slot: outcomeClass === "reattempt" ? "evening" : null,
    is_opted_out: outcomeClass === "opt_out",
    conversation: {
      id: "conv-sim-1",
      fsm_state: fsmState,
      outcome_class: outcomeClass,
      handler_mode: "BOT",
      active_language: "en",
      active_script: "latin",
      pending_action: null,
      turn_count: 1,
      reminder_sent_at: null,
      resolved_at: null,
      total_input_tokens: 90,
      total_output_tokens: 30,
      estimated_cost_inr: 0.12,
    },
    messages: [],
    events: [
      {
        id: 1,
        event_type: "CONVERSATION_STARTED",
        actor: "BOT",
        summary_masked: "Started conversation for DLVR5001",
        metadata_masked: {},
        created_at: "2026-12-23T10:00:00Z",
      },
    ],
    mutations: [],
  };
}

describe("WhatsAppSimulator", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("starts chat, guards against double-submit, updates inspector, and handles empty messages silently", async () => {
    mockSearchParams.mockReturnValue(new URLSearchParams(""));
    const user = userEvent.setup();
    let sendCallCount = 0;
    let resolveDeferredSend: ((res: Response) => void) | null = null;
    let currentState: "AWAITING_USER_REPLY" | "RESOLVED_REATTEMPT" | "CLOSED_OPT_OUT" =
      "AWAITING_USER_REPLY";
    let currentOutcome: "reattempt" | "opt_out" | null = null;

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = typeof input === "string" ? input : input.toString();

      if (url.includes("/api/ops/shipments?")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              total: 1,
              page: 1,
              per_page: 100,
              items: [
                {
                  awb: "DLVR5001",
                  ndr_id: "ndr-5001",
                  brand_name: "boAt",
                  failure_reason: "CUSTOMER_NOT_REACHABLE",
                  attempt_no: 1,
                  cod_amount: 999,
                  original_pincode: "122001",
                  city: "Gurugram",
                  customer_masked_name: "R***",
                  customer_masked_phone: "******1122",
                  live_status: "NDR",
                  live_payment_mode: "COD",
                  conversation_id: null,
                  fsm_state: null,
                  outcome_class: null,
                  handler_mode: null,
                  active_language: null,
                  turn_count: 0,
                  estimated_cost_inr: 0,
                  updated_at: "2026-12-23T10:00:00Z",
                },
              ],
            }),
            { status: 200 }
          )
        );
      }

      if (url.endsWith("/api/chat/conversations")) {
        return Promise.resolve(
          new Response(JSON.stringify(MOCK_START), { status: 200 })
        );
      }

      if (
        url.endsWith("/api/chat/conversations/conv-sim-1/messages") &&
        init?.method === "POST"
      ) {
        sendCallCount += 1;
        if (sendCallCount === 1) {
          return new Promise<Response>((resolve) => {
            resolveDeferredSend = resolve;
          });
        }
        // Second call simulates terminal state returning empty messages silently
        currentState = "CLOSED_OPT_OUT";
        currentOutcome = "opt_out";
        const emptyRes: ChatSendMessageResponse = {
          conversation_id: "conv-sim-1",
          awb: "DLVR5001",
          fsm_state: "CLOSED_OPT_OUT",
          outcome_class: "opt_out",
          handler_mode: "BOT",
          active_language: "en",
          active_script: "latin",
          new_messages: [],
          messages: [],
          events: [],
        };
        return Promise.resolve(
          new Response(JSON.stringify(emptyRes), { status: 200 })
        );
      }

      if (url.includes("/api/ops/shipments/DLVR5001")) {
        return Promise.resolve(
          new Response(JSON.stringify(makeDetail(currentState, currentOutcome)), {
            status: 200,
          })
        );
      }

      return Promise.resolve(
        new Response(JSON.stringify({ detail: "Not found" }), { status: 404 })
      );
    });

    render(<WhatsAppSimulator />);

    // Enter AWB and start conversation
    const awbInput = screen.getByLabelText("Manual AWB input");
    await user.type(awbInput, "DLVR5001");
    await user.click(screen.getByRole("button", { name: /Start \/ Resume Chat/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/Your boAt order DLVR5001 could not be delivered/i)
      ).toBeInTheDocument();
    });

    // Click demo chip to populate input
    await user.click(screen.getByRole("button", { name: /Tomorrow evening works/i }));
    const chatInput = screen.getByLabelText("Customer message input");
    expect(chatInput).toHaveValue("Tomorrow evening works");

    // Submit message and verify double-submit lock while in-flight
    const sendBtn = screen.getByLabelText("Send message");
    await user.click(sendBtn);
    expect(sendBtn).toBeDisabled();
    expect(screen.getByText("Typing...")).toBeInTheDocument();
    await user.click(sendBtn);
    expect(sendCallCount).toBe(1);

    // Resolve first bot turn
    currentState = "RESOLVED_REATTEMPT";
    currentOutcome = "reattempt";
    const firstTurnReply: ChatSendMessageResponse = {
      conversation_id: "conv-sim-1",
      awb: "DLVR5001",
      fsm_state: "RESOLVED_REATTEMPT",
      outcome_class: "reattempt",
      handler_mode: "BOT",
      active_language: "en",
      active_script: "latin",
      new_messages: [
        { text: "Confirmed! Reattempt scheduled for 2026-12-24 evening." },
      ],
      messages: [
        ...MOCK_START.messages,
        {
          id: "m2",
          direction: "INBOUND",
          sender: "CUSTOMER",
          text: "Tomorrow evening works",
          masked_text: "Tomorrow evening works",
          created_at: "2026-12-23T10:01:00Z",
        },
        {
          id: "m3",
          direction: "OUTBOUND",
          sender: "BOT",
          text: "Confirmed! Reattempt scheduled for 2026-12-24 evening.",
          masked_text: "Confirmed! Reattempt scheduled for 2026-12-24 evening.",
          created_at: "2026-12-23T10:01:01Z",
        },
      ],
      events: [
        ...MOCK_START.events,
        {
          id: 2,
          event_type: "TMS_WRITE_RECONCILED",
          actor: "TMS",
          summary_masked: "Reattempt reconciled for DLVR5001",
          metadata_masked: { slot: "evening" },
          created_at: "2026-12-23T10:01:01Z",
        },
      ],
    };
    resolveDeferredSend!(
      new Response(JSON.stringify(firstTurnReply), { status: 200 })
    );

    await waitFor(() => {
      expect(
        screen.getByText("Confirmed! Reattempt scheduled for 2026-12-24 evening.")
      ).toBeInTheDocument();
    });
    expect(screen.getByText("RESOLVED_REATTEMPT")).toBeInTheDocument();
    expect(screen.getByText("reattempt")).toBeInTheDocument();

    // Send another message that returns empty messages: [] -> no error banner shown
    await user.type(chatInput, "STOP");
    await user.click(sendBtn);

    await waitFor(() => {
      expect(screen.getByText("CLOSED_OPT_OUT")).toBeInTheDocument();
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("deep-links with ?awb= and displays unmasked customer name instead of [NAME_1]", async () => {
    mockSearchParams.mockReturnValue(new URLSearchParams("awb=DLVR5001"));

    const detailWithMessages = makeDetail("RESOLVED_REATTEMPT", "reattempt");
    detailWithMessages.messages = [
      {
        id: "m1",
        direction: "OUTBOUND",
        sender: "BOT",
        masked_text: "Hello [NAME_1], your order DLVR5001 is scheduled.",
        raw_text: "Hello Riya, your order DLVR5001 is scheduled.",
        detected_language: "en",
        detected_script: "latin",
        created_at: "2026-12-23T10:00:00Z",
      },
    ];

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/ops/shipments?")) {
        return Promise.resolve(
          new Response(JSON.stringify({ total: 0, page: 1, per_page: 100, items: [] }), {
            status: 200,
          })
        );
      }
      if (url.includes("/api/ops/shipments/DLVR5001?include_raw=true")) {
        return Promise.resolve(
          new Response(JSON.stringify(detailWithMessages), { status: 200 })
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ detail: "Not found" }), { status: 404 })
      );
    });

    render(<WhatsAppSimulator />);

    await waitFor(() => {
      expect(
        screen.getByText("Hello Riya, your order DLVR5001 is scheduled.")
      ).toBeInTheDocument();
    });
    expect(screen.queryByText(/\[NAME_1\]/)).not.toBeInTheDocument();
  });
});
