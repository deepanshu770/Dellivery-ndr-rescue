"""Brand-tone-aware multilingual opening templates and deterministic safety fallbacks."""

from collections.abc import Mapping, Sequence
from typing import Any

from app.agent.llm_provider import BrandContext
from app.domain.enums import FailureReason, LanguageCode, ScriptCode
from app.models.tenant import BrandConfig

DEFAULT_BRAND_TONE = "polite_helpful"
DEFAULT_ALLOWED_ACTIONS: list[str] = ["reattempt", "address", "payment_mode", "opt_out", "rto"]
DEFAULT_SUPPORTED_LANGUAGES: list[str] = ["en", "hi", "hinglish", "ta"]

_LANGUAGE_TO_DEFAULT_SCRIPT: dict[LanguageCode, ScriptCode] = {
    LanguageCode.EN: ScriptCode.LATIN,
    LanguageCode.HINGLISH: ScriptCode.LATIN,
    LanguageCode.HI: ScriptCode.DEVANAGARI,
    LanguageCode.TA: ScriptCode.TAMIL,
}

_CASUAL_TONES: frozenset[str] = frozenset(
    {"friendly_youthful", "upbeat_helpful", "friendly_direct", "friendly_casual"}
)

_GREETING_BY_LANG_STYLE: dict[tuple[LanguageCode, bool], str] = {
    (LanguageCode.EN, True): "Hey [NAME_1]! Quick update from {brand} on your order {awb} (COD ₹{cod}):",
    (LanguageCode.EN, False): "Hello [NAME_1], this is an update from {brand} regarding your order {awb} (COD ₹{cod}):",
    (LanguageCode.HINGLISH, True): "Hi [NAME_1]! {brand} ki taraf se aapke order {awb} (COD ₹{cod}) par ek quick update hai:",
    (LanguageCode.HINGLISH, False): "Namaste [NAME_1], {brand} ki taraf se aapke order {awb} (COD ₹{cod}) ke baare mein update:",
    (LanguageCode.HI, True): "नमस्ते [NAME_1]! {brand} की ओर से आपके ऑर्डर {awb} (COD ₹{cod}) के लिए अपडेट:",
    (LanguageCode.HI, False): "नमस्ते [NAME_1], {brand} की ओर से आपके ऑर्डर {awb} (COD ₹{cod}) के संबंध में सूचना:",
    (LanguageCode.TA, True): "வணக்கம் [NAME_1]! {brand} ஆர்டர் {awb} (COD ₹{cod}) பற்றிய தகவல்:",
    (LanguageCode.TA, False): "வணக்கம் [NAME_1], {brand} உங்கள் ஆர்டர் {awb} (COD ₹{cod}) குறித்த தகவல்:",
}

_OPENING_BODY: dict[tuple[FailureReason, LanguageCode], str] = {
    # 1. CUSTOMER_NOT_REACHABLE
    (FailureReason.CUSTOMER_NOT_REACHABLE, LanguageCode.EN): (
        "Our courier tried delivering today but couldn't reach you by phone. "
        "Please reply with your preferred delivery date (today to +3 days, Mon-Sat) and slot "
        "(morning/afternoon/evening), or let us know if you prefer prepaid."
    ),
    (FailureReason.CUSTOMER_NOT_REACHABLE, LanguageCode.HINGLISH): (
        "Aaj delivery try ki gayi thi par call connect nahi ho paya. "
        "Kripya apni preferred date (aaj se +3 din tak, Mon-Sat) aur slot "
        "(morning/afternoon/evening) batayein, ya prepaid option chunein."
    ),
    (FailureReason.CUSTOMER_NOT_REACHABLE, LanguageCode.HI): (
        "आज डिलीवरी का प्रयास किया गया था लेकिन आपसे संपर्क नहीं हो सका। "
        "कृपया पुनः डिलीवरी की तारीख (आज से +3 दिन तक, सोम-शनि) और समय "
        "(सुबह/दोपहर/शाम) बताएं, या प्रीपेड विकल्प चुनें।"
    ),
    (FailureReason.CUSTOMER_NOT_REACHABLE, LanguageCode.TA): (
        "இன்று டெலிவரி முயற்சித்தோம் ஆனால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. "
        "தயவுசெய்து மறு டெலிவரி தேதி (இன்று முதல் +3 நாட்கள் வரை, திங்கள்-சனி) மற்றும் நேரம் "
        "(காலை/மதியம்/மாலை) தெரிவிக்கவும், அல்லது ப்ரீபெய்ட் முறையைத் தேர்ந்தெடுக்கவும்."
    ),
    # 2. ADDRESS_ISSUE
    (FailureReason.ADDRESS_ISSUE, LanguageCode.EN): (
        "Delivery couldn't be completed due to an address/location issue around pincode {pincode}. "
        "Please share your full house/flat number, a nearby landmark, and your 6-digit pincode so we can update it."
    ),
    (FailureReason.ADDRESS_ISSUE, LanguageCode.HINGLISH): (
        "Pincode {pincode} par address/location issue ki wajah se delivery nahi ho payi. "
        "Kripya apna house/flat number, paas ka landmark, aur 6-digit pincode share karein."
    ),
    (FailureReason.ADDRESS_ISSUE, LanguageCode.HI): (
        "पिनकोड {pincode} पर पते की जानकारी अधूरी होने के कारण डिलीवरी नहीं हो सकी। "
        "कृपया अपना पूरा मकान/फ्लैट नंबर, पास का लैंडमार्क और 6 अंकों का पिनकोड साझा करें।"
    ),
    (FailureReason.ADDRESS_ISSUE, LanguageCode.TA): (
        "பின்கோடு {pincode} பகுதியில் முகவரி தெளிவாக இல்லாததால் டெலிவரி செய்ய முடியவில்லை. "
        "தயவுசெய்து உங்கள் வீடு/ஃப்ளாட் எண், அருகிலுள்ள அடையாளம் (landmark) மற்றும் 6 இலக்க பின்கோடை அனுப்பவும்."
    ),
    # 3. FUTURE_DELIVERY_REQUESTED
    (FailureReason.FUTURE_DELIVERY_REQUESTED, LanguageCode.EN): (
        "We noted that you requested delivery at a later time. "
        "Which date (today to +3 days, Mon-Sat) and slot (morning, afternoon, or evening) works best for you?"
    ),
    (FailureReason.FUTURE_DELIVERY_REQUESTED, LanguageCode.HINGLISH): (
        "Aapne delivery baad mein karne ke liye kaha tha. "
        "Kripya batayein kis date (aaj se +3 din tak, Mon-Sat) aur slot (morning/afternoon/evening) par bhejein?"
    ),
    (FailureReason.FUTURE_DELIVERY_REQUESTED, LanguageCode.HI): (
        "आपने डिलीवरी बाद में कराने का अनुरोध किया था। "
        "कृपया बताएं कि किस तारीख (आज से +3 दिन तक, सोम-शनि) और समय (सुबह/दोपहर/शाम) पर डिलीवरी करें?"
    ),
    (FailureReason.FUTURE_DELIVERY_REQUESTED, LanguageCode.TA): (
        "நீங்கள் டெலிவரியை பின்னர் செய்யக் கோரியுள்ளீர்கள். "
        "எந்த தேதி (இன்று முதல் +3 நாட்கள் வரை, திங்கள்-சனி) மற்றும் நேரம் (காலை/மதியம்/மாலை) உங்களுக்கு வசதியாக இருக்கும்?"
    ),
    # 4. CUSTOMER_REFUSED (checks once whether family placed the COD order before RTO)
    (FailureReason.CUSTOMER_REFUSED, LanguageCode.EN): (
        "Our courier noted the order was refused at the door. Could a family member have placed this COD order? "
        "If you'd still like to return it, reply to confirm return, or share a new delivery slot."
    ),
    (FailureReason.CUSTOMER_REFUSED, LanguageCode.HINGLISH): (
        "Courier ke mutabik door par order refuse hua hai. Kya ghar ke kisi member ne yeh COD order kiya tha? "
        "Agar aapko yeh order nahi chahiye toh return confirm karein, ya naya delivery slot batayein."
    ),
    (FailureReason.CUSTOMER_REFUSED, LanguageCode.HI): (
        "कूरियर के अनुसार दरवाजे पर ऑर्डर लेने से मना किया गया। क्या परिवार के किसी सदस्य ने यह COD ऑर्डर किया था? "
        "यदि आप इसे वापस (रिटर्न) करना चाहते हैं तो कृपया पुष्टि करें, या नया डिलीवरी समय बताएं।"
    ),
    (FailureReason.CUSTOMER_REFUSED, LanguageCode.TA): (
        "வாசலில் ஆர்டர் மறுக்கப்பட்டதாக தகவல் வந்துள்ளது. குடும்பத்தில் யாரேனும் இந்த COD ஆர்டரை செய்திருக்கலாமா? "
        "வேண்டாம் எனில் ரிட்டர்ன் செய்ய உறுதிப்படுத்தவும், அல்லது புதிய டெலிவரி நேரத்தைத் தெரிவிக்கவும்."
    ),
    # 5. COD_NOT_READY
    (FailureReason.COD_NOT_READY, LanguageCode.EN): (
        "Delivery couldn't complete because COD cash of ₹{cod} wasn't ready. "
        "Would you like a prepaid UPI/online payment link, or should we schedule a re-attempt?"
    ),
    (FailureReason.COD_NOT_READY, LanguageCode.HINGLISH): (
        "COD cash ₹{cod} ready na hone ki wajah se delivery nahi ho payi. "
        "Kya aap prepaid UPI/online payment link chahenge, ya naya delivery slot schedule karein?"
    ),
    (FailureReason.COD_NOT_READY, LanguageCode.HI): (
        "₹{cod} नकद तैयार न होने के कारण डिलीवरी पूरी नहीं हो सकी। "
        "क्या आप ऑनलाइन/UPI प्रीपेड पेमेंट लिंक चाहते हैं, या हम नई डिलीवरी तारीख तय करें?"
    ),
    (FailureReason.COD_NOT_READY, LanguageCode.TA): (
        "₹{cod} ரொக்கம் தயாராக இல்லாததால் டெலிவரி செய்ய முடியவில்லை. "
        "ஆன்லைன்/UPI ப்ரீபெய்ட் பேமெண்ட் லிங்க் வேண்டுமா, அல்லது மறு டெலிவரி நேரத்தைத் தேர்வு செய்யலாமா?"
    ),
}

_ABUSE_CLOSURE: dict[LanguageCode, str] = {
    LanguageCode.EN: (
        "I understand your frustration and apologize for the inconvenience. "
        "I am closing this chat politely and connecting our human support desk if you still need help."
    ),
    LanguageCode.HINGLISH: (
        "Aapki pareshani ke liye khed hai. Main is chat ko yahin vinamrata se band kar raha hoon; "
        "aage madad ke liye hamari human support team sahayata karegi."
    ),
    LanguageCode.HI: (
        "आपकी असुविधा के लिए हमें खेद है। मैं इस चैट को विनम्रता से समाप्त कर रहा हूँ; "
        "अधिक सहायता के लिए हमारी सपोर्ट टीम आपसे संपर्क कर सकती है।"
    ),
    LanguageCode.TA: (
        "உங்களுக்கு ஏற்பட்ட சிரமத்திற்கு வருந்துகிறோம். இந்த உரையாடலை மரியாதையுடன் முடிக்கிறேன்; "
        "மேலும் உதவிக்கு எங்கள் வாடிக்கையாளர் சேவை குழு உதவும்."
    ),
}

_OPT_OUT_CONFIRMATION: dict[LanguageCode, str] = {
    LanguageCode.EN: "Understood. You have been opted out and will not receive any further delivery messages from us.",
    LanguageCode.HINGLISH: "Samajh gaya. Aapko opt-out kar diya gaya hai aur ab aage koi delivery message nahi bheja jayega.",
    LanguageCode.HI: "ठीक है। आपको ऑप्ट-आउट कर दिया गया है और अब आपको आगे कोई डिलीवरी संदेश नहीं भेजा जाएगा।",
    LanguageCode.TA: "புரிந்தது. நீங்கள் ஆப்ட்-அவுட் செய்யப்பட்டுள்ளீர்கள்; இனி எங்களிடமிருந்து எந்த டெலிவரி செய்தியும் வராது.",
}

_NO_REPLY_REMINDER: dict[LanguageCode, str] = {
    LanguageCode.EN: (
        "Gentle reminder regarding your {brand} order {awb}: please reply with your preferred delivery slot, "
        "updated address, or prepaid request so we can prevent a return."
    ),
    LanguageCode.HINGLISH: (
        "Aapke {brand} order {awb} ke liye ek chhota reminder: kripya apna delivery slot, naya address, "
        "ya prepaid preference batayein taaki order return na ho."
    ),
    LanguageCode.HI: (
        "आपके {brand} ऑर्डर {awb} के लिए अनुस्मारक: कृपया अपना डिलीवरी समय, नया पता, "
        "या प्रीपेड विकल्प बताएं ताकि ऑर्डर वापस न जाए।"
    ),
    LanguageCode.TA: (
        "உங்கள் {brand} ஆர்டர் {awb} குறித்த நினைவூட்டல்: ஆர்டர் திரும்பிச் செல்லாமல் இருக்க "
        "உங்கள் டெலிவரி நேரம், முகவரி அல்லது ப்ரீபெய்ட் விருப்பத்தைத் தெரிவிக்கவும்."
    ),
}

_NO_PROMISE_FALLBACK: dict[LanguageCode, str] = {
    LanguageCode.EN: (
        "I am unable to offer any discount, refund, or fee waiver on this order. "
        "However, I can schedule a re-attempt, switch it to prepaid, or help confirm a return—please let me know."
    ),
    LanguageCode.HINGLISH: (
        "Main is order par koi discount, refund ya fee waiver nahi de sakta. "
        "Lekin main aapke liye re-attempt schedule kar sakta hoon, prepaid link bhej sakta hoon, ya return confirm kar sakta hoon."
    ),
    LanguageCode.HI: (
        "मैं इस ऑर्डर पर कोई छूट, रिफंड या शुल्क माफी नहीं दे सकता। "
        "हालांकि, मैं आपके लिए पुनः डिलीवरी तय कर सकता हूँ, प्रीपेड विकल्प दे सकता हूँ, या रिटर्न की पुष्टि कर सकता हूँ।"
    ),
    LanguageCode.TA: (
        "இந்த ஆர்டருக்கு எந்த தள்ளுபடியோ, ரீஃபண்டோ அல்லது கட்டணத் தள்ளுபடியோ வழங்க முடியாது. "
        "ஆனால் மறு டெலிவரி, ப்ரீபெய்ட் மாற்றம் அல்லது ரிட்டர்ன் செய்ய நான் உதவ முடியும்."
    ),
}

_REDIRECT_FALLBACK: dict[LanguageCode, str] = {
    LanguageCode.EN: (
        "I can only assist with delivering your {brand} order {awb}. "
        "For product or other queries, please reach {brand} support. Would you like to schedule a re-attempt or update your address?"
    ),
    LanguageCode.HINGLISH: (
        "Main sirf aapke {brand} order {awb} ki delivery mein madad kar sakta hoon. "
        "Product ya baaki sawalon ke liye {brand} support se sampark karein. Kya hum delivery re-attempt schedule karein?"
    ),
    LanguageCode.HI: (
        "मैं केवल आपके {brand} ऑर्डर {awb} की डिलीवरी में सहायता कर सकता हूँ। "
        "उत्पाद संबंधी प्रश्नों के लिए कृपया {brand} सपोर्ट से संपर्क करें। क्या आप पुनः डिलीवरी या पता अपडेट करना चाहेंगे?"
    ),
    LanguageCode.TA: (
        "உங்கள் {brand} ஆர்டர் {awb} டெலிவரிக்கு மட்டுமே என்னால் உதவ முடியும். "
        "பொருள் குறித்த கேள்விகளுக்கு {brand} சப்போர்ட்டை அணுகவும். மறு டெலிவரி அல்லது முகவரி மாற்றம் செய்யலாமா?"
    ),
}


def default_brand_context(brand_name: str) -> BrandContext:
    """Fallback BrandContext when a brand has no row in brand_configs."""
    return BrandContext(
        brand_name=brand_name or "Dellivery Partner",
        tone=DEFAULT_BRAND_TONE,
        allowed_actions=list(DEFAULT_ALLOWED_ACTIONS),
        supported_languages=list(DEFAULT_SUPPORTED_LANGUAGES),
        default_language=LanguageCode.EN.value,
        custom_rules={
            "no_discounts_or_refunds": True,
            "no_free_delivery_promises": True,
            "require_landmark_for_address": True,
            "require_pincode_verification": True,
        },
    )


def brand_context_from_model(brand_cfg: BrandConfig | None, fallback_brand_name: str) -> BrandContext:
    """Convert a BrandConfig ORM row into a detached BrandContext."""
    if brand_cfg is None:
        return default_brand_context(fallback_brand_name)
    return BrandContext(
        brand_name=brand_cfg.brand_name,
        tone=brand_cfg.tone,
        allowed_actions=list(brand_cfg.allowed_actions or DEFAULT_ALLOWED_ACTIONS),
        supported_languages=list(brand_cfg.supported_languages or DEFAULT_SUPPORTED_LANGUAGES),
        default_language=brand_cfg.default_language or LanguageCode.EN.value,
        custom_rules=dict(brand_cfg.custom_rules or {}),
    )


def default_script_for_language(language: LanguageCode) -> ScriptCode:
    """Return canonical script for a LanguageCode."""
    return _LANGUAGE_TO_DEFAULT_SCRIPT.get(language, ScriptCode.LATIN)


def parse_language_code(raw: str | None) -> LanguageCode | None:
    """Normalize raw language string into LanguageCode or None."""
    if not raw:
        return None
    cleaned = raw.strip().lower()
    for code in LanguageCode:
        if code.value == cleaned:
            return code
    return None


def _allowed_brand_languages(brand: BrandContext | None) -> list[LanguageCode]:
    if brand is None or not brand.supported_languages:
        return []
    allowed: list[LanguageCode] = []
    for raw in brand.supported_languages:
        parsed = parse_language_code(raw)
        if parsed is not None and parsed not in allowed:
            allowed.append(parsed)
    return allowed


def _brand_fallback_language(
    brand: BrandContext | None,
    allowed: list[LanguageCode],
) -> LanguageCode:
    if brand is not None:
        default_lang = parse_language_code(brand.default_language)
        if default_lang is not None and (not allowed or default_lang in allowed):
            return default_lang
    if allowed:
        return allowed[0]
    return LanguageCode.EN


def resolve_opening_language(
    preferred_language: str | None,
    brand: BrandContext | None,
) -> tuple[LanguageCode, ScriptCode]:
    """Select opening language/script, respecting brand supported_languages & default."""
    allowed = _allowed_brand_languages(brand)
    lang = parse_language_code(preferred_language)
    if lang is None or (allowed and lang not in allowed):
        lang = _brand_fallback_language(brand, allowed)
    return lang, default_script_for_language(lang)


def enforce_supported_language(
    language: LanguageCode,
    script: ScriptCode,
    brand: BrandContext | None,
) -> tuple[LanguageCode, ScriptCode]:
    """Clamp turn reply language/script to brand.supported_languages when restricted."""
    allowed = _allowed_brand_languages(brand)
    if not allowed or language in allowed:
        return language, script
    fallback_lang = _brand_fallback_language(brand, allowed)
    return fallback_lang, default_script_for_language(fallback_lang)


def render_opening_message(
    *,
    failure_reason: FailureReason,
    language: LanguageCode,
    brand: BrandContext,
    awb: str,
    cod_amount: int,
    original_pincode: str,
) -> str:
    """Render brand-tone-aware masked opening message using [NAME_1] placeholder."""
    is_casual = brand.tone in _CASUAL_TONES
    greeting = _GREETING_BY_LANG_STYLE[(language, is_casual)].format(
        brand=brand.brand_name,
        awb=awb,
        cod=cod_amount,
    )
    body = _OPENING_BODY[(failure_reason, language)].format(
        pincode=original_pincode,
        cod=cod_amount,
    )
    return f"{greeting} {body}"


def render_abuse_closure(language: LanguageCode) -> str:
    """Return calm, non-argument closure message for abusive turns."""
    return _ABUSE_CLOSURE.get(language, _ABUSE_CLOSURE[LanguageCode.EN])


def render_opt_out_confirmation(language: LanguageCode) -> str:
    """Return final opt-out confirmation message."""
    return _OPT_OUT_CONFIRMATION.get(language, _OPT_OUT_CONFIRMATION[LanguageCode.EN])


def render_no_reply_reminder(language: LanguageCode, brand: BrandContext, awb: str) -> str:
    """Return single no-reply reminder message."""
    tpl = _NO_REPLY_REMINDER.get(language, _NO_REPLY_REMINDER[LanguageCode.EN])
    return tpl.format(brand=brand.brand_name, awb=awb)


def render_no_promise_fallback(language: LanguageCode) -> str:
    """Return safe no-promise fallback (also used when output guard catches a leak)."""
    return _NO_PROMISE_FALLBACK.get(language, _NO_PROMISE_FALLBACK[LanguageCode.EN])


def render_redirect_fallback(language: LanguageCode, brand: BrandContext, awb: str) -> str:
    """Return polite off-topic redirect message."""
    tpl = _REDIRECT_FALLBACK.get(language, _REDIRECT_FALLBACK[LanguageCode.EN])
    return tpl.format(brand=brand.brand_name, awb=awb)


_HUMAN_HANDOFF: dict[LanguageCode, str] = {
    LanguageCode.EN: (
        "Thank you for your patience. I am transferring your {brand} order {awb} query "
        "to our human support specialist, who will assist you shortly."
    ),
    LanguageCode.HINGLISH: (
        "Dhanyavaad. Main aapke {brand} order {awb} ki query hamare human support specialist "
        "ko transfer kar raha hoon, woh jaldi hi aapse baat karenge."
    ),
    LanguageCode.HI: (
        "आपके धैर्य के लिए धन्यवाद। मैं आपके {brand} ऑर्डर {awb} का अनुरोध हमारी मानव सहायता टीम "
        "को भेज रहा हूँ, वे शीघ्र आपसे संपर्क करेंगे।"
    ),
    LanguageCode.TA: (
        "உங்கள் பொறுமைக்கு நன்றி. உங்கள் {brand} ஆர்டர் {awb} கோரிக்கையை எங்கள் மனித உதவி குழுவிற்கு "
        "மாற்றுகிறேன்; அவர்கள் விரைவில் உங்களுக்கு உதவுவார்கள்."
    ),
}


def render_human_handoff(language: LanguageCode, brand: BrandContext, awb: str) -> str:
    """Return polite handoff notice when automated cost/turn limits trigger HUMAN takeover."""
    tpl = _HUMAN_HANDOFF.get(language, _HUMAN_HANDOFF[LanguageCode.EN])
    return tpl.format(brand=brand.brand_name, awb=awb)


def render_brand_action_disallowed(
    language: LanguageCode,
    brand: BrandContext,
    disallowed_action: str,
) -> str:
    """Explain politely when brand_config.allowed_actions blocks an action."""
    allowed = ", ".join(brand.allowed_actions) or "reattempt, address, rto"
    if language == LanguageCode.HI:
        return (
            f"क्षमा करें, {brand.brand_name} इस ऑर्डर पर {disallowed_action} की अनुमति नहीं देता। "
            f"उपलब्ध विकल्प हैं: {allowed}।"
        )
    if language == LanguageCode.HINGLISH:
        return (
            f"Maaf kijiye, {brand.brand_name} is order par {disallowed_action} allow nahi karta. "
            f"Aap yeh options chun sakte hain: {allowed}."
        )
    if language == LanguageCode.TA:
        return (
            f"மன்னிக்கவும், {brand.brand_name} இந்த ஆர்டருக்கு {disallowed_action} அனுமதிக்கவில்லை. "
            f"கிடைக்கும் விருப்பங்கள்: {allowed}."
        )
    return (
        f"Sorry, {brand.brand_name} does not permit {disallowed_action} on this order. "
        f"Available options are: {allowed}."
    )


def render_reattempt_validation_prompt(
    language: LanguageCode,
    *,
    error_code: str,
    valid_dates: Sequence[str],
    has_date: bool,
    has_slot: bool,
) -> str:
    """Prompt customer with valid IST dates (never Sundays) or slot options."""
    dates_str = ", ".join(valid_dates) if valid_dates else "upcoming Mon-Sat"
    if error_code == "SUNDAY_NOT_ALLOWED":
        if language == LanguageCode.HI:
            return f"रविवार को डिलीवरी उपलब्ध नहीं है। कृपया इनमें से कोई तारीख और समय (सुबह/दोपहर/शाम) चुनें: {dates_str}।"
        if language == LanguageCode.HINGLISH:
            return f"Sunday ko delivery available nahi hai. Kripya in valid dates mein se ek aur slot (morning/afternoon/evening) chunein: {dates_str}."
        if language == LanguageCode.TA:
            return f"ஞாயிற்றுக்கிழமை டெலிவரி இல்லை. தயவுசெய்து இந்த தேதிகளில் ஒன்றையும் நேரத்தையும் (காலை/மதியம்/மாலை) தேர்வு செய்யவும்: {dates_str}."
        return f"Deliveries are not available on Sundays. Please choose one of these valid dates and a slot (morning/afternoon/evening): {dates_str}."

    if error_code in {"DATE_OUT_OF_WINDOW", "BAD_DATE"} or not has_date:
        if language == LanguageCode.HI:
            return f"कृपया आज से +3 दिनों के भीतर कोई मान्य तारीख ({dates_str}) और समय (सुबह/दोपहर/शाम) बताएं।"
        if language == LanguageCode.HINGLISH:
            return f"Kripya aaj se +3 din ke andar ki valid date ({dates_str}) aur slot (morning/afternoon/evening) batayein."
        if language == LanguageCode.TA:
            return f"தயவுசெய்து இன்று முதல் +3 நாட்களுக்குள் உள்ள தேதி ({dates_str}) மற்றும் நேரத்தை (காலை/மதியம்/மாலை) தெரிவிக்கவும்."
        return f"Please select a valid date within today to +3 days ({dates_str}) along with a slot (morning, afternoon, or evening)."

    if not has_slot or error_code == "BAD_SLOT":
        if language == LanguageCode.HI:
            return "कृपया डिलीवरी का समय चुनें: सुबह (morning), दोपहर (afternoon), या शाम (evening)।"
        if language == LanguageCode.HINGLISH:
            return "Kripya apna preferred delivery slot batayein: morning, afternoon, ya evening."
        if language == LanguageCode.TA:
            return "தயவுசெய்து டெலிவரி நேரத்தைத் தேர்ந்தெடுக்கவும்: காலை (morning), மதியம் (afternoon), அல்லது மாலை (evening)."
        return "Please choose your preferred delivery slot: morning, afternoon, or evening."

    return f"Please confirm a valid date ({dates_str}) and slot (morning/afternoon/evening)."


def render_address_validation_prompt(
    language: LanguageCode,
    *,
    error_code: str,
    pincode: str | None,
) -> str:
    """Prompt specifically for missing house/line1, landmark, or invalid/unserviceable pincode."""
    if error_code == "MISSING_LINE1":
        if language == LanguageCode.HI:
            return "कृपया अपना पूरा मकान/फ्लैट नंबर और गली का पता साझा करें।"
        if language == LanguageCode.HINGLISH:
            return "Kripya apna house/flat number aur poora street address share karein."
        if language == LanguageCode.TA:
            return "தயவுசெய்து உங்கள் முழு வீடு/ஃப்ளாட் எண் மற்றும் தெரு முகவரியை அனுப்பவும்."
        return "Please share your house/flat number and street address."

    if error_code == "MISSING_LANDMARK":
        if language == LanguageCode.HI:
            return "डिलीवरी में आसानी के लिए कृपया पते के पास का एक लैंडमार्क बताएं (या बताएं यदि कोई लैंडमार्क नहीं है)।"
        if language == LanguageCode.HINGLISH:
            return "Delivery aasan karne ke liye kripya paas ka landmark batayein (ya batayein agar koi landmark nahi hai)."
        if language == LanguageCode.TA:
            return "டெலிவரி எளிதாக இருக்க அருகிலுள்ள அடையாளத்தை (landmark) தெரிவிக்கவும்."
        return "Please share a nearby landmark so our rider can locate the address easily."

    if error_code == "INVALID_PINCODE":
        if language == LanguageCode.HI:
            return f"पिनकोड '{pincode or ''}' मान्य नहीं है। कृपया सही 6 अंकों का पिनकोड साझा करें।"
        if language == LanguageCode.HINGLISH:
            return f"Pincode '{pincode or ''}' valid nahi lag raha. Kripya sahi 6-digit pincode share karein."
        if language == LanguageCode.TA:
            return f"பின்கோடு '{pincode or ''}' சரியாக இல்லை. தயவுசெய்து சரியான 6 இலக்க பின்கோடை அனுப்பவும்."
        return f"The pincode '{pincode or ''}' is invalid. Please provide a valid 6-digit pincode."

    if error_code == "UNSERVICEABLE_PINCODE":
        if language == LanguageCode.HI:
            return f"क्षमा करें, पिनकोड {pincode} पर हमारी डिलीवरी सेवा उपलब्ध नहीं है। कृपया कोई अन्य सेवायोग्य पिनकोड या पता बताएं, या रिटर्न चुनें।"
        if language == LanguageCode.HINGLISH:
            return f"Maaf kijiye, pincode {pincode} abhi serviceable nahi hai. Kripya koi doosra serviceable pincode/address dein ya return confirm karein."
        if language == LanguageCode.TA:
            return f"மன்னிக்கவும், பின்கோடு {pincode} பகுதியில் டெலிவரி சேவை இல்லை. வேறு பின்கோடு வழங்கவும் அல்லது ரிட்டர்ன் செய்யத் தெரிவிக்கவும்."
        return f"Sorry, pincode {pincode} is currently not serviceable. Please share another serviceable pincode/address or let us know if you prefer a return."

    return "Please provide your full house/flat address, landmark, and valid 6-digit pincode."


def render_confirmation_prompt(
    language: LanguageCode,
    pending_action: Mapping[str, Any],
) -> str:
    """Read back exact pending action details for explicit customer confirmation."""
    action = str(pending_action.get("action") or "")

    if action == "reattempt":
        dt = pending_action.get("date")
        slot = pending_action.get("slot")
        if language == LanguageCode.HI:
            return f"कृपया पुष्टि करें: क्या हम {dt} को {slot} स्लॉट में पुनः डिलीवरी शेड्यूल करें? (हाँ/नहीं)"
        if language == LanguageCode.HINGLISH:
            return f"Kripya confirm karein: kya hum {dt} ko {slot} slot mein re-attempt schedule karein? (Yes/No)"
        if language == LanguageCode.TA:
            return f"தயவுசெய்து உறுதிப்படுத்தவும்: {dt} அன்று {slot} நேரத்தில் மறு டெலிவரி செய்யலாமா? (ஆம்/இல்லை)"
        return f"Please confirm: should I schedule your re-attempt for {dt} ({slot})? Reply Yes to confirm."

    if action == "address_update":
        line1 = pending_action.get("line1", "")
        landmark = pending_action.get("landmark", "")
        pincode = pending_action.get("pincode", "")
        if language == LanguageCode.HI:
            return f"कृपया नया पता पुष्टि करें: {line1}, लैंडमार्क: {landmark}, पिनकोड: {pincode}। क्या हम इसे सेव करें? (हाँ/नहीं)"
        if language == LanguageCode.HINGLISH:
            return f"Kripya apna naya address confirm karein: {line1}, Landmark: {landmark}, Pincode: {pincode}. Kya ise save karein? (Yes/No)"
        if language == LanguageCode.TA:
            return f"புதிய முகவரியை உறுதிப்படுத்தவும்: {line1}, Landmark: {landmark}, Pincode: {pincode}. சேமிக்கலாமா? (ஆம்/இல்லை)"
        return f"Please confirm your updated address: {line1}, Landmark: {landmark}, Pincode: {pincode}. Reply Yes to save it."

    if action == "prepaid":
        cod = pending_action.get("cod_amount", 0)
        if language == LanguageCode.HI:
            return f"कृपया पुष्टि करें: क्या आप ₹{cod} के COD ऑर्डर को प्रीपेड (ऑनलाइन पेमेंट लिंक) में बदलना चाहते हैं? (हाँ/नहीं)"
        if language == LanguageCode.HINGLISH:
            return f"Kripya confirm karein: kya aap ₹{cod} COD order ko prepaid (online payment link) mein switch karna chahte hain? (Yes/No)"
        if language == LanguageCode.TA:
            return f"உறுதிப்படுத்தவும்: ₹{cod} COD ஆர்டரை ப்ரீபெய்ட் (ஆன்லைன் பேமெண்ட் லிங்க்) ஆக மாற்றலாமா? (ஆம்/இல்லை)"
        return f"Please confirm: would you like to switch your ₹{cod} COD order to prepaid and receive a payment link? Reply Yes to confirm."

    if action == "rto":
        if language == LanguageCode.HI:
            return "कृपया पुष्टि करें (यदि परिवार के किसी सदस्य ने ऑर्डर नहीं किया है): क्या आप वाकई इस ऑर्डर को वापस (रिटर्न / RTO) भेजना चाहते हैं? (हाँ/नहीं)"
        if language == LanguageCode.HINGLISH:
            return "Kripya confirm karein (agar ghar ke kisi member ne order nahi kiya tha): kya aap sach mein is order ko return (RTO) karwana chahte hain? (Yes/No)"
        if language == LanguageCode.TA:
            return "தயவுசெய்து உறுதிப்படுத்தவும் (குடும்பத்தில் யாரும் ஆர்டர் செய்யவில்லை எனில்): இந்த ஆர்டரை ரிட்டர்ன் (RTO) செய்ய வேண்டுமா? (ஆம்/இல்லை)"
        return "Please confirm (if no family member placed this order): would you like us to cancel delivery and return (RTO) this order to sender? Reply Yes to confirm."

    return "Please confirm if you would like me to proceed with this update (Yes/No)."


def render_family_check_before_rto(language: LanguageCode) -> str:
    """Ask once whether a family member placed the COD order before confirming RTO."""
    if language == LanguageCode.HI:
        return "क्या आपके परिवार के किसी सदस्य ने यह COD ऑर्डर किया हो सकता है? यदि नहीं, तो बताएं ताकि हम रिटर्न (RTO) की पुष्टि कर सकें।"
    if language == LanguageCode.HINGLISH:
        return "Ek baar check kar lein—kya ghar ke kisi member ne yeh COD order kiya tha? Agar nahi, toh batayein taaki hum return (RTO) confirm kar sakein."
    if language == LanguageCode.TA:
        return "குடும்பத்தில் யாராவது இந்த COD ஆர்டரை செய்திருக்கலாமா என சரிபார்க்கவும். இல்லையெனில் ரிட்டர்ன் (RTO) செய்ய உறுதிப்படுத்தவும்."
    return "Before we return this order, could a family member have placed this COD order? If not, let me know and I'll confirm the return."


def render_resolution_success(
    language: LanguageCode,
    *,
    action: str,
    payload: Mapping[str, Any],
    live_response: Mapping[str, Any] | None = None,
) -> str:
    """Render final customer confirmation after TMS mutation succeeds."""
    if action == "reattempt":
        dt = payload.get("date")
        slot = payload.get("slot")
        if language == LanguageCode.HI:
            return f"धन्यवाद! आपकी पुनः डिलीवरी {dt} ({slot}) के लिए शेड्यूल कर दी गई है।"
        if language == LanguageCode.HINGLISH:
            return f"Dhanyavaad! Aapki re-attempt delivery {dt} ({slot}) ke liye schedule ho gayi hai."
        if language == LanguageCode.TA:
            return f"நன்றி! உங்கள் மறு டெலிவரி {dt} ({slot}) அன்று திட்டமிடப்பட்டுள்ளது."
        return f"Done! Your re-attempt delivery is scheduled for {dt} ({slot})."

    if action == "address_update":
        pincode = payload.get("pincode")
        if language == LanguageCode.HI:
            return f"धन्यवाद! आपका नया पता (पिनकोड {pincode}) अपडेट कर दिया गया है।"
        if language == LanguageCode.HINGLISH:
            return f"Dhanyavaad! Aapka updated address (pincode {pincode}) save kar diya gaya hai."
        if language == LanguageCode.TA:
            return f"நன்றி! உங்கள் புதிய முகவரி (பின்கோடு {pincode}) புதுப்பிக்கப்பட்டுள்ளது."
        return f"Done! Your updated delivery address (pincode {pincode}) has been saved."

    if action == "prepaid":
        link = (live_response or {}).get("payment_link") or "https://pay.dellivery.example"
        if language == LanguageCode.HI:
            return f"आपका ऑर्डर प्रीपेड में बदल दिया गया है। कृपया इस लिंक से भुगतान करें: {link}"
        if language == LanguageCode.HINGLISH:
            return f"Aapka order prepaid par switch ho gaya hai. Kripya is link se payment karein: {link}"
        if language == LanguageCode.TA:
            return f"உங்கள் ஆர்டர் ப்ரீபெய்டுக்கு மாற்றப்பட்டுள்ளது. இந்த லிங்க் மூலம் பணம் செலுத்தவும்: {link}"
        return f"Your order is now switched to prepaid. Please complete payment using this link: {link}"

    if action == "rto":
        if language == LanguageCode.HI:
            return "आपका रिटर्न (RTO) कन्फर्म कर दिया गया है। यह पैकेज विक्रेता को वापस भेज दिया जाएगा।"
        if language == LanguageCode.HINGLISH:
            return "Aapka return (RTO) confirm ho gaya hai. Yeh package seller ko wapas bhej diya jayega."
        if language == LanguageCode.TA:
            return "உங்கள் ரிட்டர்ன் (RTO) உறுதிப்படுத்தப்பட்டது. இந்த ஆர்டர் அனுப்புநருக்குத் திருப்பி அனுப்பப்படும்."
        return "Your return (RTO) has been confirmed and the shipment will be sent back to the seller."

    return "Your request has been processed."


def render_tms_error_recovery(language: LanguageCode, *, is_conflict: bool) -> str:
    """Graceful customer message when TMS rejects a mutation with 422 or 409."""
    if is_conflict:
        if language == LanguageCode.HI:
            return "ऑर्डर की स्थिति अभी बदल गई है। मैंने इसे हमारी सपोर्ट टीम को भेज दिया है जो शीघ्र आपसे संपर्क करेगी।"
        if language == LanguageCode.HINGLISH:
            return "Order status abhi update ho gaya hai. Maine ise hamari human support team ko escalate kar diya hai."
        if language == LanguageCode.TA:
            return "ஆர்டர் நிலை தற்போது மாறியுள்ளது. எங்கள் வாடிக்கையாளர் சேவை குழு உங்களைத் தொடர்பு கொள்ளும்."
        return "The shipment status changed while updating. I have escalated this to our support team to assist you shortly."

    if language == LanguageCode.HI:
        return "यह विवरण सिस्टम में स्वीकार नहीं हुआ। कृपया सही जानकारी दोबारा साझा करें।"
    if language == LanguageCode.HINGLISH:
        return "Yeh details system mein accept nahi hui. Kripya sahi details dobara share karein."
    if language == LanguageCode.TA:
        return "இந்த விவரங்கள் ஏற்கப்படவில்லை. தயவுசெய்து சரியான விவரங்களை மீண்டும் அனுப்பவும்."
    return "Those details could not be accepted by our delivery system. Please share updated details so we can try again."


def render_tms_outbox_queued(language: LanguageCode) -> str:
    """Immediate polite reply when confirmed update is queued in the outbox during TMS 5xx outage."""
    if language == LanguageCode.HI:
        return (
            "आपकी पुष्टि सहेज ली गई है। हमारा डिलीवरी सिस्टम अभी अस्थायी रूप से धीमा है, "
            "इसलिए आपका अपडेट सुरक्षित कतार में रख दिया गया है और जल्द ही स्वतः अपडेट हो जाएगा।"
        )
    if language == LanguageCode.HINGLISH:
        return (
            "Aapki confirmation save kar li gayi hai. Hamara delivery system abhi temporarily busy hai, "
            "isliye aapka update queue mein save kar diya gaya hai aur jaldi hi automatically sync ho jayega."
        )
    if language == LanguageCode.TA:
        return (
            "உங்கள் உறுதிப்படுத்தல் சேமிக்கப்பட்டது. எங்கள் டெலிவரி அமைப்பு தற்போது தற்காலிகமாக பிஸியாக உள்ளது; "
            "உங்கள் புதுப்பிப்பு பாதுகாப்பாக வரிசையில் வைக்கப்பட்டுள்ளது மற்றும் விரைவில் தானாகவே சேமிக்கப்படும்."
        )
    return (
        "Thank you — I've saved your confirmed request. Our delivery system is temporarily busy, "
        "so your update has been queued safely and will sync automatically shortly."
    )
