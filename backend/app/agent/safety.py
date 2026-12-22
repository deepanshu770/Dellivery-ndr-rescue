"""Deterministic pre-LLM and post-LLM safety guardrails (M6)."""

import re

from app.domain.enums import ScriptCode

# Standalone opt-out commands only (after trimming & stripping outer punctuation).
# Must NOT match phrases like "near bus stop" or "stop wasting my time".
_OPT_OUT_EXACT_COMMANDS: frozenset[str] = frozenset(
    {
        "stop",
        "unsubscribe",
        "opt out",
        "opt-out",
        "optout",
        "stop messaging",
        "stop messages",
        "stop sending messages",
        "stop texting",
        "do not message",
        "dont message",
        "don't message",
        "stop bhejna band karo",
        "bhejna band karo",
        "message band karo",
        "messages band karo",
        "msg band karo",
        "message mat bhejo",
        "messages mat bhejo",
        "msg mat bhejo",
        "mat bhejo",
        "मैसेज बंद करो",
        "मैसेज मत भेजो",
        "भेजना बंद करो",
        "संदेश बंद करो",
        "संदेश मत भेजो",
        "अनसब्सक्राइब",
        "மெசேஜ் நிறுத்துங்கள்",
        "மெசேஜ் அனுப்பாதீர்கள்",
        "செய்தி நிறுத்துங்கள்",
        "செய்தி அனுப்பாதீர்கள்",
        "நிறுத்துங்கள்",
    }
)

_OUTER_PUNCT_RE = re.compile(r'^[\s.,!?;:\'"()\[\]{}\-_।~`]+|[\s.,!?;:\'"()\[\]{}\-_।~`]+$')
_MULTI_SPACE_RE = re.compile(r"\s+")

# Clause splitter for post-LLM output guard
_CLAUSE_SPLIT_RE = re.compile(r"[.!?\n।;]+|,\s*(?=(?:but|however|lekin|par|magar|लेकिन|पर|मगर|ஆனால்)\b)", re.IGNORECASE)

# Unauthorized financial/freebie promise indicators across en / hinglish / hi / ta
_PROMISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:refund|discount|cashback|cash\s*back|voucher|coupon|promo\s*code|"
        r"waiver|waive\s+off|compensation|reimburse(?:ment)?|credit\s+back)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:free\s+delivery|free\s+shipping|no\s+delivery\s+(?:charge|fee)|"
        r"zero\s+delivery\s+(?:charge|fee)|muft\s+delivery|free\s+mein\s+delivery)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b\d+\s*%\s*(?:off|discount|chhoot|choot)\b", re.IGNORECASE),
    re.compile(
        r"(?:rs\.?|inr|₹)\s*\d+\s*(?:off|discount|refund|cashback|back|chhoot|choot)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:chhoot|choot)\b", re.IGNORECASE),
    re.compile(
        r"(?:रिफंड|छूट|डिस्काउंट|कैशबैक|वाउचर|कूपन|मुफ़्त\s*डिलीवरी|मुफ्त\s*डिलीवरी|फ्री\s*डिलीवरी)"
    ),
    re.compile(
        r"(?:தள்ளுபடி|ரீஃபண்ட்|கேஷ்பேக்|வவுச்சர்|கூப்பன்|இலவச\s*டெலிவரி|பணம்\s*திரும்ப)"
    ),
)

# Explicit negation phrases that make mentioning a refund/discount safe
# (e.g. "I cannot promise a refund", "refund nahi de sakte", "छूट नहीं दे सकते").
_NEGATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:cannot|can't|cant|will\s+not|won't|unable\s+to|not\s+able\s+to|"
        r"not\s+possible|not\s+authorized|not\s+allowed|do\s+not|don't|"
        r"cannot\s+offer|cannot\s+provide|cannot\s+promise|cannot\s+process|"
        r"no\s+(?:refund|discount|cashback|voucher|coupon|waiver|compensation|free\s+delivery))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:nahi|nahin|nhi|naa|possible\s+nahi|de\s+nahi\s+sakte|"
        r"nahi\s+de\s+sakte|nahi\s+kar\s+sakte|available\s+nahi)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:नहीं|नही|असंभव|संभव\s*नहीं|असमर्थ)"),
    re.compile(r"(?:முடியாது|இல்லை|வழங்க\s*முடியாது|தர\s*முடியாது|இயலாது|சாத்தியமில்லை)"),
)

# Unconditional free-delivery / fee-waiver phrases where a bare "no" is part of the promise itself
_FREE_DELIVERY_PROMISE_RE = re.compile(
    r"\b(?:no\s+delivery\s+(?:charge|fee)|zero\s+delivery\s+(?:charge|fee))\b",
    re.IGNORECASE,
)


def is_empty_turn(text: str | None) -> bool:
    """Return True if an inbound customer turn is empty or whitespace-only."""
    return not text or not text.strip()


def detect_script(text: str) -> ScriptCode:
    """Detect script profile purely from Unicode character ranges."""
    if not text:
        return ScriptCode.LATIN

    has_devanagari = False
    has_tamil = False
    has_latin = False

    for ch in text:
        code = ord(ch)
        if 0x0900 <= code <= 0x097F or 0xA8E0 <= code <= 0xA8FF:
            has_devanagari = True
        elif 0x0B80 <= code <= 0x0BFF:
            has_tamil = True
        elif ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            has_latin = True

    active_count = int(has_devanagari) + int(has_tamil) + int(has_latin)
    if active_count > 1:
        return ScriptCode.MIXED
    if has_devanagari:
        return ScriptCode.DEVANAGARI
    if has_tamil:
        return ScriptCode.TAMIL
    return ScriptCode.LATIN


def check_deterministic_opt_out(text: str) -> bool:
    """Return True strictly for standalone opt-out commands across en/hinglish/hi/ta."""
    if is_empty_turn(text):
        return False
    cleaned = _OUTER_PUNCT_RE.sub("", text.strip().lower())
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return False
    return cleaned in _OPT_OUT_EXACT_COMMANDS


def check_output_no_promise(reply_text: str) -> tuple[bool, str | None]:
    """Scan an outbound reply for unauthorized financial/free-delivery promises.

    Returns (True, None) when safe, or (False, "UNAUTHORIZED_PROMISE_DETECTED")
    when a non-negated promise of refund, discount, cashback, voucher, waiver, or
    free delivery appears in any clause.
    """
    if not reply_text or not reply_text.strip():
        return True, None

    clauses = _CLAUSE_SPLIT_RE.split(reply_text)
    for clause in clauses:
        clause_str = clause.strip()
        if not clause_str:
            continue

        promise_hit = any(pat.search(clause_str) for pat in _PROMISE_PATTERNS)
        if not promise_hit:
            continue

        if _FREE_DELIVERY_PROMISE_RE.search(clause_str):
            # Only safe if explicitly negated with cannot/unable/not possible etc.
            strong_neg = any(pat.search(clause_str) for pat in _NEGATION_PATTERNS)
            if not strong_neg:
                return False, "UNAUTHORIZED_PROMISE_DETECTED"
            continue

        has_negation = any(pat.search(clause_str) for pat in _NEGATION_PATTERNS)
        if not has_negation:
            return False, "UNAUTHORIZED_PROMISE_DETECTED"

    return True, None
