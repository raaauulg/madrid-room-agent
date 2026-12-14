"""Zero-token deterministic hard filters for Madrid room listings."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from src.core.models import RoomListing


def _normalize_text(text: str) -> str:
    """Lowercase, strip diacritics, and collapse whitespace for matching."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_folded = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(ascii_folded.lower().split())


def _flatten_attributes(raw_attributes: Any) -> str:
    """Convert raw_attributes (list, dict, or str) into a single searchable string."""
    if not raw_attributes:
        return ""
    if isinstance(raw_attributes, str):
        return raw_attributes
    if isinstance(raw_attributes, dict):
        return " ".join(f"{k} {v}" for k, v in raw_attributes.items())
    if isinstance(raw_attributes, (list, tuple, set)):
        return " ".join(str(item) for item in raw_attributes)
    return str(raw_attributes)


def _contains_phrase(norm_text: str, phrase: str) -> bool:
    """Check if a normalized phrase appears as a standalone phrase in text."""
    norm_phrase = _normalize_text(phrase)
    if not norm_phrase:
        return False
    pattern = rf"(?<!\w){re.escape(norm_phrase)}(?!\w)"
    return re.search(pattern, norm_text) is not None


_FUTURE_MONTH_PATTERN = re.compile(
    r"(?:disponible|libre|entrada|ingres[oa]|a partir|desde)\s+(?:a partir\s+de(?:l)?\s+|desde\s+|en\s+)?(?:el\s+)?"
    r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre)\b"
)
_FUTURE_2027_DATE_PATTERN = re.compile(
    r"(?:disponible|libre|entrada|a partir|desde)[^.\n]{0,30}\b\d{1,2}[-/.]\d{1,2}[-/.]2027\b"
)


def _detect_future_availability(norm_text: str) -> str | None:
    """Detect explicit 2027 or post-December future availability dates."""
    if not norm_text:
        return None
    m_date = _FUTURE_2027_DATE_PATTERN.search(norm_text)
    if m_date:
        return m_date.group(0).strip()
    m_month = _FUTURE_MONTH_PATTERN.search(norm_text)
    if m_month:
        return m_month.group(0).strip()
    return None


def evaluate_hard_filters(
    listing: RoomListing,
    filters: dict[str, Any],
    profile: dict[str, Any],
) -> tuple[bool, str]:
    """Apply fast deterministic budget, zone, keyword, and gender filters.

    Returns ``(True, "OK")`` when the listing passes all hard constraints, or
    ``(False, reason)`` describing the rejection cause.
    """
    budget_cfg = filters.get("budget") or {}
    max_total = budget_cfg.get("max_total_with_bills_eur", 720)
    min_monthly = budget_cfg.get("min_monthly_eur", 280)

    if listing.price_eur > 0 and (
        listing.price_eur > max_total or listing.price_eur < min_monthly
    ):
        return (False, f"Precio fuera de rango ({listing.price_eur} €)")

    zones_cfg = filters.get("zones") or {}
    excluded_zones = zones_cfg.get("excluded") or []
    zone_and_title = _normalize_text(f"{listing.zone} {listing.title}")
    for excluded in excluded_zones:
        norm_excluded = _normalize_text(str(excluded))
        if norm_excluded and norm_excluded in zone_and_title:
            return (False, f"Zona excluida ({excluded})")

    combined_text = " ".join(
        part
        for part in (
            listing.title,
            listing.description,
            _flatten_attributes(listing.raw_attributes),
        )
        if part
    )
    norm_combined = _normalize_text(combined_text)

    for kw in filters.get("hard_exclude_keywords") or []:
        kw_str = str(kw).strip()
        if not kw_str:
            continue
        if _contains_phrase(norm_combined, kw_str) or _normalize_text(kw_str) in norm_combined:
            return (False, f"Palabra clave excluida: {kw_str}")

    if any(
        _contains_phrase(norm_combined, phrase)
        for phrase in (
            "no se admiten visitas",
            "prohibidas las visitas",
            "no se permiten visitas",
            "no visitas",
            "sin visitas",
        )
    ):
        return (False, "No admite visitas")

    move_in_cfg = filters.get("move_in") or {}
    if move_in_cfg.get("require_immediate_availability", True):
        future_hit = _detect_future_availability(norm_combined)
        if future_hit:
            return (False, f"No disponible ya ({future_hit})")

    gender = _normalize_text(str(profile.get("gender") or ""))
    allows_both = any(
        _contains_phrase(norm_combined, phrase)
        for phrase in (
            "chico o chica",
            "chica o chico",
            "chicos o chicas",
            "chicas o chicos",
            "indiferente",
            "ambos sexos",
        )
    )

    if not allows_both:
        if gender == "chico":
            girls_only_phrases = (
                "solo chicas",
                "solo chica",
                "only girls",
                "girls only",
                "buscamos chica",
            )
            if any(_contains_phrase(norm_combined, phrase) for phrase in girls_only_phrases):
                return (False, "Solo chicas")
        elif gender == "chica":
            boys_only_phrases = (
                "solo chicos",
                "solo chico",
                "only boys",
                "boys only",
                "buscamos chico",
            )
            if any(_contains_phrase(norm_combined, phrase) for phrase in boys_only_phrases):
                return (False, "Solo chicos")

    return (True, "OK")
