"""AI structured parse for ambiguous polling identity blobs — reuses GIS AiProviderFactory."""
from __future__ import annotations

import logging
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..gis_integrity.ai_providers import AiConfig, AiProviderFactory

logger = logging.getLogger("electoral_intelligence.polling_identity_ai")

LocalityTypeHint = Literal["village", "city_town", "ward", "area", "unknown"]


class IdentityParseOutput(BaseModel):
    """Strict schema for station/booth/locality identity parse — never SQL/geometry."""

    model_config = ConfigDict(extra="forbid")

    station_name: str | None = Field(default=None, max_length=500)
    booth_name: str | None = Field(default=None, max_length=200)
    locality_name: str | None = Field(default=None, max_length=500)
    locality_type: LocalityTypeHint | None = Field(default=None)
    confidence: float = Field(ge=0, le=1)
    rationale: str = Field(min_length=5, max_length=2000)


_SYSTEM = (
    "You parse Indian election polling station name blobs into structured identity fields. "
    "Return JSON only matching the schema. Never invent booth_no, geometry, SQL, or new localities. "
    "booth_name is a room/subunit label like 'ROOM NO 1' or 'KAMRA 2', NOT the ECI booth number. "
    "station_name is the building/school/hall only. locality_name is the village/ward when present. "
    "When rural village evidence is clear, set locality_type to village. "
    "If unsure, leave fields null and lower confidence."
)


async def parse_with_ai(
    *,
    station_name: str,
    booth_no: str | None = None,
    village_name: str | None = None,
    village_id: int | None = None,
    ac_no: int | None = None,
    factory: AiProviderFactory | None = None,
    provider: str | None = None,
    model: str | None = None,
    notes: str | None = None,
) -> IdentityParseOutput | None:
    config = AiConfig.from_env()
    factory = factory or AiProviderFactory(config)
    if not config.enabled:
        return None

    user = (
        f"ac_no={ac_no}\n"
        f"station_blob={station_name!r}\n"
        f"linked_village_name={village_name!r}\n"
        f"linked_village_id={village_id}\n"
        f"eci_booth_no={booth_no!r} (do NOT copy into booth_name)\n"
        "Split into station_name, booth_name (room label only), locality_name, locality_type, confidence, rationale."
    )
    if notes:
        user = f"{user}\n\nAdmin notes:\n{notes.strip()}"
    try:
        chosen = (provider or config.default_provider or "gemini").lower()
        result = await factory.invoke_with_retry(
            _SYSTEM,
            user,
            provider=provider or config.default_provider,
            model=model
            or (config.gemini_model if chosen == "gemini" else config.openai_model),
            response_model=IdentityParseOutput,
        )
    except Exception as exc:
        logger.warning("Polling identity AI parse failed: %s", exc)
        return None

    if not getattr(result, "ok", False):
        logger.warning("Polling identity AI parse not ok: %s", getattr(result, "error", None))
        return None
    parsed = getattr(result, "parsed", None)
    if isinstance(parsed, IdentityParseOutput):
        return parsed
    if parsed is None:
        return None
    try:
        return IdentityParseOutput.model_validate(parsed)
    except Exception:
        return None


def ai_public_config() -> dict[str, Any]:
    return AiConfig.from_env().public_summary()
