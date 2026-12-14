"""IMAP email alert parser for Idealista, Badi, Fotocasa, and Pisos.com."""

from __future__ import annotations

import asyncio
import email
import imaplib
import re
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.message import Message
from typing import Any, Callable
from urllib.parse import unquote

from bs4 import BeautifulSoup

from src.connectors import (
    canonicalize_url,
    detect_portal,
    emit_progress,
    extract_external_id,
    make_listing_id,
    parse_price_eur,
)
from src.core.config import get_env_settings
from src.core.models import RoomListing

_IMAP_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
_ALERT_DOMAINS = ("idealista.com", "badi.com", "fotocasa.es", "pisos.com")

_LISTING_URL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "idealista",
        re.compile(
            r"https?://(?:www\.)?idealista\.com/(?:[a-z]{2}/)?inmueble/\d+/?",
            re.IGNORECASE,
        ),
    ),
    (
        "badi",
        re.compile(
            r"https?://(?:www\.)?badi\.com/(?:[a-z]{2}/)?rooms?/[A-Za-z0-9_-]+/?",
            re.IGNORECASE,
        ),
    ),
    (
        "fotocasa",
        re.compile(
            r"https?://(?:www\.)?fotocasa\.es/(?:[a-z]{2}/)?(?:compartir|alquiler)/[^\s\"'<>?#]+/\d+/d/?",
            re.IGNORECASE,
        ),
    ),
    (
        "pisos",
        re.compile(
            r"https?://(?:www\.)?pisos\.com/(?:alquiler|habitacion)[^\s\"'<>?#]+",
            re.IGNORECASE,
        ),
    ),
)

_PRICE_REGEX = re.compile(r"(?:(\d{2,4}(?:[.,]\d{3})?)\s*€|€\s*(\d{2,4}(?:[.,]\d{3})?))")
_SIZE_REGEX = re.compile(r"(\d{1,3}(?:[.,]\d)?)\s*m(?:²|2)\b", re.IGNORECASE)


def _format_imap_since(days_back: int = 3) -> str:
    """Format an RFC 3501 IMAP SINCE date using locale-independent English months."""
    target = datetime.now(timezone.utc) - timedelta(days=days_back)
    return f"{target.day:02d}-{_IMAP_MONTHS[target.month - 1]}-{target.year}"


def _decode_mime_header(value: str | None) -> str:
    """Decode MIME-encoded email headers cleanly."""
    if not value:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts).strip()


def _extract_email_bodies(msg: Message) -> tuple[str, str]:
    """Return (html_body, text_body) decoded from a MIME Message."""
    html_parts: list[str] = []
    text_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            disposition = (part.get("Content-Disposition") or "").lower()
            if "attachment" in disposition:
                continue
            ctype = (part.get_content_type() or "").lower()
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/html":
                html_parts.append(decoded)
            elif ctype == "text/plain":
                text_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if (msg.get_content_type() or "").lower() == "text/html":
                html_parts.append(decoded)
            else:
                text_parts.append(decoded)

    return "\n".join(html_parts), "\n".join(text_parts)


def _extract_target_url(raw_href: str) -> tuple[str, str] | None:
    """Match a portal listing URL directly or inside an unquoted redirect href."""
    if not raw_href:
        return None
    for candidate in (raw_href, unquote(raw_href)):
        for portal, pattern in _LISTING_URL_PATTERNS:
            m = pattern.search(candidate)
            if m:
                clean = canonicalize_url(m.group(0))
                if portal == "idealista" and not clean.endswith("/"):
                    clean = f"{clean}/"
                return portal, clean
    return None


def _extract_price_from_text(text: str) -> int:
    """Find the first EUR price match (e.g. '650 €') in snippet text."""
    m = _PRICE_REGEX.search(text or "")
    if not m:
        return 0
    raw = m.group(1) or m.group(2) or ""
    return parse_price_eur(raw)


def _extract_size_from_text(text: str) -> float | None:
    """Find room size in m2 from snippet text if present."""
    m = _SIZE_REGEX.search(text or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except ValueError:
        return None


def _infer_zone(text: str, candidate_zones: list[str]) -> str:
    """Match any configured Madrid zone name inside text."""
    lower = (text or "").lower()
    for zone in candidate_zones:
        if zone.lower() in lower:
            return zone
    return ""


def _parse_listings_from_email(
    msg: Message,
    candidate_zones: list[str],
) -> list[RoomListing]:
    """Extract RoomListing objects from a single portal alert email."""
    subject = _decode_mime_header(msg.get("Subject"))
    sender = _decode_mime_header(msg.get("From"))
    date_header = _decode_mime_header(msg.get("Date"))
    html_body, text_body = _extract_email_bodies(msg)

    sender_lower = sender.lower()
    body_blob = f"{sender_lower} {html_body[:4000].lower()} {text_body[:4000].lower()}"
    if not any(domain in body_blob for domain in _ALERT_DOMAINS):
        return []

    found: dict[str, RoomListing] = {}
    now_iso = datetime.now(timezone.utc).isoformat()

    if html_body:
        soup = BeautifulSoup(html_body, "html.parser")
        for anchor in soup.find_all("a", href=True):
            matched = _extract_target_url(str(anchor["href"]))
            if not matched:
                continue
            portal, clean_url = matched
            external_id = extract_external_id(clean_url, portal)
            listing_id = make_listing_id(portal, external_id, clean_url)

            link_text = " ".join(anchor.get_text(" ", strip=True).split())
            container = anchor.find_parent(["tr", "td", "div", "li", "p"])
            snippet = (
                " ".join(container.get_text(" ", strip=True).split())
                if container is not None
                else link_text
            )
            snippet = snippet[:600]

            title = link_text
            if not title or len(title) < 6 or title.lower() in ("ver anuncio", "ver más", "see listing"):
                title = f"Habitación en {portal.capitalize()} ({external_id})"

            price_eur = _extract_price_from_text(snippet) or _extract_price_from_text(subject)
            size_m2 = _extract_size_from_text(snippet)
            zone = _infer_zone(f"{title} {snippet} {subject}", candidate_zones)

            existing = found.get(listing_id)
            if existing is None:
                found[listing_id] = RoomListing(
                    id=listing_id,
                    portal=portal,
                    external_id=external_id,
                    url=clean_url,
                    title=title[:180],
                    price_eur=price_eur,
                    zone=zone,
                    size_m2=size_m2,
                    description=snippet,
                    published_text=date_header,
                    discovered_at=now_iso,
                )
            else:
                # Merge richer text/price if another anchor points to the same listing
                if existing.price_eur == 0 and price_eur > 0:
                    existing.price_eur = price_eur
                if len(title) > len(existing.title) and not title.startswith("Habitación en "):
                    existing.title = title[:180]
                if len(snippet) > len(existing.description):
                    existing.description = snippet
                if not existing.zone and zone:
                    existing.zone = zone
                if existing.size_m2 is None and size_m2 is not None:
                    existing.size_m2 = size_m2

    # Plain-text URL fallback
    plain_source = text_body or html_body
    for portal, pattern in _LISTING_URL_PATTERNS:
        for match in pattern.finditer(plain_source):
            clean_url = canonicalize_url(match.group(0))
            if portal == "idealista" and not clean_url.endswith("/"):
                clean_url = f"{clean_url}/"
            external_id = extract_external_id(clean_url, portal)
            listing_id = make_listing_id(portal, external_id, clean_url)
            if listing_id in found:
                continue

            start = max(0, match.start() - 180)
            end = min(len(plain_source), match.end() + 220)
            snippet = " ".join(plain_source[start:end].split())[:500]
            price_eur = _extract_price_from_text(snippet) or _extract_price_from_text(subject)
            zone = _infer_zone(f"{snippet} {subject}", candidate_zones)
            found[listing_id] = RoomListing(
                id=listing_id,
                portal=detect_portal(clean_url, portal),
                external_id=external_id,
                url=clean_url,
                title=subject[:180] or f"Habitación en {portal.capitalize()} ({external_id})",
                price_eur=price_eur,
                zone=zone,
                size_m2=_extract_size_from_text(snippet),
                description=snippet,
                published_text=date_header,
                discovered_at=now_iso,
            )

    return list(found.values())


def _scan_imap_sync(
    imap_host: str,
    imap_user: str,
    imap_password: str,
    imap_folder: str,
    candidate_zones: list[str],
    days_back: int = 3,
) -> list[RoomListing]:
    """Connect over IMAP4_SSL and extract listings from recent portal alerts."""
    since_date = _format_imap_since(days_back=days_back)
    listings: dict[str, RoomListing] = {}
    conn: imaplib.IMAP4_SSL | None = None

    try:
        conn = imaplib.IMAP4_SSL(imap_host, timeout=20)
        conn.login(imap_user, imap_password)
        status, _ = conn.select(imap_folder or "INBOX", readonly=True)
        if status != "OK":
            return []

        status, data = conn.search(None, f'(SINCE "{since_date}")')
        if status != "OK" or not data or not data[0]:
            return []

        msg_ids = data[0].split()[-150:]
        for msg_id in reversed(msg_ids):
            fetch_status, msg_data = conn.fetch(msg_id, "(RFC822)")
            if fetch_status != "OK" or not msg_data:
                continue
            raw_bytes = None
            for part in msg_data:
                if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
                    raw_bytes = part[1]
                    break
            if not raw_bytes:
                continue
            parsed_msg = email.message_from_bytes(raw_bytes)
            for item in _parse_listings_from_email(parsed_msg, candidate_zones):
                if item.id not in listings:
                    listings[item.id] = item
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            try:
                conn.logout()
            except Exception:
                pass

    return list(listings.values())


async def fetch_via_email_alerts(
    filters: dict[str, Any],
    settings: dict[str, Any],
    on_progress: Callable[..., Any] | None = None,
) -> list[RoomListing]:
    """Scan recent IMAP email alerts from Idealista/Badi/Fotocasa/Pisos.com."""
    market_cfg = settings.get("market_scraping") or {}
    if not market_cfg.get("enable_email_alerts"):
        return []

    env = get_env_settings()
    if not env.imap_user.strip() or not env.imap_password.strip():
        await emit_progress(
            on_progress,
            "[Email Alerts] IMAP_USER o IMAP_PASSWORD vacíos; omitiendo lectura de correo.",
        )
        return []

    zones_cfg = filters.get("zones") or {}
    candidate_zones = [
        str(z).strip()
        for z in [*(zones_cfg.get("preferred") or []), *(zones_cfg.get("acceptable") or [])]
        if str(z).strip()
    ]

    await emit_progress(
        on_progress,
        f"[Email Alerts] Escaneando alertas IMAP (últimos 3 días) en {env.imap_host}...",
    )
    try:
        listings = await asyncio.to_thread(
            _scan_imap_sync,
            env.imap_host.strip() or "imap.gmail.com",
            env.imap_user.strip(),
            env.imap_password,
            env.imap_folder.strip() or "INBOX",
            candidate_zones,
            3,
        )
        await emit_progress(
            on_progress,
            f"[Email Alerts] Extraídos {len(listings)} anuncios desde alertas de correo.",
        )
        return listings
    except Exception as exc:
        await emit_progress(
            on_progress,
            f"[Email Alerts] Error leyendo alertas IMAP: {exc}",
        )
        return []
