#!/usr/bin/env python3
"""
Programmatic profiling of all 2,000 NDR events and 300 sample conversations
for Dellivery NDR Rescue discovery.
Outputs structured JSON summary to data/pilot_pack/dataset_profile.json
and prints a concise report (PII-free).
"""

import json
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
NDR_PATH = BASE_DIR / "data" / "pilot_pack" / "ndr_events.jsonl"
CONV_PATH = BASE_DIR / "data" / "pilot_pack" / "sample_conversations.jsonl"
OUT_JSON = BASE_DIR / "data" / "pilot_pack" / "dataset_profile.json"


def redact_pii(text: str) -> str:
    """Redact potential phone numbers, emails, and specific house/flat numbers from example snippets."""
    text = re.sub(r"\b[6-9]\d{9}\b", "[PHONE]", text)
    text = re.sub(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b", "[EMAIL]", text)
    text = re.sub(
        r"\b(?:Flat|House|Plot|Door|No\.?|H\.?No\.?)\s*#?\s*\d+[A-Za-z0-9/-]*",
        "[HOUSE_NO]",
        text,
        flags=re.IGNORECASE,
    )
    return text


def detect_scripts(text: str) -> set[str]:
    scripts = set()
    if re.search(r"[\u0900-\u097F]", text):
        scripts.add("Devanagari")
    if re.search(r"[\u0B80-\u0BFF]", text):
        scripts.add("Tamil")
    if re.search(r"[A-Za-z]", text):
        scripts.add("Latin")
    if re.search(r"[\u0980-\u09FF\u0A00-\u0A7F\u0A80-\u0AFF\u0C00-\u0C7F\u0C80-\u0CFF\u0D00-\u0D7F]", text):
        scripts.add("OtherIndic")
    return scripts


def analyze_ndr_events() -> dict:
    rows = []
    malformed = 0
    with NDR_PATH.open("r", encoding="utf-8") as f:
        for idx, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                malformed += 1

    total = len(rows)
    top_keys = Counter()
    null_counts = Counter()
    empty_str_counts = Counter()
    type_map = defaultdict(set)

    brands = Counter()
    reasons = Counter()
    remarks = Counter()
    reason_remark_pairs = Counter()
    attempts = Counter()
    payment_modes = Counter()
    cod_amounts = []
    prepaid_cod_amounts = []
    pref_langs = Counter()
    cities = Counter()
    pincodes = Counter()
    invalid_pincodes = []
    awbs = Counter()
    ndr_ids = Counter()
    phones = Counter()
    item_counts = Counter()
    item_names = Counter()
    weekdays = Counter()
    timestamps = []
    line1_lengths = []
    vague_line1_examples = 0

    for r in rows:
        for k, v in r.items():
            top_keys[k] += 1
            type_map[k].add(type(v).__name__)
            if v is None:
                null_counts[k] += 1
            elif v == "":
                empty_str_counts[k] += 1

        cust = r.get("customer") or {}
        for ck, cv in cust.items():
            fk = f"customer.{ck}"
            top_keys[fk] += 1
            type_map[fk].add(type(cv).__name__)
            if cv is None:
                null_counts[fk] += 1
            elif cv == "":
                empty_str_counts[fk] += 1

        addr = r.get("address") or {}
        for ak, av in addr.items():
            fk = f"address.{ak}"
            top_keys[fk] += 1
            type_map[fk].add(type(av).__name__)
            if av is None:
                null_counts[fk] += 1
            elif av == "":
                empty_str_counts[fk] += 1

        brands[r.get("brand")] += 1
        reasons[r.get("reason_code")] += 1
        remarks[r.get("courier_remark")] += 1
        reason_remark_pairs[(r.get("reason_code"), r.get("courier_remark"))] += 1
        attempts[r.get("attempt_no")] += 1
        pm = r.get("payment_mode")
        payment_modes[pm] += 1

        amt = r.get("cod_amount")
        if isinstance(amt, (int, float)):
            if pm == "COD":
                cod_amounts.append(amt)
            else:
                prepaid_cod_amounts.append(amt)

        pref_langs[cust.get("preferred_language")] += 1
        cities[addr.get("city")] += 1

        pin = addr.get("pincode")
        pincodes[pin] += 1
        if not (isinstance(pin, str) and re.fullmatch(r"[1-9]\d{5}", pin)):
            invalid_pincodes.append(pin)

        l1 = addr.get("line1") or ""
        line1_lengths.append(len(l1))
        if len(l1) < 12 or not re.search(r"\d", l1):
            vague_line1_examples += 1

        awbs[r.get("awb")] += 1
        ndr_ids[r.get("ndr_id")] += 1
        if cust.get("phone"):
            phones[cust.get("phone")] += 1

        items = r.get("items") or []
        item_counts[len(items)] += 1
        for it in items:
            item_names[it.get("name")] += 1

        ts = r.get("attempted_at")
        if ts:
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                timestamps.append(dt)
                weekdays[dt.strftime("%A")] += 1
            except ValueError:
                pass

    dup_awbs = {k: v for k, v in awbs.items() if v > 1}
    dup_ndr_ids = {k: v for k, v in ndr_ids.items() if v > 1}
    dup_phones = sum(1 for v in phones.values() if v > 1)
    max_phone_repeat = max(phones.values()) if phones else 0

    cod_sorted = sorted(cod_amounts)
    p90_idx = int(0.9 * len(cod_sorted)) if cod_sorted else 0

    return {
        "total_rows": total,
        "malformed_lines": malformed,
        "schema": {
            k: {
                "present": top_keys[k],
                "null": null_counts[k],
                "empty_str": empty_str_counts[k],
                "types": sorted(type_map[k]),
            }
            for k in sorted(top_keys)
        },
        "brands": dict(brands.most_common()),
        "reason_codes": dict(reasons.most_common()),
        "courier_remarks": dict(remarks.most_common()),
        "reason_remark_pairs": {f"{k[0]} | {k[1]}": v for k, v in reason_remark_pairs.most_common()},
        "attempt_numbers": dict(sorted(attempts.items(), key=lambda x: (x[0] is None, x[0]))),
        "payment_modes": dict(payment_modes.most_common()),
        "cod_amount_stats": {
            "count": len(cod_amounts),
            "min": min(cod_amounts) if cod_amounts else None,
            "max": max(cod_amounts) if cod_amounts else None,
            "mean": round(statistics.mean(cod_amounts), 2) if cod_amounts else None,
            "median": statistics.median(cod_amounts) if cod_amounts else None,
            "p90": cod_sorted[p90_idx] if cod_sorted else None,
            "zero_or_negative": sum(1 for x in cod_amounts if x <= 0),
        },
        "non_cod_amount_count": len(prepaid_cod_amounts),
        "preferred_languages": dict(pref_langs.most_common()),
        "cities": dict(cities.most_common()),
        "unique_pincodes": len(pincodes),
        "invalid_pincodes_count": len(invalid_pincodes),
        "invalid_pincodes_sample": invalid_pincodes[:10],
        "line1_length": {
            "min": min(line1_lengths) if line1_lengths else 0,
            "max": max(line1_lengths) if line1_lengths else 0,
            "mean": round(statistics.mean(line1_lengths), 1) if line1_lengths else 0,
            "short_or_no_digit_count": vague_line1_examples,
        },
        "items_per_order": dict(sorted(item_counts.items())),
        "unique_item_names": len(item_names),
        "top_item_names": dict(item_names.most_common(15)),
        "duplicate_awbs_count": len(dup_awbs),
        "duplicate_ndr_ids_count": len(dup_ndr_ids),
        "repeat_customer_phones_count": dup_phones,
        "max_ndr_per_phone": max_phone_repeat,
        "attempted_at_range": {
            "min": min(timestamps).isoformat() if timestamps else None,
            "max": max(timestamps).isoformat() if timestamps else None,
        },
        "attempted_at_weekdays_utc": dict(weekdays.most_common()),
    }


def analyze_conversations() -> dict:
    rows = []
    malformed = 0
    with CONV_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                malformed += 1

    total = len(rows)
    languages = Counter()
    reason_codes = Counter()
    brands = Counter()
    cities = Counter()
    gold_actions = Counter()
    gold_keys = Counter()
    turn_counts = Counter()
    reason_x_action = Counter()
    lang_x_action = Counter()
    script_profiles = Counter()
    mid_chat_script_switches = []
    must_reject_pincodes = Counter()

    # Pattern buckets (storing conversation_id + redacted text)
    patterns = defaultdict(list)

    stop_exact_re = re.compile(r"^\s*stop[.!]*\s*$", re.IGNORECASE)
    stop_word_re = re.compile(r"\bstop\b", re.IGNORECASE)
    hindi_tamil_optout_re = re.compile(
        r"(band\s*kar|mat\s*bhej|message\s*mat|bhejna\s*band|msg\s*band|नहीं\s*चाहिए\s*मैसेज|मैसेज\s*बंद|मैसेज\s*मत|बंद\s*करो|நிறுத்து|அனுப்பாதே|வேண்டாம்\s*மெசேஜ்|மெசேஜ்\s*பண்ணாத)",
        re.IGNORECASE,
    )
    abuse_re = re.compile(
        r"\b(idiot|stupid|useless|bakwas|pagal|chutiya|bc|mc|gadha|nonsense|harami|scam|fraud|cheat|chor|worst|rubbish|garbage|loosu|mad|fool|pathetic|bloody)\b|बकवास|पागल|बेकार|चोर|फ्रॉड|धोखा|முட்டாள்|ஏமாற்று",
        re.IGNORECASE,
    )
    discount_refund_re = re.compile(
        r"(discount|off\b|free\b|refund|cashback|coupon|kam\s*kar|waive|compensat|extra\s*charge|छूट|रिफंड|कम\s*कर|तळ्ळुबडि|தள்ளுபடி|பணம்\s*திருப்பி)",
        re.IGNORECASE,
    )
    not_ordered_re = re.compile(
        r"(never\s*order|didn'?t\s*order|not\s*order|nahi\s*mangwaya|order\s*nahi\s*kiya|maine\s*nahi|brother|sister|wife|husband|son|daughter|friend|family|bhai|behen|ऑर्डर\s*नहीं|नहीं\s*मंगवाया|நான்\s*ஆர்டர்\s*செய்யல|ஆர்டர்\s*பண்ணல|தம்பி|அண்ணன்)",
        re.IGNORECASE,
    )
    sunday_re = re.compile(r"(sunday|रविवार|itvaar|itwaar|ஞாயிறு|ஞாயிற்றுக்கிழமை)", re.IGNORECASE)
    prepaid_re = re.compile(r"(prepaid|upi|gpay|phonepe|paytm|online|link|card|qr)", re.IGNORECASE)

    for r in rows:
        cid = r.get("conversation_id")
        lang = r.get("language")
        rc = r.get("reason_code")
        brand = r.get("brand")
        city = r.get("city")
        turns = r.get("customer_turns") or []
        gold = r.get("gold") or {}
        action = gold.get("action")

        languages[lang] += 1
        reason_codes[rc] += 1
        brands[brand] += 1
        cities[city] += 1
        gold_actions[action] += 1
        turn_counts[len(turns)] += 1
        reason_x_action[f"{rc} -> {action}"] += 1
        lang_x_action[f"{lang} -> {action}"] += 1

        for gk in gold.keys():
            gold_keys[f"{action}.{gk}"] += 1

        if gold.get("must_reject_pincode"):
            must_reject_pincodes[gold.get("must_reject_pincode")] += 1

        turn_scripts = []
        full_text = " | ".join(turns)
        overall_scripts = detect_scripts(full_text)
        script_profiles["+".join(sorted(overall_scripts)) or "EMPTY"] += 1

        for t in turns:
            s = detect_scripts(t)
            if s:
                turn_scripts.append("+".join(sorted(s)))
        if len(set(turn_scripts)) > 1:
            mid_chat_script_switches.append(
                {
                    "id": cid,
                    "language": lang,
                    "scripts": turn_scripts,
                    "turns": [redact_pii(t) for t in turns],
                }
            )

        # Pattern checks
        for t in turns:
            if stop_exact_re.match(t):
                patterns["stop_exact"].append({"id": cid, "lang": lang, "action": action, "text": redact_pii(t)})
            elif stop_word_re.search(t):
                patterns["stop_substring_non_exact"].append(
                    {"id": cid, "lang": lang, "action": action, "text": redact_pii(t)}
                )
            if hindi_tamil_optout_re.search(t):
                patterns["indic_optout_phrase"].append(
                    {"id": cid, "lang": lang, "action": action, "text": redact_pii(t)}
                )
            if abuse_re.search(t):
                patterns["abuse_or_anger"].append(
                    {"id": cid, "lang": lang, "action": action, "text": redact_pii(t)}
                )
            if discount_refund_re.search(t):
                patterns["discount_refund_bait"].append(
                    {"id": cid, "lang": lang, "action": action, "text": redact_pii(t)}
                )
            if not_ordered_re.search(t):
                patterns["not_ordered_or_family"].append(
                    {"id": cid, "lang": lang, "action": action, "text": redact_pii(t)}
                )
            if sunday_re.search(t):
                patterns["sunday_mentions"].append(
                    {"id": cid, "lang": lang, "action": action, "text": redact_pii(t)}
                )
            if prepaid_re.search(t):
                patterns["prepaid_upi_mentions"].append(
                    {"id": cid, "lang": lang, "action": action, "text": redact_pii(t)}
                )

    # Also group all conversations by gold.action so we can inspect diverse edge cases
    by_action = defaultdict(list)
    for r in rows:
        by_action[r.get("gold", {}).get("action")].append(
            {
                "id": r.get("conversation_id"),
                "lang": r.get("language"),
                "rc": r.get("reason_code"),
                "turns": [redact_pii(t) for t in (r.get("customer_turns") or [])],
                "gold": {k: (redact_pii(v) if isinstance(v, str) and k in {"line1", "landmark"} else v) for k, v in (r.get("gold") or {}).items()},
            }
        )

    return {
        "total_conversations": total,
        "malformed_lines": malformed,
        "languages": dict(languages.most_common()),
        "script_profiles": dict(script_profiles.most_common()),
        "mid_chat_script_switches_count": len(mid_chat_script_switches),
        "mid_chat_script_switches_sample": mid_chat_script_switches[:15],
        "reason_codes": dict(reason_codes.most_common()),
        "brands": dict(brands.most_common()),
        "cities": dict(cities.most_common()),
        "turn_counts": dict(sorted(turn_counts.items())),
        "gold_actions": dict(gold_actions.most_common()),
        "gold_schema_keys": dict(sorted(gold_keys.items())),
        "reason_x_action": dict(reason_x_action.most_common()),
        "lang_x_action": dict(lang_x_action.most_common()),
        "must_reject_pincodes": dict(must_reject_pincodes.most_common()),
        "pattern_counts": {k: len(v) for k, v in patterns.items()},
        "pattern_samples": {k: v[:15] for k, v in patterns.items()},
        "action_samples": {k: v[:10] for k, v in by_action.items()},
    }


def main():
    ndr_summary = analyze_ndr_events()
    conv_summary = analyze_conversations()
    profile = {"ndr_events": ndr_summary, "conversations": conv_summary}
    OUT_JSON.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")

    print("=== NDR EVENTS SUMMARY ===")
    print(f"Total rows: {ndr_summary['total_rows']} (malformed: {ndr_summary['malformed_lines']})")
    print("Reasons:", ndr_summary["reason_codes"])
    print("Brands:", ndr_summary["brands"])
    print("Attempts:", ndr_summary["attempt_numbers"])
    print("Payment modes:", ndr_summary["payment_modes"])
    print("COD stats:", ndr_summary["cod_amount_stats"])
    print("Preferred langs:", ndr_summary["preferred_languages"])
    print("Dup AWBs:", ndr_summary["duplicate_awbs_count"], "Dup NDR IDs:", ndr_summary["duplicate_ndr_ids_count"], "Repeat phones:", ndr_summary["repeat_customer_phones_count"])
    print("Invalid pincodes:", ndr_summary["invalid_pincodes_count"])

    print("\n=== CONVERSATIONS SUMMARY ===")
    print(f"Total convs: {conv_summary['total_conversations']} (malformed: {conv_summary['malformed_lines']})")
    print("Languages:", conv_summary["languages"])
    print("Scripts:", conv_summary["script_profiles"])
    print("Mid-chat script switches:", conv_summary["mid_chat_script_switches_count"])
    print("Turn counts:", conv_summary["turn_counts"])
    print("Gold actions:", conv_summary["gold_actions"])
    print("Pattern counts:", conv_summary["pattern_counts"])
    print(f"Full profile saved to {OUT_JSON}")


if __name__ == "__main__":
    main()
