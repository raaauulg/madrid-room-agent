"""Browser-based market harvester and listing detail enricher for Madrid rooms."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import random
import re
import unicodedata
from typing import Any, Callable
from urllib.parse import urljoin

from playwright.async_api import Page

from src.core.models import RoomListing
from src.sender.browser_session import (
    CaptchaDetectedError,
    detect_human_verification,
    emit_progress,
    interruptible_sleep,
    is_stopped,
    persistent_browser_session,
)

logger = logging.getLogger(__name__)

IDEALISTA_BASE_URL = "https://www.idealista.com"
IDEALISTA_FALLBACK_URL = (
    "https://www.idealista.com/alquiler-habitacion/madrid-madrid/?ordenado-por=fecha-publicacion-desc"
)
BADI_MADRID_URL = "https://badi.com/es/s/Madrid--Espa%C3%B1a"

IDEALISTA_DISTRICT_SLUGS: dict[str, str] = {
    "Centro": "madrid/centro",
    "Chamberí": "madrid/chamberi",
    "Vallehermoso": "madrid/chamberi/vallehermoso",
    "Gaztambide": "madrid/chamberi/gaztambide",
    "Arapiles": "madrid/chamberi/arapiles",
    "Trafalgar": "madrid/chamberi/trafalgar",
    "Almagro": "madrid/chamberi/almagro",
    "Ríos Rosas": "madrid/chamberi/nuevos-ministerios-rios-rosas",
    "Cuatro Caminos": "madrid/tetuan/cuatro-caminos",
    "Ciudad Universitaria": "madrid/moncloa/ciudad-universitaria",
    "Argüelles": "madrid/moncloa/arguelles",
    "Moncloa-Aravaca": "madrid/moncloa",
    "Justicia": "madrid/centro/chueca-justicia",
    "Chueca": "madrid/centro/chueca-justicia",
    "Malasaña": "madrid/centro/malasana-universidad",
    "Sol": "madrid/centro/sol",
    "Lavapiés": "madrid/centro/lavapies-embajadores",
    "Retiro": "madrid/retiro",
    "Ibiza": "madrid/retiro/ibiza",
    "Jerónimos": "madrid/retiro/jeronimos",
    "Salamanca": "madrid/barrio-de-salamanca",
    "Recoletos": "madrid/barrio-de-salamanca/recoletos",
    "Goya": "madrid/barrio-de-salamanca/goya",
    "Lista": "madrid/barrio-de-salamanca/lista",
    "Castellana": "madrid/barrio-de-salamanca/castellana",
    "Guindalera": "madrid/barrio-de-salamanca/guindalera",
    "Chamartín": "madrid/chamartin",
    "Prosperidad": "madrid/chamartin/prosperidad",
    "Arganzuela": "madrid/arganzuela",
    "Delicias": "madrid/arganzuela/delicias",
    "Atocha": "madrid/arganzuela/palos-de-moguer",
    "Tetuán": "madrid/tetuan",
    "Casa de Campo": "madrid/moncloa/casa-de-campo",
    "Ciudad Lineal": "madrid/ciudad-lineal",
    "Latina": "madrid/latina",
    "Carabanchel": "madrid/carabanchel",
    "Usera": "madrid/usera",
    "Puente de Vallecas": "madrid/puente-de-vallecas",
    "Moratalaz": "madrid/moratalaz",
    "Hortaleza": "madrid/hortaleza",
}


def _normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value or "")
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_only).strip().lower()


_NORMALIZED_DISTRICT_SLUGS: dict[str, str] = {
    _normalize_text(name): slug for name, slug in IDEALISTA_DISTRICT_SLUGS.items()
}


def _resolve_zone_targets(filters: dict[str, Any]) -> list[tuple[str, str]]:
    """Return ordered (zone_label, idealista_slug) pairs from filters."""
    zones_cfg = filters.get("zones", {}) if isinstance(filters, dict) else {}
    preferred = zones_cfg.get("preferred") or []
    acceptable = zones_cfg.get("acceptable") or []
    excluded = {_normalize_text(z) for z in (zones_cfg.get("excluded") or [])}

    targets: list[tuple[str, str]] = []
    seen_slugs: set[str] = set()

    for zone_name in [*preferred, *acceptable]:
        norm = _normalize_text(str(zone_name))
        if not norm or norm in excluded:
            continue
        slug = _NORMALIZED_DISTRICT_SLUGS.get(norm)
        if slug and slug not in seen_slugs:
            seen_slugs.add(slug)
            targets.append((str(zone_name), slug))

    if not targets:
        targets.append(("Madrid (general)", "madrid-madrid"))

    return targets


def _build_idealista_search_url(slug: str, page_num: int) -> str:
    if not slug or slug == "madrid-madrid":
        if page_num <= 1:
            return IDEALISTA_FALLBACK_URL
        return (
            f"{IDEALISTA_BASE_URL}/alquiler-habitacion/madrid-madrid/"
            f"pagina-{page_num}.htm?ordenado-por=fecha-publicacion-desc"
        )
    if page_num <= 1:
        return f"{IDEALISTA_BASE_URL}/alquiler-habitacion/{slug}/?ordenado-por=fecha-publicacion-desc"
    return (
        f"{IDEALISTA_BASE_URL}/alquiler-habitacion/{slug}/"
        f"pagina-{page_num}.htm?ordenado-por=fecha-publicacion-desc"
    )


def _parse_int(text: str | None, default: int = 0) -> int:
    if not text:
        return default
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) if digits else default


def _parse_detail_tokens(detail_tokens: list[str], extra_tags: list[str]) -> dict[str, Any]:
    num_rooms: int | None = None
    size_m2: float | None = None
    floor: str = ""
    exterior: bool | None = None

    all_tokens = [t.strip() for t in [*detail_tokens, *extra_tags] if t and t.strip()]
    normalized_attrs: list[str] = list(dict.fromkeys(all_tokens))

    for tok in all_tokens:
        low = _normalize_text(tok)

        if num_rooms is None:
            m_hab = re.search(r"(\d+)\s*hab", low)
            if m_hab:
                num_rooms = int(m_hab.group(1))

        if size_m2 is None:
            m_m2 = re.search(r"(\d+)\s*m2|(\d+)\s*m²", tok.lower())
            if m_m2:
                val = m_m2.group(1) or m_m2.group(2)
                if val:
                    size_m2 = float(val)

        if exterior is None:
            if "exterior" in low:
                exterior = True
            elif "interior" in low:
                exterior = False

        if not floor and any(
            kw in low for kw in ("planta", "bajo", "entreplanta", "atico", "sotano", "semisotano")
        ):
            floor = tok

        if "no se permite fumar" in low or "no fumar" in low:
            normalized_attrs.append("smoking_allowed:false")
        elif "se permite fumar" in low or "fumadores" in low:
            normalized_attrs.append("smoking_allowed:true")

        if "solo chicas" in low or low == "chicas":
            normalized_attrs.append("gender_preference:chicas")
        elif "solo chicos" in low or low == "chicos":
            normalized_attrs.append("gender_preference:chicos")

        if "parejas" in low:
            normalized_attrs.append(f"couples_allowed:{'false' if 'no' in low else 'true'}")

        if "mascotas" in low:
            normalized_attrs.append(f"pets_allowed:{'false' if 'no' in low else 'true'}")

    return {
        "num_rooms": num_rooms,
        "size_m2": size_m2,
        "floor": floor,
        "exterior": exterior,
        "raw_attributes": list(dict.fromkeys(normalized_attrs)),
    }


async def _extract_idealista_cards(page: Page) -> list[dict[str, Any]]:
    return await page.evaluate(
        """
        () => {
            const articles = Array.from(document.querySelectorAll('article.item'));
            return articles.map((article) => {
                const linkEl = article.querySelector('a.item-link');
                const href = linkEl ? (linkEl.getAttribute('href') || '') : '';
                let extId = article.getAttribute('data-element-id') || '';
                if (!extId && href) {
                    const match = href.match(/\\/inmueble\\/(\\d+)\\//);
                    if (match) extId = match[1];
                }
                const title = linkEl ? (linkEl.innerText || '').trim() : '';
                const priceEl = article.querySelector('.item-price');
                const priceText = priceEl ? (priceEl.innerText || '').trim() : '';

                const details = Array.from(article.querySelectorAll('.item-detail'))
                    .map((el) => (el.innerText || '').trim())
                    .filter(Boolean);

                const extraTags = Array.from(
                    article.querySelectorAll('.item-parking, .item-tags span, .listing-tags span, .item-ribbon')
                )
                    .map((el) => (el.innerText || '').trim())
                    .filter(Boolean);

                const descEl = article.querySelector('.item-description, .ellipsis');
                const description = descEl ? (descEl.innerText || '').trim() : '';

                const imgs = Array.from(article.querySelectorAll('.item-gallery img, img'));
                const photoUrls = [];
                const seenPhotos = new Set();
                for (const img of imgs) {
                    const candidates = [
                        img.getAttribute('data-ondemand-img'),
                        img.getAttribute('data-src'),
                        img.getAttribute('data-lazy'),
                        img.getAttribute('src'),
                    ];
                    for (const rawUrl of candidates) {
                        if (!rawUrl) continue;
                        const clean = rawUrl.trim();
                        if (
                            !clean ||
                            clean.startsWith('data:') ||
                            clean.endsWith('.svg') ||
                            clean.includes('logo') ||
                            clean.includes('placeholder')
                        ) {
                            continue;
                        }
                        if (!seenPhotos.has(clean)) {
                            seenPhotos.add(clean);
                            photoUrls.push(clean);
                        }
                    }
                }

                return {
                    extId,
                    href,
                    title,
                    priceText,
                    details,
                    extraTags,
                    description,
                    photoUrls,
                };
            });
        }
        """
    )


async def _harvest_badi_pages(
    page: Page,
    seen_ids: set[str],
    *,
    max_pages: int = 2,
    stop_event: Any = None,
) -> list[RoomListing]:
    """Best-effort public Badi Madrid scrape; skips gracefully on login/CAPTCHA."""
    results: list[RoomListing] = []
    for page_num in range(1, max_pages + 1):
        if is_stopped(stop_event):
            break

        url = BADI_MADRID_URL if page_num == 1 else f"{BADI_MADRID_URL}?page={page_num}"
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            await interruptible_sleep(random.uniform(1.8, 3.0), stop_event, step_seconds=0.5)
        except Exception as exc:
            logger.info("Badi page %s unreachable (%s); skipping Badi.", url, exc)
            break

        reason = await detect_human_verification(page)
        if reason:
            logger.info("Badi triggered human verification (%s); skipping Badi cleanly.", reason)
            break

        try:
            cards = await page.evaluate(
                """
                () => {
                    const links = Array.from(
                        document.querySelectorAll('a[href*="/es/r/"], a[href*="/rooms/"], [data-testid*="room"] a')
                    );
                    const out = [];
                    const seen = new Set();
                    for (const link of links) {
                        const href = link.getAttribute('href') || '';
                        if (!href || seen.has(href)) continue;
                        seen.add(href);
                        const card = link.closest('article, li, [data-testid*="card"], div') || link;
                        const text = (card.innerText || '').trim();
                        const priceMatch = text.match(/(\\d{3,4})\\s*€/);
                        const img = card.querySelector('img');
                        const imgSrc = img ? (img.getAttribute('src') || img.getAttribute('data-src') || '') : '';
                        const titleLine = text.split('\\n').map((s) => s.trim()).find((s) => s.length > 6 && !s.includes('€')) || 'Habitación en Madrid (Badi)';
                        out.push({
                            href,
                            title: titleLine.slice(0, 140),
                            priceText: priceMatch ? priceMatch[1] : '',
                            description: text.slice(0, 400),
                            photoUrl: imgSrc,
                        });
                    }
                    return out;
                }
                """
            )
        except Exception as exc:
            logger.debug("Badi card extraction failed on page %d: %s", page_num, exc)
            break

        if not cards:
            break

        for card in cards:
            href = card.get("href") or ""
            abs_url = urljoin("https://badi.com", href)
            m_id = re.search(r"/(\d+)(?:[/?#]|$)", href)
            ext_id = m_id.group(1) if m_id else re.sub(r"[^a-zA-Z0-9]+", "_", href).strip("_")[-24:]
            if not ext_id:
                continue
            listing_id = f"badi_{ext_id}"
            if listing_id in seen_ids:
                continue
            seen_ids.add(listing_id)

            photo_urls = [card["photoUrl"]] if card.get("photoUrl") else []
            results.append(
                RoomListing(
                    id=listing_id,
                    portal="badi",
                    external_id=ext_id,
                    url=abs_url,
                    title=card.get("title") or "Habitación en Madrid",
                    price_eur=_parse_int(card.get("priceText"), default=0),
                    zone="Madrid",
                    description=card.get("description") or "",
                    photo_urls=photo_urls,
                    raw_attributes=["portal:badi"],
                    discovered_at=datetime.now(timezone.utc).isoformat(),
                )
            )

    return results


async def harvest_madrid_via_browser(
    filters: dict[str, Any],
    settings: dict[str, Any],
    on_progress: Callable[..., Any] | None = None,
    stop_event: Any = None,
) -> list[RoomListing]:
    """Harvest Madrid room listings across configured districts using the persistent browser."""
    scraping_cfg = settings.get("market_scraping", {}) if isinstance(settings, dict) else {}
    max_pages_per_zone = max(1, int(scraping_cfg.get("max_pages_per_zone", 8)))
    zone_targets = _resolve_zone_targets(filters)

    listings: list[RoomListing] = []
    seen_ids: set[str] = set()

    await emit_progress(
        on_progress,
        f"Iniciando escaneo de mercado en {len(zone_targets)} distritos de Madrid...",
        stage="harvest",
        zones=len(zone_targets),
    )

    async with persistent_browser_session(headless=False) as context:
        page = await context.new_page()
        try:
            for zone_idx, (zone_name, slug) in enumerate(zone_targets, start=1):
                if is_stopped(stop_event):
                    break

                for page_num in range(1, max_pages_per_zone + 1):
                    if is_stopped(stop_event):
                        break

                    target_url = _build_idealista_search_url(slug, page_num)
                    await emit_progress(
                        on_progress,
                        f"[{zone_idx}/{len(zone_targets)}] {zone_name} · página {page_num}/{max_pages_per_zone}",
                        stage="harvest",
                        zone=zone_name,
                        page=page_num,
                        found=len(listings),
                    )

                    try:
                        await page.goto(target_url, wait_until="domcontentloaded", timeout=45_000)
                    except Exception as exc:
                        logger.warning("Failed to load %s: %s", target_url, exc)
                        break

                    # Immediate human-verification check before parsing anything.
                    reason = await detect_human_verification(page)
                    if reason:
                        raise CaptchaDetectedError(reason, partial_listings=listings)

                    # If Idealista redirected pagina-N back to page 1 (no more pages), stop this zone.
                    if page_num > 1 and f"pagina-{page_num}" not in (page.url or "").lower():
                        break

                    raw_cards = await _extract_idealista_cards(page)
                    if not raw_cards:
                        break

                    new_in_page = 0
                    for card in raw_cards:
                        ext_id = (card.get("extId") or "").strip()
                        href = (card.get("href") or "").strip()
                        if not ext_id or not href:
                            continue

                        listing_id = f"idealista_{ext_id}"
                        if listing_id in seen_ids:
                            continue
                        seen_ids.add(listing_id)

                        parsed_details = _parse_detail_tokens(
                            card.get("details") or [],
                            card.get("extraTags") or [],
                        )

                        abs_url = urljoin(IDEALISTA_BASE_URL, href)
                        photo_urls = [
                            urljoin(IDEALISTA_BASE_URL, p) for p in (card.get("photoUrls") or [])
                        ]

                        listing = RoomListing(
                            id=listing_id,
                            portal="idealista",
                            external_id=ext_id,
                            url=abs_url,
                            title=card.get("title") or f"Habitación en {zone_name}",
                            price_eur=_parse_int(card.get("priceText"), default=0),
                            zone=zone_name,
                            description=card.get("description") or "",
                            num_rooms=parsed_details["num_rooms"],
                            size_m2=parsed_details["size_m2"],
                            floor=parsed_details["floor"],
                            exterior=parsed_details["exterior"],
                            photo_urls=photo_urls,
                            raw_attributes=parsed_details["raw_attributes"],
                            discovered_at=datetime.now(timezone.utc).isoformat(),
                        )
                        listings.append(listing)
                        new_in_page += 1

                    if new_in_page == 0:
                        break

                    # Natural delay between pages (2.5-5.0s).
                    if await interruptible_sleep(random.uniform(2.5, 5.0), stop_event, step_seconds=0.5):
                        break

            # Best-effort Badi Madrid search (1-2 pages) if not stopped.
            if not is_stopped(stop_event):
                badi_listings = await _harvest_badi_pages(
                    page, seen_ids, max_pages=2, stop_event=stop_event
                )
                listings.extend(badi_listings)
        finally:
            try:
                if not page.is_closed():
                    await page.close()
            except Exception:
                pass

    await emit_progress(
        on_progress,
        f"Escaneo completado: {len(listings)} habitaciones capturadas.",
        stage="harvest_done",
        found=len(listings),
    )
    return listings


async def enrich_listings_details_via_browser(
    listings: list[RoomListing],
    max_photos: int = 15,
    on_progress: Callable[..., Any] | None = None,
    stop_event: Any = None,
) -> list[RoomListing]:
    """Visit individual listing pages to enrich description, photos, advertiser, and phone."""
    if not listings:
        return listings

    async with persistent_browser_session(headless=False) as context:
        page = await context.new_page()
        try:
            await _enrich_loop_on_page(
                page=page,
                listings=listings,
                max_photos=max_photos,
                on_progress=on_progress,
                stop_event=stop_event,
            )
        finally:
            try:
                if not page.is_closed():
                    await page.close()
            except Exception:
                pass

    return listings


async def _enrich_loop_on_page(
    *,
    page: Page,
    listings: list[RoomListing],
    max_photos: int,
    on_progress: Callable[..., Any] | None,
    stop_event: Any,
) -> None:
        for idx, listing in enumerate(listings, start=1):
            if is_stopped(stop_event):
                break

            if page.is_closed():
                try:
                    page = await page.context.new_page()
                except Exception:
                    logger.warning("Browser context closed; stopping enrichment cleanly.")
                    break

            url = getattr(listing, "url", "") or ""
            if not url:
                continue

            await emit_progress(
                on_progress,
                f"Enriqueciendo detalle {idx}/{len(listings)}: {getattr(listing, 'title', '')[:50]}",
                stage="enrich",
                current=idx,
                total=len(listings),
            )

            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            except Exception as exc:
                logger.warning("Failed to load detail URL %s: %s", url, exc)
                if "closed" in str(exc).lower():
                    try:
                        page = await page.context.new_page()
                    except Exception:
                        break
                continue

            reason = await detect_human_verification(page)
            if reason:
                raise CaptchaDetectedError(reason, partial_listings=listings)

            # Expand collapsed description ("Leer descripción completa" / "Ver más") & scroll to render full page
            try:
                await page.evaluate(
                    """
                    () => {
                        window.scrollBy(0, 700);
                        const btns = Array.from(document.querySelectorAll('button, a'));
                        for (const b of btns) {
                            const txt = (b.innerText || '').trim().toLowerCase();
                            if (
                                txt === 'ver más' ||
                                txt === 'leer más' ||
                                txt.includes('leer descripción completa') ||
                                txt.includes('ver descripción completa') ||
                                txt.includes('mostrar más')
                            ) {
                                try { b.click(); } catch {}
                            }
                        }
                    }
                    """
                )
                await asyncio.sleep(0.45)
            except Exception:
                pass

            try:
                detail_data = await page.evaluate(
                    """
                    (photoLimit) => {
                        const bodyText = (document.body && document.body.innerText ? document.body.innerText : '').toLowerCase();
                        const deactivated =
                            bodyText.includes('este anuncio ya no está publicado') ||
                            bodyText.includes('anuncio dado de baja') ||
                            bodyText.includes('este inmueble ya no está disponible');

                        const commentEl = document.querySelector('.comment p, .adCommentsLanguage, .comment, [data-testid="description"]');
                        const commentText = commentEl ? (commentEl.innerText || '').trim() : '';

                        const detailBlocks = Array.from(
                            document.querySelectorAll(
                                '#details, .details-property, .details-property_features, .ad-characteristics, [class*="characteristic"], [class*="description"]'
                            )
                        )
                            .map((el) => (el.innerText || '').trim())
                            .filter((t) => t.length > 10);

                        const mainEl = document.querySelector('main, #main-content, article.detail-info') || document.body;
                        const mainText = mainEl ? (mainEl.innerText || '').trim() : '';

                        const parts = [];
                        if (commentText) parts.push(commentText);
                        for (const blk of detailBlocks) {
                            if (!parts.some((p) => p.includes(blk))) {
                                parts.push(blk);
                            }
                        }
                        let fullDescription = parts.join('\\n\\n').trim();
                        if (fullDescription.length < 350 && mainText) {
                            fullDescription = mainText.slice(0, 4500);
                        } else if (fullDescription.length > 5000) {
                            fullDescription = fullDescription.slice(0, 5000);
                        }

                        const photoSet = new Set();
                        const seenImageKeys = new Set();
                        const addPhoto = (raw) => {
                            if (!raw || photoSet.size >= photoLimit) return;
                            const clean = raw.trim();
                            if (
                                !clean ||
                                !clean.startsWith('http') ||
                                clean.startsWith('data:') ||
                                clean.endsWith('.svg') ||
                                clean.includes('logo') ||
                                clean.includes('placeholder') ||
                                clean.includes('maps.googleapis') ||
                                clean.includes('avatar') ||
                                clean.includes('icon')
                            ) {
                                return;
                            }
                            const parts = clean.split('?')[0].split('/');
                            const dedupKey = parts.slice(-2).join('/').toLowerCase();
                            if (seenImageKeys.has(dedupKey)) return;
                            seenImageKeys.add(dedupKey);
                            photoSet.add(clean);
                        };

                        const photoEls = Array.from(
                            document.querySelectorAll(
                                '.detail-image-gallery img, .main-image img, .gallery-image-container img, picture img, picture source, [data-ondemand-img], [data-service-img]'
                            )
                        );
                        for (const el of photoEls) {
                            const candidates = [
                                el.getAttribute('data-service-img'),
                                el.getAttribute('data-ondemand-img'),
                                el.getAttribute('data-src'),
                                el.getAttribute('srcset') ? el.getAttribute('srcset').split(',')[0].trim().split(' ')[0] : '',
                                el.getAttribute('src'),
                            ];
                            for (const raw of candidates) {
                                addPhoto(raw);
                                if (photoSet.size >= photoLimit) break;
                            }
                            if (photoSet.size >= photoLimit) break;
                        }

                        // Extract remaining gallery images embedded in Idealista page HTML/scripts
                        if (photoSet.size < photoLimit) {
                            const html = document.documentElement ? document.documentElement.innerHTML : '';
                            const matches = html.match(/https:\\/\\/img\\d+\\.idealista\\.com\\/blur\\/[^"'\\s\\\\<>]+?\\.(?:jpg|jpeg|webp)/gi) || [];
                            for (const url of matches) {
                                if (url.includes('WEB_DETAIL') || url.includes('WEB_LISTING')) {
                                    addPhoto(url);
                                }
                                if (photoSet.size >= photoLimit) break;
                            }
                        }

                        const advNameEl = document.querySelector(
                            '.advertiser-name, .about-advertiser-name, .professional-name, .ide-box-detail-first-picture .particular'
                        );
                        const advName = advNameEl ? (advNameEl.innerText || '').trim() : '';

                        const advBoxEl = document.querySelector('.advertiser-data, .about-advertiser, .professional-data');
                        const advBoxText = (advBoxEl ? advBoxEl.innerText : '').toLowerCase();
                        const isPro =
                            advBoxText.includes('profesional') ||
                            advBoxText.includes('inmobiliaria') ||
                            advBoxText.includes('agencia') ||
                            Boolean(document.querySelector('.professional-name, .logo-branding'));

                        const telEl = document.querySelector('a[href^="tel:"]');
                        let phone = telEl ? (telEl.getAttribute('href') || '').replace(/^tel:/i, '').trim() : '';
                        if (!phone) {
                            const phoneSpan = document.querySelector('.phone-number, .contact-phones-container .txt-big');
                            if (phoneSpan) phone = (phoneSpan.innerText || '').trim();
                        }

                        const features = Array.from(
                            document.querySelectorAll('.details-property_features li, .details-property-feature-one li, .details-property-feature-two li, #details li, .ad-characteristics li')
                        )
                            .map((li) => (li.innerText || '').trim())
                            .filter(Boolean);

                        return {
                            deactivated,
                            fullDescription,
                            photos: Array.from(photoSet).slice(0, photoLimit),
                            advName,
                            advType: isPro ? 'profesional' : 'particular',
                            phone,
                            features,
                        };
                    }
                    """,
                    max_photos,
                )
            except Exception as exc:
                logger.warning("Detail extraction error for %s: %s", url, exc)
                detail_data = None

            if detail_data:
                raw_attrs = list(getattr(listing, "raw_attributes", None) or [])

                if detail_data.get("deactivated"):
                    raw_attrs.append("deactivated:true")

                full_desc = detail_data.get("fullDescription") or ""
                if full_desc and len(full_desc) > len(getattr(listing, "description", "") or ""):
                    listing.description = full_desc

                photos = [
                    urljoin(url, p) for p in (detail_data.get("photos") or [])[:max_photos]
                ]
                if photos:
                    listing.photo_urls = photos

                adv_name = detail_data.get("advName") or ""
                adv_type = detail_data.get("advType") or ""
                phone = detail_data.get("phone") or ""

                if adv_name:
                    listing.advertiser_name = adv_name
                if adv_type:
                    listing.advertiser_type = adv_type
                if phone:
                    listing.contact_phone = phone

                for feat in detail_data.get("features") or []:
                    if feat not in raw_attrs:
                        raw_attrs.append(feat)

                listing.raw_attributes = list(dict.fromkeys(raw_attrs))
                listing.details_enriched = True

            if idx < len(listings):
                if await interruptible_sleep(random.uniform(2.0, 4.5), stop_event, step_seconds=0.5):
                    break
