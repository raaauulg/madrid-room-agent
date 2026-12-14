"""Market connectors package and shared listing normalization utilities."""

from __future__ import annotations

import hashlib
import inspect
import json
import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlparse, urlunparse

from src.core.models import RoomListing

if TYPE_CHECKING:
    from src.connectors.aggregator import harvest_all_sources
    from src.connectors.apify_connector import fetch_via_apify
    from src.connectors.email_alerts import fetch_via_email_alerts
    from src.connectors.idealista_mcp import (
        fetch_via_claude_remote_mcp,
        fetch_via_custom_mcp_servers,
    )

__all__ = [
    "canonicalize_url",
    "detect_portal",
    "emit_progress",
    "extract_external_id",
    "extract_json_array",
    "fetch_via_apify",
    "fetch_via_claude_remote_mcp",
    "fetch_via_custom_mcp_servers",
    "fetch_via_email_alerts",
    "harvest_all_sources",
    "is_stopped",
    "make_listing_id",
    "normalize_listing_dict",
    "parse_float",
    "parse_price_eur",
]

_PORTAL_DOMAINS: tuple[tuple[str, str], ...] = (
    ("idealista.com", "idealista"),
    ("badi.com", "badi"),
    ("fotocasa.es", "fotocasa"),
    ("pisos.com", "pisos"),
    ("habitaclia.com", "habitaclia"),
    ("spotahome.com", "spotahome"),
)


async def emit_progress(on_progress: Callable[..., Any] | None, message: str) -> None:
    """Invoke a sync or async progress callback safely without raising."""
    if on_progress is None:
        return
    try:
        result = on_progress(message)
        if inspect.isawaitable(result):
            await result
    except Exception:
        pass


def is_stopped(stop_event: Any) -> bool:
    """Return True if an asyncio/threading Event-like object is set."""
    if stop_event is None:
        return False
    checker = getattr(stop_event, "is_set", None)
    if callable(checker):
        try:
            return bool(checker())
        except Exception:
            return False
    return False


def canonicalize_url(url: str) -> str:
    """Normalize a listing URL by stripping query params, fragments, and trailing slashes."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if not parsed.scheme and parsed.netloc:
        parsed = parsed._replace(scheme="https")
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = re.sub(r"/{2,}", "/", parsed.path or "/").rstrip("/") or "/"
    return urlunparse((scheme, netloc, path, "", "", ""))


def detect_portal(url: str, fallback: str = "idealista") -> str:
    """Infer portal name from a listing URL."""
    lower = (url or "").lower()
    for domain, portal in _PORTAL_DOMAINS:
        if domain in lower:
            return portal
    return fallback


def extract_external_id(url: str, portal: str = "") -> str:
    """Extract a portal-specific listing ID from a URL, or fall back to a URL hash."""
    clean = canonicalize_url(url)
    effective_portal = portal or detect_portal(clean)

    if effective_portal == "idealista":
        m = re.search(r"/inmueble/(\d+)", clean)
        if m:
            return m.group(1)
    elif effective_portal == "badi":
        m = re.search(r"/rooms?/([A-Za-z0-9_-]+)", clean)
        if m:
            return m.group(1)
    elif effective_portal == "fotocasa":
        m = re.search(r"/(\d{6,})(?:/|$)", clean)
        if m:
            return m.group(1)
    elif effective_portal == "pisos":
        m = re.search(r"/([0-9]+[_-][0-9]+|\d{5,})(?:/|$)", clean)
        if m:
            return m.group(1)

    m_generic = re.search(r"/(\d{5,})(?:/|$)", clean)
    if m_generic:
        return m_generic.group(1)
    if clean:
        return hashlib.sha1(clean.encode("utf-8")).hexdigest()[:12]
    return ""


def make_listing_id(portal: str, external_id: str, url: str) -> str:
    """Build a canonical RoomListing.id from portal, external_id, and URL."""
    clean_portal = (portal or detect_portal(url) or "unknown").strip().lower()
    clean_ext = (external_id or "").strip() or extract_external_id(url, clean_portal)
    return f"{clean_portal}:{clean_ext}"


def parse_price_eur(value: Any) -> int:
    """Parse an integer EUR price from ints, floats, or localized price strings."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(round(value)))

    text = str(value).strip()
    if not text:
        return 0
    m = re.search(r"(\d[\d.,]*)", text)
    if not m:
        return 0
    num_str = m.group(1)
    # Spanish thousands separator: 1.200 or 1.200,00
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", num_str):
        num_str = num_str.split(",")[0].replace(".", "")
    elif "," in num_str and "." not in num_str:
        # Either 1,200 (thousands) or 650,50 (decimal)
        parts = num_str.split(",")
        if len(parts) == 2 and len(parts[1]) == 3:
            num_str = "".join(parts)
        else:
            num_str = parts[0]
    else:
        num_str = num_str.replace(",", "")
    try:
        return max(0, int(round(float(num_str))))
    except ValueError:
        return 0


def parse_float(value: Any) -> float | None:
    """Parse a positive float (e.g. room size in m2) from numbers or strings."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    text = str(value).strip().replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    if not m:
        return None
    try:
        parsed = float(m.group(1))
        return parsed if parsed > 0 else None
    except ValueError:
        return None


def _parse_int_opt(value: Any) -> int | None:
    """Parse an optional positive integer."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        val = int(value)
        return val if val >= 0 else None
    m = re.search(r"(\d+)", str(value))
    return int(m.group(1)) if m else None


def extract_json_array(text: str) -> list[dict[str, Any]]:
    """Extract a list of dicts from an LLM response that contains a JSON array."""
    if not text or not text.strip():
        return []

    candidates: list[str] = [text.strip()]
    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    candidates.extend(block.strip() for block in fenced if block.strip())

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, list):
                return [item for item in parsed if isinstance(item, dict)]
            if isinstance(parsed, dict):
                for key in ("listings", "results", "items", "properties", "data"):
                    nested = parsed.get(key)
                    if isinstance(nested, list):
                        return [item for item in nested if isinstance(item, dict)]
        except json.JSONDecodeError:
            pass

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch != "[":
            continue
        try:
            obj, _ = decoder.raw_decode(text, idx)
            if isinstance(obj, list):
                return [item for item in obj if isinstance(item, dict)]
        except json.JSONDecodeError:
            continue

    return []


def _coerce_photo_urls(raw: Any) -> list[str]:
    """Normalize photo URL lists from strings or dicts."""
    if not raw:
        return []
    if isinstance(raw, str):
        return [raw.strip()] if raw.strip().startswith("http") else []
    urls: list[str] = []
    if isinstance(raw, dict):
        raw = raw.get("images") or raw.get("photos") or raw.get("urls") or []
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, str) and entry.strip().startswith("http"):
                urls.append(entry.strip())
            elif isinstance(entry, dict):
                for key in ("url", "src", "href", "imageUrl", "original"):
                    val = entry.get(key)
                    if isinstance(val, str) and val.strip().startswith("http"):
                        urls.append(val.strip())
                        break
    return list(dict.fromkeys(urls))


def _coerce_str_list(raw: Any) -> list[str]:
    """Normalize attribute/tag lists into deduplicated non-empty strings."""
    if not raw:
        return []
    if isinstance(raw, str):
        return [s.strip() for s in re.split(r"[,;|]", raw) if s.strip()]
    if isinstance(raw, list):
        out: list[str] = []
        for item in raw:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                label = item.get("name") or item.get("label") or item.get("text")
                if isinstance(label, str) and label.strip():
                    out.append(label.strip())
        return list(dict.fromkeys(out))
    return []


def _pick_first_str(item: dict[str, Any], *keys: str) -> str:
    """Return the first non-empty string value among candidate keys."""
    for key in keys:
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return str(val)
    return ""


def normalize_listing_dict(
    item: dict[str, Any],
    default_portal: str = "idealista",
    default_zone: str = "",
) -> RoomListing | None:
    """Convert a raw dict from MCP/Apify into a validated RoomListing, or None if invalid."""
    if not isinstance(item, dict):
        return None

    url = _pick_first_str(
        item, "url", "link", "propertyUrl", "detailUrl", "webUrl", "href"
    )
    ext_hint = _pick_first_str(
        item, "external_id", "propertyCode", "adId", "listingId", "id"
    )

    if url.startswith("/") and default_portal == "idealista":
        url = f"https://www.idealista.com{url}"
    if not url and ext_hint and default_portal == "idealista" and ext_hint.isdigit():
        url = f"https://www.idealista.com/inmueble/{ext_hint}/"
    if not url or not url.startswith("http"):
        return None

    portal = _pick_first_str(item, "portal") or detect_portal(url, default_portal)
    external_id = ext_hint or extract_external_id(url, portal)
    listing_id = make_listing_id(portal, external_id, url)

    # Price extraction supports nested Apify priceInfo dicts as well as flat fields
    raw_price = (
        item.get("price_eur")
        or item.get("price")
        or item.get("monthlyPrice")
        or item.get("rent")
    )
    if raw_price is None and isinstance(item.get("priceInfo"), dict):
        price_info = item["priceInfo"]
        if isinstance(price_info.get("price"), dict):
            raw_price = price_info["price"].get("amount")
        else:
            raw_price = price_info.get("amount") or price_info.get("price")
    price_eur = parse_price_eur(raw_price)

    zone = (
        _pick_first_str(
            item, "zone", "district", "neighborhood", "neighbourhood", "location", "area"
        )
        or default_zone
    )
    address = _pick_first_str(item, "address", "street", "ubicacion")
    title = _pick_first_str(item, "title", "name", "headline", "suggestedTitle")
    description = _pick_first_str(
        item, "description", "comment", "body", "snippet", "summary"
    )

    size_m2 = parse_float(
        item.get("size_m2") or item.get("size") or item.get("surface") or item.get("area_m2")
    )
    num_rooms = _parse_int_opt(
        item.get("num_rooms") or item.get("rooms") or item.get("bedrooms")
    )
    floor = _pick_first_str(item, "floor", "planta")

    raw_ext = item.get("exterior")
    exterior: bool | None = raw_ext if isinstance(raw_ext, bool) else None

    photos = _coerce_photo_urls(
        item.get("photo_urls")
        or item.get("photos")
        or item.get("images")
        or item.get("multimedia")
        or item.get("thumbnail")
    )

    contact_phone = _pick_first_str(item, "contact_phone", "phone", "phoneNumber")
    advertiser_name = _pick_first_str(
        item, "advertiser_name", "contactName", "advertiser", "ownerName"
    )
    advertiser_type = _pick_first_str(
        item, "advertiser_type", "userType", "contactType"
    )
    if not contact_phone and isinstance(item.get("contactInfo"), dict):
        ci = item["contactInfo"]
        contact_phone = _pick_first_str(ci, "phone", "phone1", "commercialName")
        if not advertiser_name:
            advertiser_name = _pick_first_str(ci, "contactName", "commercialName")
        if not advertiser_type:
            advertiser_type = _pick_first_str(ci, "userType")

    raw_attributes = _coerce_str_list(
        item.get("raw_attributes")
        or item.get("attributes")
        or item.get("features")
        or item.get("highlights")
    )
    published_text = _pick_first_str(
        item, "published_text", "published", "publishedAt", "updatedAt"
    )
    discovered_at = _pick_first_str(item, "discovered_at") or datetime.now(
        timezone.utc
    ).isoformat()

    return RoomListing(
        id=listing_id,
        portal=portal,
        external_id=external_id,
        url=url,
        title=title,
        price_eur=price_eur,
        zone=zone,
        address=address,
        size_m2=size_m2,
        num_rooms=num_rooms,
        floor=floor,
        exterior=exterior,
        description=description,
        photo_urls=photos,
        contact_phone=contact_phone,
        advertiser_name=advertiser_name,
        advertiser_type=advertiser_type,
        raw_attributes=raw_attributes,
        published_text=published_text,
        discovered_at=discovered_at,
        details_enriched=bool(item.get("details_enriched", False)),
    )


def __getattr__(name: str) -> Any:
    """Lazily expose connector functions without circular top-level imports."""
    if name in ("fetch_via_claude_remote_mcp", "fetch_via_custom_mcp_servers"):
        from src.connectors import idealista_mcp

        return getattr(idealista_mcp, name)
    if name == "fetch_via_apify":
        from src.connectors import apify_connector

        return apify_connector.fetch_via_apify
    if name == "fetch_via_email_alerts":
        from src.connectors import email_alerts

        return email_alerts.fetch_via_email_alerts
    if name == "harvest_all_sources":
        from src.connectors import aggregator

        return aggregator.harvest_all_sources
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
