#!/usr/bin/env python3
"""
Empirical TMS Sandbox Probe for Dellivery NDR Rescue.
Strictly enforces >= 2.5s spacing between all HTTP requests (<= 24 RPM).
Stores tenant credentials in .env.local (never printed to stdout or docs).
Saves sanitized HTTP probe trace to data/pilot_pack/tms_probe_log.json.
"""

import json
import os
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

BASE_URL = "https://d2fx6o52qv8n2b.cloudfront.net"
MIN_INTERVAL_SEC = 2.6
BASE_DIR = Path(__file__).resolve().parents[2]
ENV_PATH = BASE_DIR / ".env.local"
DOCS_DIR = BASE_DIR / "data" / "pilot_pack"
LOG_PATH = DOCS_DIR / "tms_probe_log.json"

IST = ZoneInfo("Asia/Kolkata")


class RateLimitedProbeClient:
    def __init__(self, base_url: str, min_interval: float = MIN_INTERVAL_SEC):
        self.base_url = base_url.rstrip("/")
        self.min_interval = min_interval
        self.last_request_ts = 0.0
        self.logs: list[dict] = []
        self.secret_values: list[str] = []

    def register_secret(self, value: str | None) -> None:
        if value and len(value) > 4:
            self.secret_values.append(value)

    def _sanitize(self, obj):
        text = json.dumps(obj, ensure_ascii=False) if not isinstance(obj, str) else obj
        for s in self.secret_values:
            text = text.replace(s, "[REDACTED_KEY]")
        return text

    def request(
        self,
        label: str,
        method: str,
        path: str,
        headers: dict | None = None,
        json_body: dict | None = None,
        retry_5xx: int = 2,
    ) -> tuple[int, dict, object]:
        url = f"{self.base_url}{path}"
        attempts = 0
        while True:
            elapsed = time.monotonic() - self.last_request_ts
            if self.last_request_ts > 0 and elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)

            t0 = time.monotonic()
            resp = requests.request(
                method=method,
                url=url,
                headers=headers or {},
                json=json_body,
                timeout=30,
            )
            self.last_request_ts = time.monotonic()
            latency_ms = round((self.last_request_ts - t0) * 1000, 1)

            try:
                parsed_body = resp.json()
            except Exception:
                parsed_body = resp.text[:1500]

            sanitized_headers = {}
            for k, v in resp.headers.items():
                sanitized_headers[k] = self._sanitize(v)

            sanitized_req_headers = {
                k: ("[REDACTED_KEY]" if k.lower() in {"authorization", "x-api-key"} and v else v)
                for k, v in (headers or {}).items()
            }

            entry = {
                "label": label,
                "attempt": attempts + 1,
                "timestamp_utc": datetime.utcnow().isoformat() + "Z",
                "method": method,
                "path": path,
                "request_headers": sanitized_req_headers,
                "request_body": json_body,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "response_headers": sanitized_headers,
                "response_body": json.loads(self._sanitize(parsed_body))
                if isinstance(parsed_body, (dict, list))
                else self._sanitize(parsed_body),
            }
            self.logs.append(entry)
            print(f"[{len(self.logs):02d}] {label}: {method} {path} -> {resp.status_code} ({latency_ms}ms)")

            if resp.status_code >= 500 and attempts < retry_5xx:
                attempts += 1
                continue

            return resp.status_code, dict(resp.headers), parsed_body


def load_env_local() -> dict[str, str]:
    data = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip()
    return data


def save_env_local(data: dict[str, str]) -> None:
    lines = [f"{k}={v}" for k, v in data.items()]
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(ENV_PATH, 0o600)


def find_valid_date_and_sunday() -> tuple[str, str, str]:
    today = datetime.now(IST).date()
    valid_date = None
    for offset in range(1, 4):
        d = today + timedelta(days=offset)
        if d.weekday() != 6:  # not Sunday
            valid_date = d.isoformat()
            break
    if not valid_date:
        valid_date = today.isoformat()

    # Find upcoming Sunday (could be > 3 days ahead; we also test > 3 days ahead separately)
    days_until_sunday = (6 - today.weekday()) % 7
    if days_until_sunday == 0:
        days_until_sunday = 7
    next_sunday = (today + timedelta(days=days_until_sunday)).isoformat()
    too_far_date = (today + timedelta(days=5)).isoformat()
    return valid_date, next_sunday, too_far_date


def main():
    client = RateLimitedProbeClient(BASE_URL)
    env = load_env_local()

    # 1. Check OpenAPI / Swagger / Docs endpoints
    for doc_path in ["/openapi.json", "/docs", "/swagger.json"]:
        status, headers, body = client.request(f"doc_check_{doc_path}", "GET", doc_path)
        if status == 200 and doc_path == "/openapi.json" and isinstance(body, dict):
            (DOCS_DIR / "tms_docs_raw.json").write_text(
                json.dumps(body, indent=2), encoding="utf-8"
            )

    # 2. Create or reuse tenant key
    api_key = env.get("TMS_API_KEY")
    if not api_key:
        status, headers, body = client.request(
            "create_tenant",
            "POST",
            "/v1/sandbox/tenants",
            headers={"Content-Type": "application/json"},
            json_body={"name": "dellivery-fde-discovery"},
        )
        if status in (200, 201) and isinstance(body, dict):
            # Find key field dynamically
            api_key = body.get("api_key") or body.get("key") or body.get("token")
            client.register_secret(api_key)
            tenant_id = body.get("tenant_id") or body.get("id") or ""
            prefix = body.get("prefix") or body.get("awb_prefix") or ""
            env["TMS_BASE_URL"] = BASE_URL
            if api_key:
                env["TMS_API_KEY"] = str(api_key)
            if tenant_id:
                env["TMS_TENANT_ID"] = str(tenant_id)
            if prefix:
                env["TMS_PREFIX"] = str(prefix)
            # Save raw tenant response keys (without value) to env comments or just save key/id
            save_env_local(env)
            print("Saved tenant credentials to .env.local (key hidden).")
        else:
            print(f"FAILED to create tenant: status={status}")
            LOG_PATH.write_text(json.dumps(client.logs, indent=2), encoding="utf-8")
            return
    else:
        print("Reusing existing TMS_API_KEY from .env.local")

    client.register_secret(api_key)
    auth_headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    # 3. Auth mechanism probes
    client.request("auth_missing", "GET", "/v1/ndr?page=1&per_page=1")
    client.request(
        "auth_invalid_bearer",
        "GET",
        "/v1/ndr?page=1&per_page=1",
        headers={"Authorization": "Bearer invalid_probe_token_123"},
    )
    client.request(
        "auth_x_api_key_header",
        "GET",
        "/v1/ndr?page=1&per_page=1",
        headers={"X-API-Key": api_key},
    )
    client.request("auth_valid_bearer", "GET", "/v1/ndr?page=1&per_page=1", headers=auth_headers)

    # 4. Read endpoints & pagination probes
    client.request("ndr_list_defaults", "GET", "/v1/ndr", headers=auth_headers)
    st, _, open_p1 = client.request(
        "ndr_list_open_p1_50", "GET", "/v1/ndr?status=open&page=1&per_page=50", headers=auth_headers
    )
    client.request(
        "ndr_list_open_per_page_100",
        "GET",
        "/v1/ndr?status=open&page=1&per_page=100",
        headers=auth_headers,
    )
    client.request(
        "ndr_list_open_last_page_40",
        "GET",
        "/v1/ndr?status=open&page=40&per_page=50",
        headers=auth_headers,
    )
    client.request(
        "ndr_list_open_beyond_last_41",
        "GET",
        "/v1/ndr?status=open&page=41&per_page=50",
        headers=auth_headers,
    )
    client.request(
        "ndr_list_closed_p1", "GET", "/v1/ndr?status=closed&page=1&per_page=50", headers=auth_headers
    )

    sample_awb = None
    if isinstance(open_p1, dict):
        items = open_p1.get("items") or open_p1.get("data") or open_p1.get("events") or []
        if items and isinstance(items, list):
            sample_awb = items[0].get("awb")

    if sample_awb:
        client.request("ndr_filter_by_awb", "GET", f"/v1/ndr?awb={sample_awb}", headers=auth_headers)
        client.request("shipment_get_sample", "GET", f"/v1/shipments/{sample_awb}", headers=auth_headers)

    client.request("shipment_get_404", "GET", "/v1/shipments/NONEXISTENTAWB999", headers=auth_headers)

    # 5. Pincode probes
    client.request("pincode_valid_560038", "GET", "/v1/pincodes/560038", headers=auth_headers)
    client.request("pincode_unserviceable_999999", "GET", "/v1/pincodes/999999", headers=auth_headers)
    client.request("pincode_malformed_abc", "GET", "/v1/pincodes/abc", headers=auth_headers)

    # 6. Create 4 fresh sandbox NDRs for write & idempotency tests
    test_awbs = {}
    for key, payload in [
        ("awb1", {"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en", "customer_name": "Probe Test A"}),
        ("awb2", {"reason_code": "ADDRESS_ISSUE", "language": "en", "customer_name": "Probe Test B"}),
        ("awb3", {"reason_code": "COD_NOT_READY", "language": "en", "customer_name": "Probe Test C"}),
        ("awb4", {"reason_code": "CUSTOMER_REFUSED", "language": "en", "customer_name": "Probe Test D"}),
    ]:
        st, _, body = client.request(
            f"sandbox_create_{key}", "POST", "/v1/sandbox/ndr", headers=auth_headers, json_body=payload
        )
        if st in (200, 201) and isinstance(body, dict):
            awb_val = body.get("awb") or (body.get("ndr") or {}).get("awb")
            test_awbs[key] = awb_val

    awb1 = test_awbs.get("awb1")
    awb2 = test_awbs.get("awb2")
    awb3 = test_awbs.get("awb3")
    awb4 = test_awbs.get("awb4")

    valid_date, next_sunday, too_far_date = find_valid_date_and_sunday()

    if awb1:
        client.request("shipment_awb1_before", "GET", f"/v1/shipments/{awb1}", headers=auth_headers)

        # 7. Validation errors
        client.request(
            "err_reattempt_bad_slot",
            "POST",
            f"/v1/shipments/{awb1}/reattempt",
            headers=auth_headers,
            json_body={"date": valid_date, "slot": "midnight", "note": "bad slot"},
        )
        client.request(
            "err_reattempt_sunday",
            "POST",
            f"/v1/shipments/{awb1}/reattempt",
            headers=auth_headers,
            json_body={"date": next_sunday, "slot": "morning", "note": "sunday test"},
        )
        client.request(
            "err_reattempt_too_far",
            "POST",
            f"/v1/shipments/{awb1}/reattempt",
            headers=auth_headers,
            json_body={"date": too_far_date, "slot": "morning", "note": "too far test"},
        )
        client.request(
            "err_reattempt_empty_body",
            "POST",
            f"/v1/shipments/{awb1}/reattempt",
            headers=auth_headers,
            json_body={},
        )
        client.request(
            "err_address_bad_pincode",
            "POST",
            f"/v1/shipments/{awb1}/address",
            headers=auth_headers,
            json_body={"line1": "1 Test Rd", "landmark": "Gate", "city": "Bengaluru", "pincode": "999999"},
        )
        client.request(
            "err_payment_mode_invalid",
            "POST",
            f"/v1/shipments/{awb1}/payment-mode",
            headers=auth_headers,
            json_body={"mode": "cash"},
        )

        # 8a. Idempotency test WITHOUT Idempotency-Key
        payload_no_idem = {"date": valid_date, "slot": "morning", "note": "no-idem test"}
        client.request(
            "reattempt_no_idem_1",
            "POST",
            f"/v1/shipments/{awb1}/reattempt",
            headers=auth_headers,
            json_body=payload_no_idem,
        )
        client.request(
            "reattempt_no_idem_2",
            "POST",
            f"/v1/shipments/{awb1}/reattempt",
            headers=auth_headers,
            json_body=payload_no_idem,
        )
        client.request("shipment_awb1_after_no_idem", "GET", f"/v1/shipments/{awb1}", headers=auth_headers)

    # 8b. Idempotency test WITH Idempotency-Key on awb2
    if awb2:
        idem_key = f"probe-{uuid.uuid4()}"
        idem_headers = {**auth_headers, "Idempotency-Key": idem_key}
        payload_idem = {"date": valid_date, "slot": "afternoon", "note": "with-idem test"}
        client.request(
            "reattempt_with_idem_1",
            "POST",
            f"/v1/shipments/{awb2}/reattempt",
            headers=idem_headers,
            json_body=payload_idem,
        )
        client.request(
            "reattempt_with_idem_2_same_payload",
            "POST",
            f"/v1/shipments/{awb2}/reattempt",
            headers=idem_headers,
            json_body=payload_idem,
        )
        client.request(
            "reattempt_with_idem_3_diff_payload",
            "POST",
            f"/v1/shipments/{awb2}/reattempt",
            headers=idem_headers,
            json_body={"date": valid_date, "slot": "evening", "note": "diff payload"},
        )
        client.request("shipment_awb2_after_reattempt", "GET", f"/v1/shipments/{awb2}", headers=auth_headers)

        # 9a. Valid address update on awb2
        client.request(
            "address_valid_update",
            "POST",
            f"/v1/shipments/{awb2}/address",
            headers={**auth_headers, "Idempotency-Key": f"probe-addr-{uuid.uuid4()}"},
            json_body={
                "line1": "Flat 101, Probe Residency",
                "landmark": "Near Metro Gate",
                "city": "Bengaluru",
                "pincode": "560038",
            },
        )
        client.request("shipment_awb2_after_address", "GET", f"/v1/shipments/{awb2}", headers=auth_headers)

    # 9b. Valid payment-mode + opt-out on awb3
    if awb3:
        client.request(
            "payment_mode_prepaid",
            "POST",
            f"/v1/shipments/{awb3}/payment-mode",
            headers={**auth_headers, "Idempotency-Key": f"probe-pm-{uuid.uuid4()}"},
            json_body={"mode": "prepaid"},
        )
        client.request("shipment_awb3_after_prepaid", "GET", f"/v1/shipments/{awb3}", headers=auth_headers)
        client.request(
            "opt_out_awb3",
            "POST",
            f"/v1/shipments/{awb3}/opt-out",
            headers={**auth_headers, "Idempotency-Key": f"probe-opt-{uuid.uuid4()}"},
            json_body={},
        )
        client.request("shipment_awb3_after_optout", "GET", f"/v1/shipments/{awb3}", headers=auth_headers)
        client.request("ndr_awb3_after_optout", "GET", f"/v1/ndr?awb={awb3}", headers=auth_headers)

    # 9c. Valid RTO on awb4
    if awb4:
        client.request(
            "rto_awb4",
            "POST",
            f"/v1/shipments/{awb4}/rto",
            headers={**auth_headers, "Idempotency-Key": f"probe-rto-{uuid.uuid4()}"},
            json_body={"reason": "Customer confirmed never ordered"},
        )
        client.request("shipment_awb4_after_rto", "GET", f"/v1/shipments/{awb4}", headers=auth_headers)
        client.request("ndr_awb4_after_rto", "GET", f"/v1/ndr?awb={awb4}", headers=auth_headers)

    # 9d. Webhook validation check (empty body)
    client.request(
        "webhook_validation_check",
        "POST",
        "/v1/webhooks",
        headers=auth_headers,
        json_body={},
    )

    # Save sanitized logs (keep large list payloads summarized if huge, else full)
    compact_logs = []
    for entry in client.logs:
        e = dict(entry)
        rb = e.get("response_body")
        if isinstance(rb, dict):
            # Truncate huge items arrays in log file while preserving full metadata + first 2 items
            for list_key in ("items", "events", "data", "ndrs"):
                if isinstance(rb.get(list_key), list) and len(rb[list_key]) > 2:
                    rb = dict(rb)
                    rb[f"{list_key}_count"] = len(rb[list_key])
                    rb[list_key] = rb[list_key][:2]
                    e["response_body"] = rb
        compact_logs.append(e)

    LOG_PATH.write_text(json.dumps(compact_logs, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nProbe complete. {len(client.logs)} requests logged to {LOG_PATH}")


if __name__ == "__main__":
    main()
