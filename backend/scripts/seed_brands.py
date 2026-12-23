"""Idempotent brand configuration seeder derived from docs/dataset_analysis.md."""

import asyncio
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import create_engine_and_sessionmaker
from app.domain.enums import LanguageCode, TmsActionType
from app.models.tenant import BrandConfig

ALL_ACTIONS: list[str] = [a.value for a in TmsActionType]
ALL_LANGUAGES: list[str] = [lang.value for lang in LanguageCode]

BASE_RULES: dict[str, Any] = {
    "no_discounts_or_refunds": True,
    "no_free_delivery_promises": True,
    "require_landmark_for_address": True,
    "require_pincode_verification": True,
    "max_reminders": 1,
    "reattempt_horizon_days": 3,
    "allow_sunday_reattempt": False,
    "polite_close_on_abuse": True,
    "opt_out_on_explicit_stop": True,
}

BRAND_SEED_DATA: list[dict[str, Any]] = [
    {
        "brand_name": "The Souled Store",
        "tone": "friendly_youthful",
        "allowed_actions": ALL_ACTIONS,
        "supported_languages": ALL_LANGUAGES,
        "default_language": LanguageCode.EN.value,
        "custom_rules": {**BASE_RULES, "category": "apparel_merch"},
    },
    {
        "brand_name": "Bombay Shaving Co",
        "tone": "polite_crisp",
        "allowed_actions": ALL_ACTIONS,
        "supported_languages": ALL_LANGUAGES,
        "default_language": LanguageCode.EN.value,
        "custom_rules": {**BASE_RULES, "category": "grooming"},
    },
    {
        "brand_name": "boAt",
        "tone": "upbeat_helpful",
        "allowed_actions": ALL_ACTIONS,
        "supported_languages": ALL_LANGUAGES,
        "default_language": LanguageCode.EN.value,
        "custom_rules": {**BASE_RULES, "category": "consumer_electronics"},
    },
    {
        "brand_name": "Lenskart Lite",
        "tone": "polite_reassuring",
        "allowed_actions": ALL_ACTIONS,
        "supported_languages": ALL_LANGUAGES,
        "default_language": LanguageCode.EN.value,
        "custom_rules": {**BASE_RULES, "category": "eyewear"},
    },
    {
        "brand_name": "Sugar Cosmetics",
        "tone": "warm_helpful",
        "allowed_actions": ALL_ACTIONS,
        "supported_languages": ALL_LANGUAGES,
        "default_language": LanguageCode.EN.value,
        "custom_rules": {**BASE_RULES, "category": "beauty"},
    },
    {
        "brand_name": "Snitch",
        "tone": "friendly_direct",
        "allowed_actions": ALL_ACTIONS,
        "supported_languages": ALL_LANGUAGES,
        "default_language": LanguageCode.EN.value,
        "custom_rules": {**BASE_RULES, "category": "fashion"},
    },
    {
        "brand_name": "Wakefit",
        "tone": "calm_dependable",
        "allowed_actions": ALL_ACTIONS,
        "supported_languages": ALL_LANGUAGES,
        "default_language": LanguageCode.EN.value,
        "custom_rules": {**BASE_RULES, "category": "home_sleep"},
    },
    {
        "brand_name": "Bewakoof",
        "tone": "friendly_casual",
        "allowed_actions": ALL_ACTIONS,
        "supported_languages": ALL_LANGUAGES,
        "default_language": LanguageCode.EN.value,
        "custom_rules": {**BASE_RULES, "category": "apparel"},
    },
    {
        "brand_name": "Plum",
        "tone": "warm_caring",
        "allowed_actions": ALL_ACTIONS,
        "supported_languages": ALL_LANGUAGES,
        "default_language": LanguageCode.EN.value,
        "custom_rules": {**BASE_RULES, "category": "skincare"},
    },
    {
        "brand_name": "Mamaearth",
        "tone": "warm_caring",
        "allowed_actions": ALL_ACTIONS,
        "supported_languages": ALL_LANGUAGES,
        "default_language": LanguageCode.EN.value,
        "custom_rules": {**BASE_RULES, "category": "personal_care"},
    },
]


async def seed_brands(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> int:
    """Upsert all 10 verified pilot brands into brand_configs idempotently."""
    owns_engine = session_factory is None
    engine = None
    if session_factory is None:
        engine, session_factory = create_engine_and_sessionmaker()
    try:
        async with session_factory() as session:
            async with session.begin():
                for row in BRAND_SEED_DATA:
                    stmt = insert(BrandConfig).values(**row)
                    stmt = stmt.on_conflict_do_update(
                        index_elements=[BrandConfig.brand_name],
                        set_={
                            "tone": stmt.excluded.tone,
                            "allowed_actions": stmt.excluded.allowed_actions,
                            "supported_languages": stmt.excluded.supported_languages,
                            "default_language": stmt.excluded.default_language,
                            "custom_rules": stmt.excluded.custom_rules,
                        },
                    )
                    await session.execute(stmt)
    finally:
        if owns_engine and engine is not None:
            await engine.dispose()
    return len(BRAND_SEED_DATA)


def main() -> None:
    count = asyncio.run(seed_brands())
    print(f"Seeded {count} brand_configs rows idempotently.")


if __name__ == "__main__":
    main()
