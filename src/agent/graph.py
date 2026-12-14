"""LangGraph night-agent orchestration and NightRunManager controller."""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
from datetime import datetime, timezone
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from src.agent.evaluator import (
    draft_personalized_message,
    evaluate_room_multimodal,
    parse_custom_search_request,
    run_fast_triage_batch,
)
from src.agent.hard_filters import evaluate_hard_filters
from src.connectors import canonicalize_url, detect_portal, extract_external_id
from src.connectors.aggregator import harvest_all_sources
from src.connectors.idealista_mcp import enrich_listings_via_idealista_mcp
from src.core.config import load_all_config
from src.core.database import get_db
from src.core.models import RoomListing
from src.sender.browser_session import CaptchaDetectedError
from src.sender.market_harvester import enrich_listings_details_via_browser
from src.sender.message_dispatcher import dispatch_night_messages

logger = logging.getLogger(__name__)

_DEEP_EVAL_CONCURRENCY = 3
_DRAFT_CONCURRENCY = 4


class NightAgentState(TypedDict):
    """Shared state propagated across all nodes of the overnight LangGraph run."""

    run_id: str
    mode: str  # "full_night" | "scrape_and_eval_only" | "send_queued_only"
    dry_run: bool
    custom_search: dict[str, Any] | None
    effective_filters: dict[str, Any]
    effective_settings: dict[str, Any]
    scraped_count: int
    new_count: int
    hard_passed_count: int
    triage_passed_count: int
    deep_evaluated_count: int
    drafted_count: int
    messages_sent: int
    messages_pending: int
    captcha_paused: bool
    errors: list[str]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_stopped(stop_event: asyncio.Event | None) -> bool:
    return bool(stop_event is not None and stop_event.is_set())


def _extract_progress_text(payload: Any) -> str:
    if isinstance(payload, dict):
        return str(payload.get("message") or payload)
    return str(payload)


def _normalize_harvest_result(raw: Any) -> tuple[list[RoomListing], bool]:
    """Accept list[RoomListing], dict, or tuple from harvest_all_sources."""
    if isinstance(raw, list):
        return raw, False
    if isinstance(raw, dict):
        items = raw.get("listings") or raw.get("items") or []
        return list(items), bool(raw.get("captcha_paused", False))
    if isinstance(raw, tuple) and raw:
        items = raw[0] if isinstance(raw[0], list) else []
        captcha = bool(raw[1]) if len(raw) > 1 and isinstance(raw[1], bool) else False
        return items, captcha
    return [], False


def build_night_agent_graph(stop_event: asyncio.Event | None = None) -> Any:
    """Build and compile the LangGraph StateGraph for the overnight room-search agent."""

    async def harvest_market_node(state: NightAgentState) -> dict[str, Any]:
        run_id = state["run_id"]
        if state["mode"] == "send_queued_only" or _is_stopped(stop_event):
            return {}

        db = get_db()
        cfg = load_all_config()
        filters = dict(cfg.get("filters") or {})
        settings = dict(cfg.get("settings") or {})
        custom_search = state.get("custom_search") or None

        manual_listings: list[RoomListing] = []
        if custom_search:
            prompt_text = str(custom_search.get("prompt_text") or "").strip()
            explicit_zones = [str(z).strip() for z in (custom_search.get("zones") or []) if str(z).strip()]
            max_price = custom_search.get("max_price_eur")
            extra_reqs = [str(r).strip() for r in (custom_search.get("extra_requirements") or []) if str(r).strip()]
            custom_urls = [str(u).strip() for u in (custom_search.get("custom_urls") or []) if str(u).strip()]

            db.log_event(
                "INFO",
                "custom_search",
                f"Iniciando búsqueda aparte personalizada: {prompt_text or ', '.join(explicit_zones) or 'URLs directas'}",
                run_id=run_id,
            )

            if prompt_text:
                try:
                    parsed = await parse_custom_search_request(prompt_text, filters, settings)
                    if not explicit_zones and parsed.zones:
                        explicit_zones = parsed.zones
                    if max_price is None and parsed.max_total_with_bills_eur:
                        max_price = parsed.max_total_with_bills_eur
                    if parsed.extra_requirements:
                        extra_reqs.extend(parsed.extra_requirements)
                    if parsed.exclude_keywords:
                        filters["hard_exclude_keywords"] = list(
                            dict.fromkeys([*(filters.get("hard_exclude_keywords") or []), *parsed.exclude_keywords])
                        )
                except Exception as exc:
                    logger.warning("No se pudo parsear prompt de búsqueda aparte: %s", exc)

            if explicit_zones:
                filters["zones"] = {
                    "preferred": explicit_zones,
                    "acceptable": [],
                    "excluded": (filters.get("zones") or {}).get("excluded", []),
                }
            if max_price:
                budget = dict(filters.get("budget") or {})
                budget["max_monthly_eur"] = int(max_price)
                budget["max_total_with_bills_eur"] = int(max_price)
                filters["budget"] = budget
            if extra_reqs or prompt_text:
                filters["custom_search_requirements"] = {
                    "prompt": prompt_text,
                    "requirements": list(dict.fromkeys(extra_reqs)),
                }

            pages_override = custom_search.get("max_pages_per_zone")
            if pages_override:
                scraping_copy = dict(settings.get("market_scraping") or {})
                scraping_copy["max_pages_per_zone"] = max(1, int(pages_override))
                settings["market_scraping"] = scraping_copy

            for raw_u in custom_urls:
                clean_u = canonicalize_url(raw_u)
                if not clean_u.startswith("http"):
                    continue
                portal = detect_portal(clean_u, "idealista")
                ext_id = extract_external_id(clean_u, portal)
                lid = f"{portal}_{ext_id}" if portal == "idealista" and ext_id.isdigit() else f"{portal}:{ext_id}"
                manual_listings.append(
                    RoomListing(
                        id=lid,
                        portal=portal,
                        external_id=ext_id,
                        url=clean_u,
                        title=f"Búsqueda aparte ({portal})",
                        zone=explicit_zones[0] if explicit_zones else "Madrid",
                    )
                )

        db.update_run(run_id, current_phase="harvest")
        db.log_event(
            "INFO",
            "harvest",
            "Iniciando recolección multi-fuente del mercado de habitaciones en Madrid...",
            run_id=run_id,
        )

        def _on_progress(msg: Any) -> None:
            text = _extract_progress_text(msg)
            if text:
                db.log_event("INFO", "harvest", text, run_id=run_id)

        errors = list(state.get("errors") or [])
        captcha_paused = bool(state.get("captcha_paused", False))
        harvested: list[RoomListing] = []

        try:
            sig = inspect.signature(harvest_all_sources)
            kwargs: dict[str, Any] = {}
            if "filters" in sig.parameters:
                kwargs["filters"] = filters
            if "settings" in sig.parameters:
                kwargs["settings"] = settings
            if "on_progress" in sig.parameters:
                kwargs["on_progress"] = _on_progress
            if "stop_event" in sig.parameters:
                kwargs["stop_event"] = stop_event

            if kwargs:
                raw_result = await harvest_all_sources(**kwargs)
            else:
                raw_result = await harvest_all_sources(filters, settings)

            harvested, harvest_captcha = _normalize_harvest_result(raw_result)
            if harvest_captcha:
                captcha_paused = True
        except CaptchaDetectedError as exc:
            captcha_paused = True
            harvested = list(exc.partial_listings or [])
            msg = f"CAPTCHA detectado durante recolección ({exc.reason}); continuando con {len(harvested)} anuncios capturados."
            logger.warning(msg)
            errors.append(msg)
            db.log_event("WARNING", "harvest", msg, run_id=run_id)
        except Exception as exc:
            msg = f"Error en recolección de mercado: {exc}"
            logger.exception(msg)
            errors.append(msg)
            db.log_event("ERROR", "harvest", msg, run_id=run_id)

        harvested.extend(manual_listings)
        new_count = 0
        for listing in harvested:
            try:
                if db.upsert_listing(listing, run_id=run_id):
                    new_count += 1
            except Exception as exc:
                logger.warning("Error guardando anuncio %s: %s", getattr(listing, "id", "?"), exc)

        scraped_count = len(harvested)
        db.update_run(
            run_id,
            total_scraped=scraped_count,
            new_listings=new_count,
            captcha_paused=captcha_paused,
        )
        db.log_event(
            "INFO",
            "harvest",
            f"Recolección finalizada: {scraped_count} anuncios encontrados ({new_count} nuevos).",
            run_id=run_id,
        )
        return {
            "effective_filters": filters,
            "effective_settings": settings,
            "scraped_count": scraped_count,
            "new_count": new_count,
            "captcha_paused": captcha_paused,
            "errors": errors,
        }

    async def hard_filter_node(state: NightAgentState) -> dict[str, Any]:
        run_id = state["run_id"]
        if _is_stopped(stop_event):
            return {}

        db = get_db()
        cfg = load_all_config()
        filters = state.get("effective_filters") or cfg.get("filters") or {}
        profile = cfg.get("profile") or {}

        db.update_run(run_id, current_phase="hard_filter")
        unfiltered = db.get_unfiltered_listings()
        if not unfiltered:
            db.log_event("INFO", "hard_filter", "No hay anuncios pendientes de filtro duro.", run_id=run_id)
            return {"hard_passed_count": 0}

        passed_count = 0
        for listing in unfiltered:
            if _is_stopped(stop_event):
                break
            passed, reason = evaluate_hard_filters(listing, filters, profile)
            db.mark_hard_filter(listing.id, passed, reason)
            if passed:
                passed_count += 1

        db.update_run(run_id, passed_hard_filter=passed_count)
        db.log_event(
            "INFO",
            "hard_filter",
            f"Filtro determinista: {passed_count}/{len(unfiltered)} anuncios superan las reglas duras.",
            run_id=run_id,
        )
        return {"hard_passed_count": passed_count}

    async def fast_triage_node(state: NightAgentState) -> dict[str, Any]:
        run_id = state["run_id"]
        if _is_stopped(stop_event):
            return {}

        db = get_db()
        cfg = load_all_config()
        filters = state.get("effective_filters") or cfg.get("filters") or {}
        profile = cfg.get("profile") or {}
        settings = state.get("effective_settings") or cfg.get("settings") or {}

        db.update_run(run_id, current_phase="fast_triage")
        untriaged = db.get_untriaged_listings()
        if not untriaged:
            db.log_event("INFO", "fast_triage", "No hay anuncios pendientes de triaje rápido.", run_id=run_id)
            return {"triage_passed_count": 0}

        db.log_event(
            "INFO",
            "fast_triage",
            f"Ejecutando triaje rápido con Claude Haiku sobre {len(untriaged)} anuncios...",
            run_id=run_id,
        )

        def _on_progress(done: int, total: int) -> None:
            db.log_event(
                "INFO",
                "fast_triage",
                f"Triaje Haiku: {done}/{total} anuncios procesados.",
                run_id=run_id,
            )

        errors = list(state.get("errors") or [])
        triage_results = {}
        try:
            triage_results = await run_fast_triage_batch(
                listings=untriaged,
                filters=filters,
                profile=profile,
                settings=settings,
                on_progress=_on_progress,
                stop_event=stop_event,
            )
        except Exception as exc:
            msg = f"Error en triaje rápido Haiku: {exc}"
            logger.exception(msg)
            errors.append(msg)
            db.log_event("ERROR", "fast_triage", msg, run_id=run_id)
            return {"errors": errors}

        triage_passed = 0
        for listing_id, triage in triage_results.items():
            db.update_triage(listing_id, triage)
            if triage.passed:
                triage_passed += 1

        db.update_run(run_id, passed_triage=triage_passed)
        db.log_event(
            "INFO",
            "fast_triage",
            f"Triaje completado: {triage_passed}/{len(triage_results)} candidatos pasan a análisis profundo.",
            run_id=run_id,
        )
        return {"triage_passed_count": triage_passed, "errors": errors}

    async def enrich_details_node(state: NightAgentState) -> dict[str, Any]:
        run_id = state["run_id"]
        if _is_stopped(stop_event):
            return {}

        db = get_db()
        cfg = load_all_config()
        filters = state.get("effective_filters") or cfg.get("filters") or {}
        profile = cfg.get("profile") or {}
        settings = state.get("effective_settings") or cfg.get("settings") or {}
        scraping_cfg = settings.get("market_scraping") or {}
        deep_limit = max(1, int(scraping_cfg.get("deep_evaluate_limit", 120) or 120))
        max_photos = min(max(1, int(scraping_cfg.get("max_photos_per_listing", 15) or 15)), 20)

        db.update_run(run_id, current_phase="enrich_details")
        candidates = db.get_candidates_for_deep_eval(limit=deep_limit)
        if not candidates:
            return {}

        def _on_progress(msg: Any) -> None:
            text = _extract_progress_text(msg)
            if text:
                db.log_event("INFO", "enrich_details", text, run_id=run_id)

        errors = list(state.get("errors") or [])
        captcha_paused = bool(state.get("captcha_paused", False))

        # 1. Enrich full characteristics/stay-rules/vibe cleanly via Idealista MCP (zero CAPTCHA)
        need_mcp_detail = [
            item
            for item in candidates
            if item.portal == "idealista"
            and ((not item.details_enriched) or ("Characteristics:" not in (item.description or "")))
        ]
        if scraping_cfg.get("enable_claude_remote_mcp", True) and need_mcp_detail:
            try:
                mcp_enriched = await enrich_listings_via_idealista_mcp(
                    need_mcp_detail,
                    settings=settings,
                    on_progress=_on_progress,
                    stop_event=stop_event,
                )
                for item in mcp_enriched:
                    db.update_listing_details(item)
                    ok_post, reason_post = evaluate_hard_filters(item, filters, profile)
                    if not ok_post:
                        db.mark_hard_filter(item.id, False, reason_post)
                        db.update_user_flags(item.id, is_discarded=True)
            except Exception as exc:
                msg = f"Error enriqueciendo detalles vía MCP: {exc}"
                logger.warning(msg)
                errors.append(msg)

        # 2. Enrich missing photos via Browser Harvester only for candidates lacking photos
        if not scraping_cfg.get("enable_browser_harvester", True):
            return {"captcha_paused": captcha_paused, "errors": errors}

        refreshed_candidates = db.get_candidates_for_deep_eval(limit=deep_limit)
        to_enrich_browser = [
            item
            for item in refreshed_candidates
            if (not item.photo_urls)
            or (not item.details_enriched)
            or len((item.description or "").strip()) < 120
        ]

        if not to_enrich_browser:
            return {"captcha_paused": captcha_paused, "errors": errors}

        db.log_event(
            "INFO",
            "enrich_details",
            f"Enriqueciendo fotos y detalle en navegador para {len(to_enrich_browser)} candidatos...",
            run_id=run_id,
        )

        enriched_list: list[RoomListing] = []
        try:
            enriched_list = await enrich_listings_details_via_browser(
                to_enrich_browser,
                max_photos=max_photos,
                on_progress=_on_progress,
                stop_event=stop_event,
            )
            for item in enriched_list:
                item.details_enriched = True
        except CaptchaDetectedError as exc:
            captcha_paused = True
            enriched_list = list(exc.partial_listings or [])
            msg = f"CAPTCHA detectado al enriquecer detalles ({exc.reason}); evaluando con datos parciales."
            logger.warning(msg)
            errors.append(msg)
            db.log_event("WARNING", "enrich_details", msg, run_id=run_id)
        except Exception as exc:
            msg = f"Error enriqueciendo detalles de anuncios: {exc}"
            logger.warning(msg)
            errors.append(msg)
            db.log_event("WARNING", "enrich_details", msg, run_id=run_id)

        for item in enriched_list:
            try:
                db.update_listing_details(item)
                ok_post, reason_post = evaluate_hard_filters(item, filters, profile)
                if not ok_post:
                    db.mark_hard_filter(item.id, False, reason_post)
                    db.update_user_flags(item.id, is_discarded=True)
            except Exception as exc:
                logger.warning("No se pudo guardar detalle de %s: %s", item.id, exc)

        if captcha_paused:
            db.update_run(run_id, captcha_paused=True)

        return {"captcha_paused": captcha_paused, "errors": errors}

    async def deep_multimodal_eval_node(state: NightAgentState) -> dict[str, Any]:
        run_id = state["run_id"]
        if _is_stopped(stop_event):
            return {}

        db = get_db()
        cfg = load_all_config()
        filters = state.get("effective_filters") or cfg.get("filters") or {}
        profile = cfg.get("profile") or {}
        settings = state.get("effective_settings") or cfg.get("settings") or {}
        deep_limit = max(
            1,
            int((settings.get("market_scraping") or {}).get("deep_evaluate_limit", 120) or 120),
        )

        db.update_run(run_id, current_phase="deep_eval")
        candidates = db.get_candidates_for_deep_eval(limit=deep_limit)
        if not candidates:
            db.log_event("INFO", "deep_eval", "No hay candidatos pendientes de evaluación multimodal.", run_id=run_id)
            return {"deep_evaluated_count": 0}

        db.log_event(
            "INFO",
            "deep_eval",
            f"Evaluando {len(candidates)} habitaciones con Claude Sonnet + Visión...",
            run_id=run_id,
        )

        semaphore = asyncio.Semaphore(_DEEP_EVAL_CONCURRENCY)
        errors = list(state.get("errors") or [])
        evaluated_count = 0
        count_lock = asyncio.Lock()

        async def _eval_one(listing: RoomListing) -> None:
            nonlocal evaluated_count
            if _is_stopped(stop_event):
                return
            async with semaphore:
                if _is_stopped(stop_event):
                    return
                try:
                    evaluation = await evaluate_room_multimodal(
                        listing=listing,
                        filters=filters,
                        profile=profile,
                        settings=settings,
                    )
                    db.update_evaluation(listing.id, evaluation)
                    async with count_lock:
                        evaluated_count += 1
                except Exception as exc:
                    msg = f"Error evaluando anuncio {listing.id}: {exc}"
                    logger.warning(msg)
                    async with count_lock:
                        errors.append(msg)

        await asyncio.gather(*(_eval_one(item) for item in candidates))
        db.update_run(run_id, deep_evaluated=evaluated_count)
        db.log_event(
            "INFO",
            "deep_eval",
            f"Evaluación multimodal completada: {evaluated_count}/{len(candidates)} habitaciones puntuadas.",
            run_id=run_id,
        )
        return {"deep_evaluated_count": evaluated_count, "errors": errors}

    async def draft_messages_node(state: NightAgentState) -> dict[str, Any]:
        run_id = state["run_id"]
        if _is_stopped(stop_event):
            return {}

        db = get_db()
        cfg = load_all_config()
        profile = cfg.get("profile") or {}
        settings = cfg.get("settings") or {}
        messaging_cfg = settings.get("messaging") or {}

        max_messages = min(
            max(1, int(messaging_cfg.get("max_messages_per_night", 50) or 50)),
            50,
        )
        max_drafts = max(
            max_messages,
            int(messaging_cfg.get("max_drafts_to_prepare", 150) or 150),
        )
        min_score = int(messaging_cfg.get("min_score_to_send", 70) or 70)
        min_draft_score = min(
            min_score,
            int(messaging_cfg.get("min_score_to_draft", 60) or 60),
        )

        db.update_run(run_id, current_phase="draft_messages")
        top_rows = db.get_top_for_drafting(min_score=min_draft_score, limit=max_drafts)
        if not top_rows:
            db.log_event(
                "INFO",
                "draft_messages",
                f"No hay habitaciones con puntuación >= {min_draft_score} para redactar mensajes.",
                run_id=run_id,
            )
            return {"drafted_count": 0}

        # Top `max_messages` with score >= min_score are queued for auto-send;
        # the expanded list (#51..#150) is drafted and kept ready as `pending_1click`.
        auto_send_ids = {
            row["id"]
            for row in top_rows
            if int(row.get("deep_score") or 0) >= min_score
        }
        # Restrict auto_send_ids to at most the top `max_messages` ordered by score
        ordered_eligible = [
            row["id"]
            for row in top_rows
            if int(row.get("deep_score") or 0) >= min_score
        ][:max_messages]
        auto_send_ids = set(ordered_eligible)

        need_draft = [row for row in top_rows if not (row.get("draft_message") or "").strip()]
        already_drafted = [row for row in top_rows if (row.get("draft_message") or "").strip()]

        for row in already_drafted:
            is_auto = row["id"] in auto_send_ids
            if is_auto and row.get("message_status") in ("not_queued", "", None, "pending_1click"):
                db.update_draft_message(row["id"], row["draft_message"], queue_for_send=True)
            elif not is_auto and row.get("message_status") in ("not_queued", "", None):
                db.update_draft_message(row["id"], row["draft_message"], queue_for_send=False)
                db.update_message_status(row["id"], "pending_1click")

        semaphore = asyncio.Semaphore(_DRAFT_CONCURRENCY)
        errors = list(state.get("errors") or [])
        drafted_count = 0
        count_lock = asyncio.Lock()

        async def _draft_one(row: dict[str, Any]) -> None:
            nonlocal drafted_count
            if _is_stopped(stop_event):
                return
            async with semaphore:
                if _is_stopped(stop_event):
                    return
                try:
                    drafted = await draft_personalized_message(
                        listing_dict=row,
                        profile=profile,
                        settings=settings,
                    )
                    is_auto = row["id"] in auto_send_ids
                    db.update_draft_message(row["id"], drafted.message, queue_for_send=is_auto)
                    if not is_auto:
                        db.update_message_status(row["id"], "pending_1click")
                    async with count_lock:
                        drafted_count += 1
                except Exception as exc:
                    msg = f"Error redactando mensaje para {row.get('id')}: {exc}"
                    logger.warning(msg)
                    async with count_lock:
                        errors.append(msg)

        if need_draft:
            db.log_event(
                "INFO",
                "draft_messages",
                f"Redactando {len(need_draft)} mensajes personalizados con Claude Sonnet (hasta {max_messages} auto + resto 1-Click)...",
                run_id=run_id,
            )
            await asyncio.gather(*(_draft_one(row) for row in need_draft))

        total_ready = drafted_count + len(already_drafted)
        db.log_event(
            "INFO",
            "draft_messages",
            f"Mensajes preparados: {total_ready} totales ({len(auto_send_ids)} en cola automática, {max(0, total_ready - len(auto_send_ids))} en reserva 1-Click).",
            run_id=run_id,
        )
        return {"drafted_count": drafted_count, "errors": errors}

    async def mark_pending_1click_node(state: NightAgentState) -> dict[str, Any]:
        run_id = state["run_id"]
        db = get_db()
        cfg = load_all_config()
        messaging_cfg = (cfg.get("settings") or {}).get("messaging") or {}
        max_messages = min(
            max(1, int(messaging_cfg.get("max_messages_per_night", 50) or 50)),
            50,
        )
        min_score = int(messaging_cfg.get("min_score_to_send", 70) or 70)

        queued = db.get_queued_for_sending(min_score=min_score, limit=max_messages)
        pending_count = 0
        for item in queued:
            cid = str(item.get("id") or "")
            if not cid:
                continue
            db.update_message_status(cid, "pending_1click")
            pending_count += 1

        db.update_run(run_id, messages_pending_1click=pending_count)
        db.log_event(
            "INFO",
            "dispatch_messages",
            f"Modo solo evaluación/1-Click: {pending_count} mensajes preparados para envío manual en el Dashboard.",
            run_id=run_id,
        )
        return {"messages_pending": pending_count}

    async def dispatch_messages_node(state: NightAgentState) -> dict[str, Any]:
        run_id = state["run_id"]
        if _is_stopped(stop_event):
            return {}

        db = get_db()
        cfg = load_all_config()
        profile = cfg.get("profile") or {}
        settings = cfg.get("settings") or {}
        messaging_cfg = settings.get("messaging") or {}

        max_messages = min(
            max(1, int(messaging_cfg.get("max_messages_per_night", 50) or 50)),
            50,
        )
        min_score = int(messaging_cfg.get("min_score_to_send", 70) or 70)

        db.update_run(run_id, current_phase="dispatch_messages")
        queued = db.get_queued_for_sending(min_score=min_score, limit=max_messages)
        if not queued:
            db.log_event(
                "INFO",
                "dispatch_messages",
                "No hay mensajes en cola para enviar.",
                run_id=run_id,
            )
            return {"messages_sent": 0, "messages_pending": 0}

        db.log_event(
            "INFO",
            "dispatch_messages",
            f"Iniciando envío nocturno escalonado de {len(queued)} mensajes (máx. {max_messages})...",
            run_id=run_id,
        )

        def _on_progress(msg: Any) -> None:
            text = _extract_progress_text(msg)
            if text:
                db.log_event("INFO", "dispatch_messages", text, run_id=run_id)

        errors = list(state.get("errors") or [])
        captcha_paused = bool(state.get("captcha_paused", False))
        sent_count = 0
        pending_count = 0

        try:
            stats = await dispatch_night_messages(
                candidates=queued,
                settings=settings,
                profile=profile,
                db=db,
                run_id=run_id,
                dry_run=bool(state.get("dry_run", False)),
                on_progress=_on_progress,
                stop_event=stop_event,
            )
            sent_count = int(stats.get("sent_count", 0))
            pending_count = int(stats.get("pending_1click_count", 0))
            if stats.get("captcha_paused") or stats.get("login_required"):
                captcha_paused = True
                reason = stats.get("captcha_reason") or "Sesión requerida o verificación humana"
                db.log_event(
                    "WARNING",
                    "dispatch_messages",
                    f"Envío pausado por seguridad ({reason}). {pending_count} mensajes pasados a cola 1-Click.",
                    run_id=run_id,
                )
        except Exception as exc:
            msg = f"Error durante el envío nocturno: {exc}"
            logger.exception(msg)
            errors.append(msg)
            db.log_event("ERROR", "dispatch_messages", msg, run_id=run_id)

        db.update_run(
            run_id,
            messages_sent=sent_count,
            messages_pending_1click=pending_count,
            captcha_paused=captcha_paused,
        )
        return {
            "messages_sent": sent_count,
            "messages_pending": pending_count,
            "captcha_paused": captcha_paused,
            "errors": errors,
        }

    async def finalize_run_node(state: NightAgentState) -> dict[str, Any]:
        run_id = state["run_id"]
        db = get_db()
        errors = list(state.get("errors") or [])
        captcha_paused = bool(state.get("captcha_paused", False))

        if captcha_paused:
            final_status = "paused_captcha"
        elif _is_stopped(stop_event):
            final_status = "stopped"
        else:
            final_status = "completed"

        last_error = errors[-1] if errors else ""
        db.update_run(
            run_id,
            status=final_status,
            current_phase="done",
            finished_at=_utc_now_iso(),
            total_scraped=state.get("scraped_count", 0),
            new_listings=state.get("new_count", 0),
            passed_hard_filter=state.get("hard_passed_count", 0),
            passed_triage=state.get("triage_passed_count", 0),
            deep_evaluated=state.get("deep_evaluated_count", 0),
            messages_sent=state.get("messages_sent", 0),
            messages_pending_1click=state.get("messages_pending", 0),
            captcha_paused=captcha_paused,
            last_error=last_error,
        )
        db.log_event(
            "INFO",
            "finalize",
            (
                f"Ciclo nocturno terminado ({final_status}): "
                f"{state.get('scraped_count', 0)} capturados, "
                f"{state.get('deep_evaluated_count', 0)} evaluados, "
                f"{state.get('messages_sent', 0)} enviados, "
                f"{state.get('messages_pending', 0)} pendientes 1-Click."
            ),
            run_id=run_id,
        )
        return {}

    def _route_entry(state: NightAgentState) -> str:
        if state.get("mode") == "send_queued_only":
            return "dispatch_messages"
        return "harvest_market"

    def _route_after_draft(state: NightAgentState) -> str:
        if state.get("mode") == "scrape_and_eval_only" or _is_stopped(stop_event):
            return "mark_pending_1click"
        return "dispatch_messages"

    graph = StateGraph(NightAgentState)
    graph.add_node("harvest_market", harvest_market_node)
    graph.add_node("hard_filter", hard_filter_node)
    graph.add_node("fast_triage", fast_triage_node)
    graph.add_node("enrich_details", enrich_details_node)
    graph.add_node("deep_multimodal_eval", deep_multimodal_eval_node)
    graph.add_node("draft_messages", draft_messages_node)
    graph.add_node("mark_pending_1click", mark_pending_1click_node)
    graph.add_node("dispatch_messages", dispatch_messages_node)
    graph.add_node("finalize_run", finalize_run_node)

    graph.add_conditional_edges(
        START,
        _route_entry,
        {
            "harvest_market": "harvest_market",
            "dispatch_messages": "dispatch_messages",
        },
    )
    graph.add_edge("harvest_market", "hard_filter")
    graph.add_edge("hard_filter", "fast_triage")
    graph.add_edge("fast_triage", "enrich_details")
    graph.add_edge("enrich_details", "deep_multimodal_eval")
    graph.add_edge("deep_multimodal_eval", "draft_messages")
    graph.add_conditional_edges(
        "draft_messages",
        _route_after_draft,
        {
            "mark_pending_1click": "mark_pending_1click",
            "dispatch_messages": "dispatch_messages",
        },
    )
    graph.add_edge("mark_pending_1click", "finalize_run")
    graph.add_edge("dispatch_messages", "finalize_run")
    graph.add_edge("finalize_run", END)

    return graph.compile()


class NightRunManager:
    """Singleton lifecycle controller for background LangGraph overnight runs."""

    def __init__(self) -> None:
        self._is_running: bool = False
        self.stop_event: asyncio.Event = asyncio.Event()
        self.current_run_id: str | None = None
        self._task: asyncio.Task[Any] | None = None

    @property
    def is_running(self) -> bool:
        """Return True while a run task is active."""
        if self._task is not None and not self._task.done():
            return True
        return self._is_running

    async def start_run(
        self,
        mode: str = "full_night",
        dry_run: bool = False,
        custom_search: dict[str, Any] | None = None,
    ) -> str:
        """Launch a LangGraph overnight or ad-hoc run in a background asyncio task and return run_id."""
        if self.is_running:
            raise RuntimeError("Ya hay una ejecución del agente en curso.")

        db = get_db()
        run_id = db.create_run()
        self.stop_event = asyncio.Event()
        self._is_running = True
        self.current_run_id = run_id

        initial_state: NightAgentState = {
            "run_id": run_id,
            "mode": mode,
            "dry_run": dry_run,
            "custom_search": custom_search,
            "effective_filters": {},
            "effective_settings": {},
            "scraped_count": 0,
            "new_count": 0,
            "hard_passed_count": 0,
            "triage_passed_count": 0,
            "deep_evaluated_count": 0,
            "drafted_count": 0,
            "messages_sent": 0,
            "messages_pending": 0,
            "captcha_paused": False,
            "errors": [],
        }

        async def _execute() -> None:
            try:
                compiled_graph = build_night_agent_graph(stop_event=self.stop_event)
                await compiled_graph.ainvoke(initial_state)
            except Exception as exc:
                logger.exception("Fallo inesperado en ejecución %s: %s", run_id, exc)
                db.update_run(
                    run_id,
                    status="stopped" if self.stop_event.is_set() else "failed",
                    current_phase="error",
                    finished_at=_utc_now_iso(),
                    last_error=str(exc),
                )
                db.log_event(
                    "ERROR",
                    "runner",
                    f"Ejecución abortada por error inesperado: {exc}",
                    run_id=run_id,
                )
            finally:
                self._is_running = False
                self.current_run_id = None

        self._task = asyncio.create_task(_execute(), name=f"night-run-{run_id}")
        return run_id

    def request_stop(self) -> None:
        """Signal the active run to stop gracefully at the next checkpoint."""
        self.stop_event.set()

    async def wait_for_completion(self) -> None:
        """Await the active background run task until it finishes."""
        if self._task is not None:
            await self._task


_MANAGER_LOCK = threading.Lock()
_RUN_MANAGER: NightRunManager | None = None


def get_run_manager() -> NightRunManager:
    """Return the process-wide NightRunManager singleton."""
    global _RUN_MANAGER
    with _MANAGER_LOCK:
        if _RUN_MANAGER is None:
            _RUN_MANAGER = NightRunManager()
        return _RUN_MANAGER
