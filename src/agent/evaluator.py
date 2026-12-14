"""Claude AI triage, multimodal room vision evaluation, and message drafting."""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
from collections.abc import Callable
from typing import Any

import anthropic
import httpx
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from src.core.config import get_env_settings, load_taste_profile
from src.core.database import get_db
from src.core.models import DeepEvaluation, DraftedMessage, RoomListing, TriageResult

logger = logging.getLogger(__name__)

_DEFAULT_TRIAGE_MODEL = "claude-haiku-5-5"
_DEFAULT_DEEP_MODEL = "claude-sonnet-5-5"
_DEFAULT_FALLBACK_MODELS = (
    "claude-sonnet-4-6",
    "claude-haiku-4-5-20251001",
    "claude-opus-5-5",
)
_SUPPORTED_IMAGE_TYPES = frozenset(
    {"image/jpeg", "image/png", "image/webp", "image/gif"}
)
_MAX_IMAGE_BYTES = 4 * 1024 * 1024  # 4 MB cap for Claude Vision payload safety
_TRIAGE_BATCH_SIZE = 10
_TRIAGE_CONCURRENCY = 4


class SingleListingTriage(BaseModel):
    """Triage item returned inside a batched Haiku response."""

    listing_id: str
    passed: bool
    triage_score: int = Field(ge=0, le=100)
    estimated_bills_eur: int = 0
    real_total_eur: int = 0
    has_agency_fee: bool = False
    compatible_profile: bool = True
    reject_reason: str = ""


class BatchTriageOutput(BaseModel):
    """Structured batch output for fast multi-listing triage."""

    items: list[SingleListingTriage] = Field(default_factory=list)


class PhotoInspectionReport(BaseModel):
    """Factual visual analysis of all room/flat photos produced by Haiku Vision."""

    photos_analyzed: int = 0
    room_spaciousness: str = "no visible"
    bed_size: str = "no visible"
    natural_light: str = "no visible"
    renovation_condition: str = "no visible"
    has_desk: bool = False
    has_living_room_visible: bool = False
    private_bathroom_visible: bool = False
    visual_tags: list[str] = Field(default_factory=list)
    visual_red_flags: list[str] = Field(default_factory=list)
    visual_summary: str = ""


class CustomSearchOverrides(BaseModel):
    """Structured overrides parsed from an ad-hoc user search prompt."""

    zones: list[str] = Field(default_factory=list)
    max_total_with_bills_eur: int | None = None
    extra_requirements: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    summary: str = ""


def _resolve_api_key() -> str:
    """Return the configured Anthropic API key or raise a descriptive error."""
    env = get_env_settings()
    key = (env.anthropic_api_key or "").strip()
    if not key or "TU_CLAVE" in key or "YOUR_KEY" in key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY no está configurada o contiene el valor de ejemplo."
        )
    return key


def _supports_custom_temperature(model_name: str) -> bool:
    """Claude 5.x models reject non-default temperature values in langchain-anthropic."""
    low = (model_name or "").strip().lower()
    return not any(
        low.startswith(prefix)
        for prefix in ("claude-sonnet-5", "claude-haiku-5", "claude-opus-5", "claude-fable-5")
    )


def _get_chat_model(
    model_name: str,
    api_key: str,
    temperature: float = 0.1,
    max_tokens: int = 1500,
) -> ChatAnthropic:
    """Instantiate a ChatAnthropic client with sensible retry and timeout defaults."""
    kwargs: dict[str, Any] = {
        "model": model_name,
        "anthropic_api_key": api_key,
        "max_tokens": max_tokens,
        "max_retries": 2,
        "default_request_timeout": 60.0,
    }
    if _supports_custom_temperature(model_name):
        kwargs["temperature"] = temperature
    return ChatAnthropic(**kwargs)


def _is_model_not_found_error(exc: Exception) -> bool:
    """Return True if an exception indicates a 404 model not_found_error."""
    if isinstance(exc, anthropic.NotFoundError):
        return True
    status_code = getattr(exc, "status_code", None)
    if status_code == 404:
        return True
    msg = str(exc).lower()
    return "not_found_error" in msg or ("404" in msg and "model" in msg)


def _build_model_candidates(
    primary_model: str,
    settings: dict[str, Any] | None = None,
) -> list[str]:
    """Build an ordered, deduplicated list of primary + fallback Claude model names."""
    models_cfg = (settings or {}).get("models") or {}
    fallback_cfg = str(models_cfg.get("fallback_model") or "").strip()
    raw_order = [
        primary_model,
        fallback_cfg,
        *_DEFAULT_FALLBACK_MODELS,
    ]
    seen: set[str] = set()
    ordered: list[str] = []
    for name in raw_order:
        cleaned = (name or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ordered.append(cleaned)
    return ordered


async def _invoke_structured_with_fallback(
    *,
    primary_model: str,
    api_key: str,
    schema: type[BaseModel],
    messages: list[Any],
    settings: dict[str, Any] | None = None,
    temperature: float = 0.1,
    max_tokens: int = 1500,
) -> Any:
    """Invoke structured output on primary_model and fall back on 404 not_found_error."""
    candidates = _build_model_candidates(primary_model, settings)
    last_exc: Exception | None = None

    for idx, model_name in enumerate(candidates):
        for attempt_tokens in (max_tokens, max(max_tokens * 2, 3200)):
            llm = _get_chat_model(
                model_name=model_name,
                api_key=api_key,
                temperature=temperature,
                max_tokens=attempt_tokens,
            )
            try:
                structured = llm.with_structured_output(schema, method="json_schema")
            except (TypeError, ValueError):
                structured = llm.with_structured_output(schema)
            try:
                return await structured.ainvoke(messages)
            except Exception as exc:
                last_exc = exc
                if _is_model_not_found_error(exc):
                    if idx < len(candidates) - 1:
                        logger.warning(
                            "Modelo Claude '%s' devolvió 404 not_found_error; probando respaldo '%s'.",
                            model_name,
                            candidates[idx + 1],
                        )
                        break
                    raise
                err_name = type(exc).__name__
                if ("OutputParser" in err_name or "JSON" in str(exc) or "ValueError" in err_name) and attempt_tokens == max_tokens:
                    logger.warning(
                        "Salida estructurada incompleta con %s (max_tokens=%d); reintentando con %d tokens.",
                        model_name,
                        attempt_tokens,
                        max(max_tokens * 2, 3200),
                    )
                    continue
                if idx < len(candidates) - 1 and ("OutputParser" in err_name or "JSON" in str(exc)):
                    break
                raise

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No hay modelos Claude configurados para invocar.")


def _chunk_list(items: list[RoomListing], size: int) -> list[list[RoomListing]]:
    """Split a list into fixed-size chunks."""
    return [items[i : i + size] for i in range(0, len(items), size)]


def _summarize_listing_for_triage(listing: RoomListing) -> dict[str, Any]:
    """Compact listing payload for fast, token-efficient Haiku batch triage."""
    return {
        "listing_id": listing.id,
        "portal": listing.portal,
        "title": listing.title[:180],
        "price_eur": listing.price_eur,
        "zone": listing.zone,
        "address": listing.address[:120],
        "size_m2": listing.size_m2,
        "num_rooms": listing.num_rooms,
        "floor": listing.floor,
        "exterior": listing.exterior,
        "advertiser_type": listing.advertiser_type,
        "raw_attributes": listing.raw_attributes[:15],
        "description": listing.description[:900],
    }


async def _emit_progress(
    callback: Callable[..., Any] | None,
    processed: int,
    total: int,
) -> None:
    """Safely invoke sync or async progress callbacks."""
    if callback is None:
        return
    try:
        param_count = len(inspect.signature(callback).parameters)
        if param_count == 1:
            res = callback(processed)
        else:
            res = callback(processed, total)
        if inspect.isawaitable(res):
            await res
    except Exception as exc:
        logger.debug("Error en callback on_progress: %s", exc)


async def run_fast_triage_batch(
    listings: list[RoomListing],
    filters: dict[str, Any],
    profile: dict[str, Any],
    settings: dict[str, Any],
    on_progress: Callable[..., Any] | None = None,
    stop_event: asyncio.Event | None = None,
) -> dict[str, TriageResult]:
    """Run fast batched Claude Haiku triage across listings with concurrency=4."""
    if not listings:
        return {}

    api_key = _resolve_api_key()
    models_cfg = settings.get("models") or {}
    triage_model = str(models_cfg.get("triage_model") or _DEFAULT_TRIAGE_MODEL)

    budget_cfg = filters.get("budget") or {}
    max_total_eur = budget_cfg.get("max_total_with_bills_eur", 750)
    reject_agency_fee = bool(budget_cfg.get("reject_agency_fee", False))
    zones_cfg = filters.get("zones") or {}
    preferred_zones = zones_cfg.get("preferred") or []
    acceptable_zones = zones_cfg.get("acceptable") or []
    excluded_zones = zones_cfg.get("excluded") or []
    move_in_cfg = filters.get("move_in") or {}
    earliest_date = str(
        move_in_cfg.get("earliest_date") or profile.get("move_in_target") or "inmediata"
    ).strip()
    intended_stay = str(
        profile.get("intended_stay") or move_in_cfg.get("checkout_flexibility") or "flexible"
    ).strip()
    require_immediate = bool(move_in_cfg.get("require_immediate_availability", True))
    reject_min_stay_gte = move_in_cfg.get("reject_mandatory_min_stay_months_gte")

    candidate_name = str(profile.get("name") or "el candidato").strip()
    candidate_age = profile.get("age")
    candidate_gender = str(profile.get("gender") or "indiferente").strip()
    candidate_occupation = str(profile.get("occupation") or "inquilino").strip()
    preferred_str = ", ".join(str(z) for z in preferred_zones) if preferred_zones else "según configuración"
    acceptable_str = ", ".join(str(z) for z in acceptable_zones) if acceptable_zones else "según configuración"
    excluded_str = ", ".join(str(z) for z in excluded_zones) if excluded_zones else "ninguna"

    taste_profile = load_taste_profile()
    accepted_tradeoffs = taste_profile.get("accepted_tradeoffs") or []

    availability_rule = (
        f"3. Disponibilidad y estancia mínima: {candidate_name} busca entrada '{earliest_date}' "
        f"con estancia prevista '{intended_stay}'. "
    )
    if require_immediate:
        availability_rule += (
            "Rechaza (`passed=False`) si el anuncio indica claramente una fecha futura incompatible "
            "con la entrada configurada. "
        )
    if reject_min_stay_gte:
        availability_rule += (
            f"Rechaza (`passed=False`) si exige estancia mínima obligatoria >= {reject_min_stay_gte} meses "
            f"(`reject_reason='Disponibilidad o estancia mínima >= {reject_min_stay_gte} meses'`). "
        )
    availability_rule += (
        "Si la disponibilidad y duración encajan o son flexibles / no especificadas, déjalo pasar.\n"
    )

    profile_desc = candidate_occupation
    if candidate_age:
        profile_desc += f" ({candidate_age} años, género: {candidate_gender})"
    else:
        profile_desc += f" (género: {candidate_gender})"

    system_prompt = (
        "Eres un analista inmobiliario experto en el mercado de habitaciones en Madrid. "
        "Tu tarea es hacer un triaje rápido y estricto de lotes de anuncios para un inquilino concreto.\n"
        "Evalúa para CADA anuncio:\n"
        "1. Gastos ocultos y presupuesto máximo: el máximo total con gastos es "
        f"{max_total_eur} €/mes. Detecta si los suministros (luz, agua, gas, wifi) están incluidos o aparte. "
        "Si van aparte sin cifra concreta, suma una estimación realista (~60 €/mes) para calcular `real_total_eur`. "
        f"Si `real_total_eur` supera claramente {max_total_eur + 20} €/mes, marca `passed=False`.\n"
        f"2. Comisión de agencia / honorarios: detecta si cobra honorarios de agencia o mes de gestión inmobiliaria y marca `has_agency_fee=True/False`. "
        + (
            "Como `reject_agency_fee=True`, si cobra honorarios marca `passed=False`."
            if reject_agency_fee
            else "Como `reject_agency_fee=False` (en Madrid la mayoría son agencias), NO rechaces el anuncio solo por ser de agencia o tener honorarios; déjalo pasar para valorarlo en profundidad."
        )
        + "\n"
        + availability_rule
        + f"4. Zonas y ubicación: prioriza las zonas preferidas ({preferred_str}) y valora las aceptables ({acceptable_str}). "
        f"Rechaza las zonas excluidas ({excluded_str}).\n"
        f"5. Compatibilidad de perfil y convivencia: {profile_desc}. "
        "Rechaza si exige un perfil incompatible con el género o estilo de vida configurado, o si incumple `hard_exclude_keywords` / `vibe_and_flatmates`. "
        "Ten en cuenta `accepted_tradeoffs` del perfil de gusto (si existen) y no rechaces automáticamente por etiquetas genéricas como 'ambiente tranquilo' salvo que contradigan los filtros.\n"
        "Devuelve un elemento por cada `listing_id` recibido, manteniendo exactamente su `listing_id`."
    )

    batches = _chunk_list(listings, _TRIAGE_BATCH_SIZE)
    semaphore = asyncio.Semaphore(_TRIAGE_CONCURRENCY)
    results: dict[str, TriageResult] = {}
    results_lock = asyncio.Lock()
    processed_count = 0
    total_count = len(listings)

    async def _process_batch(batch: list[RoomListing]) -> None:
        nonlocal processed_count
        if stop_event is not None and stop_event.is_set():
            return

        async with semaphore:
            if stop_event is not None and stop_event.is_set():
                return

            payload = {
                "perfil_inquilino": {
                    "age": profile.get("age"),
                    "gender": profile.get("gender"),
                    "occupation": profile.get("occupation"),
                    "work_modality": profile.get("work_modality"),
                    "intended_stay": profile.get("intended_stay"),
                    "lifestyle": profile.get("lifestyle"),
                },
                "filtros_clave": {
                    "budget": budget_cfg,
                    "zones_preferred": (filters.get("zones") or {}).get("preferred", []),
                    "zones_acceptable": (filters.get("zones") or {}).get("acceptable", []),
                    "zones_excluded": (filters.get("zones") or {}).get("excluded", []),
                    "room_requirements": filters.get("room_requirements") or {},
                    "vibe_and_flatmates": filters.get("vibe_and_flatmates") or {},
                    "move_in": filters.get("move_in") or {},
                    "accepted_tradeoffs": accepted_tradeoffs,
                },
                "anuncios": [_summarize_listing_for_triage(item) for item in batch],
            }

            messages = [
                SystemMessage(content=system_prompt),
                HumanMessage(
                    content=(
                        "Analiza los siguientes anuncios y devuelve exactamente un resultado por cada `listing_id`:\n"
                        + json.dumps(payload, ensure_ascii=False)
                    )
                ),
            ]

            try:
                batch_out: BatchTriageOutput = await _invoke_structured_with_fallback(
                    primary_model=triage_model,
                    api_key=api_key,
                    schema=BatchTriageOutput,
                    messages=messages,
                    settings=settings,
                    temperature=0.05,
                    max_tokens=4096,
                )
                valid_ids = {item.id for item in batch}
                parsed_items: dict[str, TriageResult] = {}
                for item in batch_out.items:
                    if item.listing_id not in valid_ids:
                        continue
                    parsed_items[item.listing_id] = TriageResult(
                        passed=item.passed,
                        triage_score=item.triage_score,
                        estimated_bills_eur=item.estimated_bills_eur,
                        real_total_eur=item.real_total_eur,
                        has_agency_fee=item.has_agency_fee,
                        compatible_profile=item.compatible_profile,
                        reject_reason=item.reject_reason,
                    )

                async with results_lock:
                    results.update(parsed_items)
                    processed_count += len(batch)
                    current_done = processed_count
                await _emit_progress(on_progress, current_done, total_count)
            except Exception as exc:
                logger.warning("Error en lote de triaje Haiku (%d anuncios): %s", len(batch), exc)
                async with results_lock:
                    processed_count += len(batch)
                    current_done = processed_count
                await _emit_progress(on_progress, current_done, total_count)

    await asyncio.gather(*(_process_batch(batch) for batch in batches))
    return results


def _detect_image_mime(url: str, content_type: str, data: bytes) -> str | None:
    """Determine a supported Claude Vision MIME type from headers, magic bytes, or URL."""
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype == "image/jpg":
        ctype = "image/jpeg"
    if ctype in _SUPPORTED_IMAGE_TYPES:
        return ctype

    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"

    lower_url = url.lower().split("?")[0]
    if lower_url.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if lower_url.endswith(".png"):
        return "image/png"
    if lower_url.endswith(".webp"):
        return "image/webp"
    if lower_url.endswith(".gif"):
        return "image/gif"
    return None


async def _fetch_vision_image_blocks(
    photo_urls: list[str],
    max_photos: int,
) -> list[dict[str, Any]]:
    """Download up to max_photos images in parallel and encode as Claude base64 image blocks."""
    capped = min(max(max_photos, 0), 20)
    if capped == 0 or not photo_urls:
        return []

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/133.0.0.0 Safari/537.36"
        ),
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }

    candidate_urls = [u.strip() for u in photo_urls if isinstance(u, str) and u.strip().startswith("http")]
    if not candidate_urls:
        return []

    sem = asyncio.Semaphore(6)

    async def _download_one(client: httpx.AsyncClient, url: str) -> dict[str, Any] | None:
        async with sem:
            try:
                resp = await client.get(url)
                if resp.status_code != 200 or not resp.content:
                    return None
                if len(resp.content) > _MAX_IMAGE_BYTES:
                    logger.debug("Imagen omitida por tamaño >4MB (%d bytes): %s", len(resp.content), url)
                    return None
                mime = _detect_image_mime(
                    url=url,
                    content_type=resp.headers.get("content-type", ""),
                    data=resp.content,
                )
                if mime is None:
                    return None
                b64_data = base64.b64encode(resp.content).decode("ascii")
                return {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": mime,
                        "data": b64_data,
                    },
                }
            except Exception as exc:
                logger.debug("No se pudo descargar foto %s: %s", url, exc)
                return None

    async with httpx.AsyncClient(timeout=8.0, follow_redirects=True, headers=headers) as client:
        downloaded = await asyncio.gather(*(_download_one(client, u) for u in candidate_urls[: capped + 4]))

    return [b for b in downloaded if b is not None][:capped]


async def inspect_room_photos_haiku(
    listing: RoomListing,
    settings: dict[str, Any],
) -> PhotoInspectionReport | None:
    """Inspect all downloaded room photos with Claude Haiku 5.5 Vision."""
    scraping_cfg = settings.get("market_scraping") or {}
    if not bool(scraping_cfg.get("fetch_listing_photos", True)) or not listing.photo_urls:
        return None

    max_photos = min(int(scraping_cfg.get("max_photos_per_listing", 15) or 15), 20)
    image_blocks = await _fetch_vision_image_blocks(listing.photo_urls, max_photos)
    if not image_blocks:
        return None

    api_key = _resolve_api_key()
    models_cfg = settings.get("models") or {}
    vision_model = str(
        models_cfg.get("vision_model")
        or models_cfg.get("triage_model")
        or _DEFAULT_TRIAGE_MODEL
    )

    system_prompt = (
        "Eres un inspector visual inmobiliario experto. Analiza TODAS las fotografías adjuntas de una habitación y su piso en Madrid.\n"
        "Describe de forma estrictamente objetiva lo que ves en las imágenes:\n"
        "- `room_spaciousness`: 'amplia' | 'mediana' | 'pequeña/zulo' | 'no visible'\n"
        "- `bed_size`: 'doble/grande' | 'individual' | 'no visible'\n"
        "- `natural_light`: 'exterior luminosa' | 'media' | 'patio oscuro/sin ventana' | 'no visible'\n"
        "- `renovation_condition`: 'reformado/moderno' | 'buen estado' | 'antiguo/gastado' | 'no visible'\n"
        "- `has_desk`: True si ves escritorio o zona clara de estudio en la habitación.\n"
        "- `has_living_room_visible`: True si hay fotos de salón/zona común.\n"
        "- `private_bathroom_visible`: True si parece tener baño en suite/privado.\n"
        "- `visual_tags`: etiquetas cortas útiles en español basadas SOLO en lo que se ve en las fotos.\n"
        "- `visual_red_flags`: defectos visibles (ej. 'Habitación muy estrecha', 'Humedades/antigua', 'Sin ventana visible', 'Cocina vieja').\n"
        "- `visual_summary`: resumen visual claro de 2-3 frases."
    )

    content_blocks: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                f"Anuncio: {listing.title} ({listing.zone}, {listing.price_eur} €). "
                f"Se adjuntan {len(image_blocks)} fotografías reales del anuncio."
            ),
        },
        *image_blocks,
    ]

    try:
        report: PhotoInspectionReport = await _invoke_structured_with_fallback(
            primary_model=vision_model,
            api_key=api_key,
            schema=PhotoInspectionReport,
            messages=[
                SystemMessage(content=system_prompt),
                HumanMessage(content=content_blocks),
            ],
            settings=settings,
            temperature=0.1,
            max_tokens=2048,
        )
        report.photos_analyzed = len(image_blocks)
        return report
    except Exception as exc:
        logger.warning("Fallo inspección visual Haiku para %s: %s", listing.id, exc)
        return None


async def evaluate_room_multimodal(
    listing: RoomListing,
    filters: dict[str, Any],
    profile: dict[str, Any],
    settings: dict[str, Any],
) -> DeepEvaluation:
    """Two-stage evaluation: Haiku 5.5 Vision over all photos -> Sonnet 5.5 final scoring."""
    api_key = _resolve_api_key()
    models_cfg = settings.get("models") or {}
    deep_model = str(models_cfg.get("deep_model") or _DEFAULT_DEEP_MODEL)

    budget_cfg = filters.get("budget") or {}
    max_total_eur = int(budget_cfg.get("max_total_with_bills_eur", 750) or 750)
    reject_agency_fee = bool(budget_cfg.get("reject_agency_fee", False))
    zones_cfg = filters.get("zones") or {}
    preferred_zones = ", ".join(str(z) for z in (zones_cfg.get("preferred") or [])) or "las configuradas en `zones.preferred`"
    acceptable_zones = ", ".join(str(z) for z in (zones_cfg.get("acceptable") or [])) or "las configuradas en `zones.acceptable`"
    excluded_zones = ", ".join(str(z) for z in (zones_cfg.get("excluded") or [])) or "ninguna"
    commute_target = str(filters.get("commute_target") or "").strip()
    move_in_cfg = filters.get("move_in") or {}
    earliest_date = str(
        move_in_cfg.get("earliest_date") or profile.get("move_in_target") or "flexible"
    ).strip()
    intended_stay = str(
        profile.get("intended_stay") or move_in_cfg.get("checkout_flexibility") or "flexible"
    ).strip()
    require_immediate = bool(move_in_cfg.get("require_immediate_availability", True))
    reject_min_stay_gte = move_in_cfg.get("reject_mandatory_min_stay_months_gte")
    vibe_cfg = filters.get("vibe_and_flatmates") or {}
    require_visits = bool(vibe_cfg.get("require_visits_friendly", False))

    candidate_name = str(profile.get("name") or "el candidato").strip()
    candidate_age = profile.get("age")
    candidate_occupation = str(profile.get("occupation") or "inquilino").strip()

    # Stage A: Inspect all photos with Claude Haiku 5.5 Vision
    photo_report = await inspect_room_photos_haiku(listing, settings)

    # Load user's favorite / discarded feedback examples from SQLite + synthesized taste profile
    try:
        pref_examples = get_db().get_preference_examples(max_favorites=6, max_discarded=6)
    except Exception:
        pref_examples = {"favorites": [], "discarded": []}
    taste_profile = load_taste_profile()

    candidate_intro = candidate_name
    if candidate_age:
        candidate_intro += f" ({candidate_age} años, {candidate_occupation})"
    else:
        candidate_intro += f" ({candidate_occupation})"
    if commute_target:
        candidate_intro += f", con destino habitual en {commute_target}"

    stay_rule = (
        f"2. DISPONIBILIDAD ({earliest_date}) Y ESTANCIA ({intended_stay}): "
        "otorga un bonus claro si la fecha de entrada y la duración encajan con `move_in` en `filters` y `intended_stay` en `profile`. "
    )
    if require_immediate:
        stay_rule += (
            "Si `require_immediate_availability=True` y el anuncio indica explícitamente una fecha futura incompatible "
            "con la entrada deseada, la nota MÁXIMA debe ser <= 25/100 y `recommended_action = 'skip'`. "
        )
    if reject_min_stay_gte:
        stay_rule += (
            f"Si obliga a una estancia mínima >= {reject_min_stay_gte} meses incompatible con lo buscado, penaliza muy fuerte o marca 'skip'.\n"
        )
    else:
        stay_rule += "\n"

    visits_rule = (
        "Penaliza fuerte si prohíbe explícitamente visitas (`require_visits_friendly=True`), pero no confundas etiquetas genéricas de 'ambiente tranquilo' con prohibición de visitas.\n"
        if require_visits
        else "Evalúa el ambiente del piso frente a `vibe_and_flatmates` y `profile.lifestyle` sin penalizar innecesariamente por plantillas genéricas salvo incompatibilidad explícita.\n"
    )

    system_prompt = (
        f"Eres el asesor principal de alquiler de habitaciones en Madrid para {candidate_intro}.\n"
        "Tu función es analizar el texto completo, los atributos, el informe visual de las fotos (generado por Haiku Visión), el perfil de gusto configurado (`taste_profile`) y los ejemplos favoritos/descartados del usuario para emitir la NOTA FINAL (0-100).\n\n"
        "Criterios clave y pesos de evaluación:\n"
        f"1. PRESUPUESTO (<= {max_total_eur} €/mes con gastos): estima `estimated_total_eur` real sumando gastos si van aparte. Penaliza fuerte si supera {max_total_eur} € reales.\n"
        + (
            "   * AGENCIA VS PARTICULAR: como `reject_agency_fee=True`, penaliza fuerte o marca 'skip' si cobra honorarios de agencia.\n"
            if reject_agency_fee
            else "   * AGENCIA VS PARTICULAR: NO descartes ni penalices fuerte por ser de agencia o profesional, pero si es particular / sin honorarios de agencia, otorga un bonus de puntuación y destácalo en `pros` como 'Sin honorarios de agencia / particular'.\n"
        )
        + stay_rule
        + f"3. UBICACIÓN: máxima valoración en zonas preferidas ({preferred_zones}); buena valoración en zonas aceptables ({acceptable_zones}); descartar o penalizar fuerte zonas excluidas ({excluded_zones})"
        + (f", teniendo en cuenta la conexión con {commute_target}." if commute_target else ".")
        + "\n"
        "4. HABITACIÓN Y PISO (combinando informe visual de Haiku + `room_requirements` en `filters` + `taste_profile`):\n"
        "   * Amplitud, distribución y espacio de estudio/escritorio según `room_requirements`.\n"
        "   * Tipo de cama, almacenaje, luz natural y ventilación (ventana real).\n"
        "   * Estado de reforma de habitación, cocina y baños; bonus por baño privado y mejor ratio baños por habitante.\n"
        "   * Zonas comunes (salón) y extras funcionales valorados en `taste_profile`.\n"
        "   * Respeta los `accepted_tradeoffs` definidos en `taste_profile` sin penalizar excesivamente lo que el usuario ya acepta.\n"
        f"5. COMPAÑEROS Y CONVIVENCIA: {visits_rule}"
        "6. CALIBRACIÓN CON GUSTO Y EJEMPLOS DEL USUARIO: usa `taste_profile` (si está presente) y `referencias_gusto_usuario` para premiar estilos, calidades y zonas alineadas con las preferencias configuradas y evitar patrones de anuncios descartados.\n"
        "- Rellena `vision_tags` combinando los hallazgos visuales de Haiku y etiquetas clave del piso (si `informe_visual_haiku` es null, incluye 'Sin inspección visual').\n"
        f"- Sé realista y exigente con `score` (0-100): reserva 85+ para opciones sobresalientes que cumplan ubicación + <={max_total_eur}€ + fechas/estancia + calidad visual, 70-84 para buenas opciones contactables, <65 para opciones flojas o incompatibles.\n"
        "- Redacta `summary` en español natural (2-3 frases claras) y define `recommended_action` como 'send' (score >= 70 y viable), 'review' (dudoso), o 'skip' (descartable)."
    )

    listing_payload = {
        "id": listing.id,
        "portal": listing.portal,
        "url": listing.url,
        "title": listing.title,
        "price_eur": listing.price_eur,
        "zone": listing.zone,
        "address": listing.address,
        "size_m2": listing.size_m2,
        "num_rooms": listing.num_rooms,
        "floor": listing.floor,
        "exterior": listing.exterior,
        "advertiser_name": listing.advertiser_name,
        "advertiser_type": listing.advertiser_type,
        "published_text": listing.published_text,
        "raw_attributes": listing.raw_attributes,
        "description": listing.description,
    }

    payload_sections = [
        f"Filtros del usuario:\n{json.dumps(filters, ensure_ascii=False, indent=2)}",
        f"Perfil del inquilino:\n{json.dumps(profile, ensure_ascii=False, indent=2)}",
        f"Datos completos del anuncio:\n{json.dumps(listing_payload, ensure_ascii=False, indent=2)}",
        (
            f"Informe visual de fotos (analizadas por Claude Haiku 5.5 Visión):\n{json.dumps(photo_report.model_dump(), ensure_ascii=False, indent=2)}"
            if photo_report is not None
            else "Informe visual de fotos: No disponible (no se pudieron descargar fotografías)."
        ),
    ]
    if taste_profile:
        payload_sections.append(
            f"Perfil de gusto configurado/aprendido (taste_profile):\n{json.dumps(taste_profile, ensure_ascii=False, indent=2)}"
        )
    if pref_examples["favorites"] or pref_examples["discarded"]:
        payload_sections.append(
            f"Referencias de gusto aprendidas del usuario (favoritos y descartados recientes):\n{json.dumps(pref_examples, ensure_ascii=False, indent=2)}"
        )

    text_prompt = "\n\n".join(payload_sections)

    return await _invoke_structured_with_fallback(
        primary_model=deep_model,
        api_key=api_key,
        schema=DeepEvaluation,
        messages=[
            SystemMessage(content=system_prompt),
            HumanMessage(content=text_prompt),
        ],
        settings=settings,
        temperature=0.1,
        max_tokens=3000,
    )


def _trim_to_max_chars(text: str, limit: int = 545) -> str:
    """Cleanly trim a drafted message below Idealista's chat box character limit."""
    cleaned = " ".join((text or "").split()).strip()
    if len(cleaned) <= limit:
        return cleaned
    sliced = cleaned[:limit].rstrip()
    for sep in (". ", "! ", "? "):
        idx = sliced.rfind(sep)
        if idx >= int(limit * 0.6):
            return sliced[: idx + 1].strip()
    last_space = sliced.rfind(" ")
    if last_space > int(limit * 0.6):
        return sliced[:last_space].rstrip(" ,;:-") + "."
    return sliced


async def draft_personalized_message(
    listing_dict: dict[str, Any],
    profile: dict[str, Any],
    settings: dict[str, Any],
) -> DraftedMessage:
    """Draft a concise, natural Spanish outreach message (<550 chars) for a listing."""
    api_key = _resolve_api_key()
    models_cfg = settings.get("models") or {}
    deep_model = str(models_cfg.get("deep_model") or _DEFAULT_DEEP_MODEL)

    candidate_name = str(profile.get("name") or "").strip()
    candidate_age = profile.get("age")
    candidate_occupation = str(profile.get("occupation") or "").strip()
    move_in_target = str(profile.get("move_in_target") or "").strip()
    intended_stay = str(profile.get("intended_stay") or "").strip()
    contact_phone = str(profile.get("contact_phone") or "").strip()
    custom_instr = str(profile.get("custom_instructions_for_message") or "").strip()

    intro_parts = []
    if candidate_name:
        intro_parts.append(candidate_name)
    if candidate_age:
        intro_parts.append(f"{candidate_age} años")
    if candidate_occupation:
        intro_parts.append(candidate_occupation)
    intro_summary = ", ".join(intro_parts) if intro_parts else "los datos de `profile`"

    stay_parts = []
    if move_in_target:
        stay_parts.append(f"entrada: {move_in_target}")
    if intended_stay:
        stay_parts.append(f"estancia: {intended_stay}")
    stay_summary = "; ".join(stay_parts) if stay_parts else "disponibilidad y duración"

    system_prompt = (
        "Eres el asistente de una persona que busca habitación en Madrid. "
        "Redacta un mensaje de primer contacto corto, directo y natural en español de España (para el chat del portal, proponiendo seguir por WhatsApp o teléfono).\n\n"
        "Reglas estrictas:\n"
        "1. LONGITUD MÁXIMA: menos de 480 caracteres (ideal entre 250 y 420 caracteres).\n"
        "2. TONO NATURAL Y SIN HALAGOS ARTIFICIALES: NO digas 'me ha llamado la atención el piso de...', 'me ha encantado tu anuncio/habitación', 'es espectacular' ni elogies muebles o extras de forma exagerada.\n"
        "3. Menciona la zona o calle del anuncio solo de pasada para ubicar de qué habitación hablas (ej. usando la zona del anuncio).\n"
        f"4. Presenta al candidato de forma natural usando solo los datos reales del perfil ({intro_summary}) y pregunta directamente por la disponibilidad ({stay_summary}) y la posibilidad de concertar una visita.\n"
        "5. Cierra proponiendo hablar directamente por WhatsApp o teléfono"
        + (f" al {contact_phone} para comentarlo rápido y coordinar visita." if contact_phone else " para comentarlo rápido y coordinar visita.")
        + "\n6. PROHIBIDO inventar datos falsos sobre el usuario o sobre la habitación.\n"
        "7. En `hook_used`, indica brevemente la referencia de zona/disponibilidad usada."
    )

    ad_context = {
        "title": listing_dict.get("title", ""),
        "zone": listing_dict.get("zone", ""),
        "price_eur": listing_dict.get("price_eur", 0),
        "advertiser_name": listing_dict.get("advertiser_name", ""),
        "advertiser_type": listing_dict.get("advertiser_type", ""),
        "description": str(listing_dict.get("description") or "")[:1400],
        "ai_summary": listing_dict.get("ai_summary", ""),
        "pros": listing_dict.get("pros", []),
        "vision_tags": listing_dict.get("vision_tags", []),
    }

    user_prompt = (
        f"Perfil del inquilino:\n{json.dumps(profile, ensure_ascii=False, indent=2)}\n\n"
        + (f"Instrucciones extra del usuario:\n{custom_instr}\n\n" if custom_instr else "")
        + f"Anuncio objetivo:\n{json.dumps(ad_context, ensure_ascii=False, indent=2)}"
    )

    draft: DraftedMessage = await _invoke_structured_with_fallback(
        primary_model=deep_model,
        api_key=api_key,
        schema=DraftedMessage,
        messages=[
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ],
        settings=settings,
        temperature=0.45,
        max_tokens=2048,
    )

    trimmed = _trim_to_max_chars(draft.message, limit=545)
    return DraftedMessage(message=trimmed, hook_used=draft.hook_used.strip())


async def parse_custom_search_request(
    prompt_text: str,
    base_filters: dict[str, Any],
    settings: dict[str, Any],
) -> CustomSearchOverrides:
    """Parse a natural-language ad-hoc search request using Claude Haiku 5.5."""
    cleaned = (prompt_text or "").strip()
    if not cleaned:
        return CustomSearchOverrides()

    api_key = _resolve_api_key()
    models_cfg = settings.get("models") or {}
    triage_model = str(models_cfg.get("triage_model") or _DEFAULT_TRIAGE_MODEL)

    system_prompt = (
        "Convierte la petición puntual de búsqueda de habitación en Madrid en filtros estructurados:\n"
        "- `zones`: lista de barrios/distritos de Madrid mencionados explícitamente (ej. ['Moncloa', 'Quevedo', 'Chamberí']). Si no menciona zonas, deja [].\n"
        "- `max_total_with_bills_eur`: precio máximo total en EUR si lo menciona (null si no).\n"
        "- `extra_requirements`: requisitos concretos extra (ej. 'balcón', 'baño privado', 'cerca del metro Quevedo').\n"
        "- `exclude_keywords`: cosas que pida excluir explícitamente.\n"
        "- `summary`: resumen de 1 frase en español."
    )

    return await _invoke_structured_with_fallback(
        primary_model=triage_model,
        api_key=api_key,
        schema=CustomSearchOverrides,
        messages=[
            SystemMessage(content=system_prompt),
            HumanMessage(
                content=(
                    f"Filtros base actuales: {json.dumps(base_filters.get('zones', {}), ensure_ascii=False)}\n"
                    f"Petición del usuario: {cleaned}"
                )
            ),
        ],
        settings=settings,
        temperature=0.05,
        max_tokens=1024,
    )
