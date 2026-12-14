"""Multi-source market harvest coordinator and listing deduplicator."""

from __future__ import annotations

from typing import Any, Callable

from src.connectors import canonicalize_url, emit_progress, is_stopped
from src.connectors.apify_connector import fetch_via_apify
from src.connectors.email_alerts import fetch_via_email_alerts
from src.connectors.idealista_mcp import (
    fetch_via_claude_remote_mcp,
    fetch_via_custom_mcp_servers,
)
from src.core.config import get_env_settings
from src.core.models import RoomListing


def _merge_listing(existing: RoomListing, incoming: RoomListing) -> RoomListing:
    """Merge two RoomListing instances representing the same property, keeping richer fields."""
    merged_title = existing.title
    if not merged_title or (
        incoming.title
        and (
            merged_title.startswith("Habitación en ")
            or len(incoming.title) > len(merged_title)
        )
    ):
        merged_title = incoming.title

    merged_photos = list(dict.fromkeys([*existing.photo_urls, *incoming.photo_urls]))
    merged_attrs = list(dict.fromkeys([*existing.raw_attributes, *incoming.raw_attributes]))

    return existing.model_copy(
        update={
            "external_id": existing.external_id or incoming.external_id,
            "title": merged_title,
            "price_eur": existing.price_eur if existing.price_eur > 0 else incoming.price_eur,
            "zone": existing.zone or incoming.zone,
            "address": existing.address or incoming.address,
            "size_m2": existing.size_m2 if existing.size_m2 is not None else incoming.size_m2,
            "num_rooms": (
                existing.num_rooms if existing.num_rooms is not None else incoming.num_rooms
            ),
            "floor": existing.floor or incoming.floor,
            "exterior": existing.exterior if existing.exterior is not None else incoming.exterior,
            "description": (
                incoming.description
                if len(incoming.description) > len(existing.description)
                else existing.description
            ),
            "photo_urls": merged_photos,
            "contact_phone": existing.contact_phone or incoming.contact_phone,
            "advertiser_name": existing.advertiser_name or incoming.advertiser_name,
            "advertiser_type": existing.advertiser_type or incoming.advertiser_type,
            "raw_attributes": merged_attrs,
            "published_text": existing.published_text or incoming.published_text,
            "discovered_at": existing.discovered_at or incoming.discovered_at,
            "details_enriched": existing.details_enriched or incoming.details_enriched,
        }
    )


def _deduplicate_listings(listings: list[RoomListing]) -> list[RoomListing]:
    """Deduplicate listings in-memory by canonical listing.id and normalized URL."""
    ordered: list[RoomListing] = []
    index_by_key: dict[str, int] = {}

    for item in listings:
        norm_url = canonicalize_url(item.url)
        keys = [k for k in (item.id.strip(), norm_url) if k]
        matched_idx: int | None = None
        for key in keys:
            if key in index_by_key:
                matched_idx = index_by_key[key]
                break

        if matched_idx is None:
            idx = len(ordered)
            ordered.append(item)
            for key in keys:
                index_by_key[key] = idx
        else:
            ordered[matched_idx] = _merge_listing(ordered[matched_idx], item)
            for key in keys:
                index_by_key[key] = matched_idx

    return ordered


async def harvest_all_sources(
    filters: dict[str, Any],
    settings: dict[str, Any],
    on_progress: Callable[..., Any] | None = None,
    stop_event: Any = None,
) -> dict[str, Any]:
    """Run all enabled market connectors in priority order and deduplicate results."""
    market_cfg = settings.get("market_scraping") or {}
    source_counts: dict[str, int] = {
        "mcp": 0,
        "apify": 0,
        "email": 0,
        "browser": 0,
    }
    raw_collected: list[RoomListing] = []

    # 1. Idealista Remote MCP + custom MCP servers
    if not is_stopped(stop_event) and market_cfg.get("enable_claude_remote_mcp", True):
        mcp_items: list[RoomListing] = []
        try:
            mcp_items.extend(
                await fetch_via_claude_remote_mcp(
                    filters, settings, on_progress=on_progress
                )
            )
        except Exception as exc:
            await emit_progress(on_progress, f"[Aggregator] Fallo en Idealista MCP: {exc}")

        if not is_stopped(stop_event) and market_cfg.get("custom_mcp_servers"):
            try:
                mcp_items.extend(
                    await fetch_via_custom_mcp_servers(
                        filters, settings, on_progress=on_progress
                    )
                )
            except Exception as exc:
                await emit_progress(on_progress, f"[Aggregator] Fallo en Custom MCP: {exc}")

        source_counts["mcp"] = len(mcp_items)
        raw_collected.extend(mcp_items)

    # 2. Apify MCP / REST v2
    env = get_env_settings()
    if (
        not is_stopped(stop_event)
        and market_cfg.get("enable_apify_mcp", True)
        and env.apify_api_token.strip()
    ):
        try:
            apify_items = await fetch_via_apify(
                filters, settings, on_progress=on_progress
            )
            source_counts["apify"] = len(apify_items)
            raw_collected.extend(apify_items)
        except Exception as exc:
            await emit_progress(on_progress, f"[Aggregator] Fallo en Apify: {exc}")

    # 3. IMAP Email Alerts
    if not is_stopped(stop_event) and market_cfg.get("enable_email_alerts", False):
        try:
            email_items = await fetch_via_email_alerts(
                filters, settings, on_progress=on_progress
            )
            source_counts["email"] = len(email_items)
            raw_collected.extend(email_items)
        except Exception as exc:
            await emit_progress(on_progress, f"[Aggregator] Fallo en Email Alerts: {exc}")

    captcha_paused = False

    # 4. Playwright Browser Harvester (lazy import to avoid circular imports)
    if not is_stopped(stop_event) and market_cfg.get("enable_browser_harvester", True):
        harvest_madrid_via_browser = None
        try:
            from src.sender.market_harvester import (
                harvest_madrid_via_browser as _browser_harvester,
            )

            harvest_madrid_via_browser = _browser_harvester
        except ImportError as exc:
            await emit_progress(
                on_progress,
                f"[Aggregator] Harvester de navegador no disponible ({exc}); omitiendo.",
            )

        if harvest_madrid_via_browser is not None:
            try:
                browser_items = await harvest_madrid_via_browser(
                    filters,
                    settings,
                    on_progress=on_progress,
                    stop_event=stop_event,
                )
                source_counts["browser"] = len(browser_items)
                raw_collected.extend(browser_items)
            except Exception as exc:
                partial = list(getattr(exc, "partial_listings", None) or [])
                if partial or exc.__class__.__name__ == "CaptchaDetectedError":
                    captcha_paused = True
                    source_counts["browser"] = len(partial)
                    raw_collected.extend(partial)
                    await emit_progress(
                        on_progress,
                        f"[Aggregator] Verificación humana detectada en navegador ({exc}); "
                        f"conservando {len(partial)} anuncios capturados previamente.",
                    )
                else:
                    await emit_progress(
                        on_progress, f"[Aggregator] Fallo en Browser Harvester: {exc}"
                    )

    merged = _deduplicate_listings(raw_collected)
    await emit_progress(
        on_progress,
        f"[Aggregator] Cosecha completada: {len(merged)} anuncios únicos "
        f"(MCP={source_counts['mcp']}, Apify={source_counts['apify']}, "
        f"Email={source_counts['email']}, Browser={source_counts['browser']}).",
    )
    return {
        "listings": merged,
        "source_counts": source_counts,
        "captcha_paused": captcha_paused,
    }
