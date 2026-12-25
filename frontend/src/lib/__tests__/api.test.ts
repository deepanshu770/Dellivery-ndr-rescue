import { afterEach, describe, expect, it, vi } from "vitest";
import {
  fetchOpsShipments,
  releaseConversation,
  sendChatMessage,
  sendOpsMessage,
  serializeShipmentFilters,
  startChatConversation,
  syncOpsNdrs,
  takeoverConversation,
} from "../api";

describe("api client", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("serializes shipment filter query parameters cleanly", () => {
    const query = serializeShipmentFilters({
      awb: " DLVR1001 ",
      failure_reason: "ADDRESS_ISSUE",
      fsm_state: "AWAITING_USER_REPLY",
      outcome_class: "address_update",
      handler_mode: "HUMAN",
      brand_name: "boAt",
      language: "hinglish",
      page: 2,
      per_page: 50,
    });
    const params = new URLSearchParams(query.slice(1));
    expect(params.get("awb")).toBe("DLVR1001");
    expect(params.get("failure_reason")).toBe("ADDRESS_ISSUE");
    expect(params.get("fsm_state")).toBe("AWAITING_USER_REPLY");
    expect(params.get("outcome_class")).toBe("address_update");
    expect(params.get("handler_mode")).toBe("HUMAN");
    expect(params.get("brand_name")).toBe("boAt");
    expect(params.get("language")).toBe("hinglish");
    expect(params.get("page")).toBe("2");
    expect(params.get("per_page")).toBe("50");
  });

  it("passes serialized filters to GET /api/ops/shipments", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({ total: 0, page: 1, per_page: 25, items: [] }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    const res = await fetchOpsShipments(
      { failure_reason: "COD_NOT_READY", handler_mode: "BOT", page: 1 },
      { baseUrl: "http://localhost:8000" }
    );

    expect(res.ok).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [calledUrl, calledInit] = fetchMock.mock.calls[0];
    expect(calledUrl).toBe(
      "http://localhost:8000/api/ops/shipments?failure_reason=COD_NOT_READY&handler_mode=BOT&page=1"
    );
    expect(calledInit?.method).toBe("GET");
  });

  it("parses FastAPI 404, 422, and 500 errors without throwing", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Shipment not found" }), {
          status: 404,
        })
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: [{ loc: ["body", "text"], msg: "Field required" }],
          }),
          { status: 422 }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Internal server error" }), {
          status: 500,
        })
      );

    const r404 = await fetchOpsShipments(undefined, {
      baseUrl: "http://localhost:8000",
    });
    expect(r404.ok).toBe(false);
    if (!r404.ok) {
      expect(r404.status).toBe(404);
      expect(r404.error.message).toBe("Shipment not found");
    }

    const r422 = await sendOpsMessage("conv-1", "", {
      baseUrl: "http://localhost:8000",
    });
    expect(r422.ok).toBe(false);
    if (!r422.ok) {
      expect(r422.status).toBe(422);
      expect(r422.error.message).toContain("text: Field required");
    }

    const r500 = await syncOpsNdrs({}, { baseUrl: "http://localhost:8000" });
    expect(r500.ok).toBe(false);
    if (!r500.ok) {
      expect(r500.status).toBe(500);
      expect(r500.error.message).toBe("Internal server error");
    }
  });

  it("sends exact payloads for takeover, release, ops messages, and chat routes", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ ok: true }), { status: 200 })
    );

    await takeoverConversation("conv-123", { baseUrl: "http://localhost:8000" });
    await releaseConversation("conv-123", { baseUrl: "http://localhost:8000" });
    await sendOpsMessage("conv-123", "Please confirm tomorrow morning", {
      baseUrl: "http://localhost:8000",
    });
    await startChatConversation("DLVR0001", { baseUrl: "http://localhost:8000" });
    await sendChatMessage("conv-123", "Tomorrow evening works", {
      baseUrl: "http://localhost:8000",
    });

    expect(fetchMock).toHaveBeenCalledTimes(5);
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://localhost:8000/api/ops/conversations/conv-123/takeover"
    );
    expect(fetchMock.mock.calls[1][0]).toBe(
      "http://localhost:8000/api/ops/conversations/conv-123/release"
    );
    expect(fetchMock.mock.calls[2][0]).toBe(
      "http://localhost:8000/api/ops/conversations/conv-123/messages"
    );
    expect(fetchMock.mock.calls[2][1]?.body).toBe(
      JSON.stringify({ text: "Please confirm tomorrow morning" })
    );
    expect(fetchMock.mock.calls[3][0]).toBe(
      "http://localhost:8000/api/chat/conversations"
    );
    expect(fetchMock.mock.calls[3][1]?.body).toBe(
      JSON.stringify({ awb: "DLVR0001" })
    );
    expect(fetchMock.mock.calls[4][0]).toBe(
      "http://localhost:8000/api/chat/conversations/conv-123/messages"
    );
    expect(fetchMock.mock.calls[4][1]?.body).toBe(
      JSON.stringify({ text: "Tomorrow evening works" })
    );
  });
});
