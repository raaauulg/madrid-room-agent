"""Apify MCP and REST API v2 connector for multi-portal Madrid room listings."""

from __future__ import annotations

import json
from typing import Any, Callable

import anthropic
import httpx

from src.connectors import (
    emit_progress,
    extract_json_array,
    normalize_listing_dict,
)
from src.core.config import get_env_settings
from src.core.models import RoomListing

_APIFY_API_BASE = "https://api.apify.com/v2"
_TARGET_PORTAL_KEYWORDS = ("idealista", "fotocasa", "badi", "pisos", "madrid", "room", "habitacion")


def _has_valid_anthropic_key(api_key: str) -> bool:
    """Return True if an Anthropic API key is configured and non-placeholder."""
    cleaned = (api_key or "").strip()
    return bool(cleaned) and "TU_CLAVE" not in cleaned


def _get_max_budget(filters: dict[str, Any]) -> int:
    """Resolve max monthly budget (including bills) from filters."""
    budget = filters.get("budget") or {}
    raw = (
        budget.get("max_total_with_bills_eur")
        or budget.get("max_monthly_eur")
        or 720
    )
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 720


def _get_target_zones(filters: dict[str, Any]) -> list[str]:
    """Return preferred + acceptable Madrid zones from filters."""
    zones_cfg = filters.get("zones") or {}
    preferred = [str(z).strip() for z in (zones_cfg.get("preferred") or []) if str(z).strip()]
    acceptable = [str(z).strip() for z in (zones_cfg.get("acceptable") or []) if str(z).strip()]
    return list(dict.fromkeys([*preferred, *acceptable])) or ["Madrid"]


def _within_budget(listing: RoomListing, max_budget: int) -> bool:
    """Keep listings with unknown price or within a small tolerance above max budget."""
    if listing.price_eur <= 0:
        return True
    return listing.price_eur <= int(max_budget * 1.1)


def _extract_response_text(response: Any) -> str:
    """Extract concatenated text blocks from an Anthropic Message response."""
    blocks = getattr(response, "content", None) or []
    return "\n".join(
        block.text
        for block in blocks
        if getattr(block, "type", None) == "text" and getattr(block, "text", None)
    )


async def _fetch_via_apify_claude_mcp(
    apify_token: str,
    apify_mcp_url: str,
    anthropic_api_key: str,
    filters: dict[str, Any],
    settings: dict[str, Any],
    on_progress: Callable[..., Any] | None = None,
) -> list[RoomListing]:
    """Invoke Apify's official MCP endpoint via Anthropic's remote MCP client."""
    city = str(filters.get("city") or "Madrid")
    max_budget = _get_max_budget(filters)
    zones = _get_target_zones(filters)
    models_cfg = settings.get("models") or {}
    model = (
        models_cfg.get("triage_model")
        or models_cfg.get("deep_model")
        or "claude-haiku-4-5-20251001"
    )

    prompt = (
        f"Usa las herramientas del servidor MCP de Apify para buscar o recuperar anuncios recientes "
        f"de habitaciones en alquiler en {city} (Idealista, Fotocasa o Badi) en zonas como "
        f"{', '.join(zones[:8])}, con precio máximo {max_budget} EUR/mes.\n"
        f"Devuelve ÚNICAMENTE un array JSON válido con objetos que tengan: "
        f"url, portal, external_id, title, price_eur, zone, size_m2, description, photo_urls, attributes.\n"
        f"Si no puedes obtener anuncios, devuelve []."
    )
    server_def = {
        "type": "url",
        "url": apify_mcp_url,
        "name": "apify",
        "authorization_token": apify_token,
    }

    client = anthropic.AsyncAnthropic(api_key=anthropic_api_key)
    try:
        try:
            response = await client.beta.messages.create(
                model=model,
                max_tokens=4096,
                betas=["mcp-client-2025-04-04"],
                mcp_servers=[server_def],
                messages=[{"role": "user", "content": prompt}],
            )
        except anthropic.APIStatusError as exc:
            if exc.status_code not in (400, 404, 422):
                raise
            response = await client.beta.messages.create(
                model=model,
                max_tokens=4096,
                betas=["mcp-client-2025-11-20"],
                mcp_servers=[server_def],
                tools=[{"type": "mcp_toolset", "mcp_server_name": "apify"}],
                messages=[{"role": "user", "content": prompt}],
            )

        raw_items = extract_json_array(_extract_response_text(response))
        listings: list[RoomListing] = []
        for raw_item in raw_items:
            listing = normalize_listing_dict(raw_item, default_portal="idealista")
            if listing is not None and _within_budget(listing, max_budget):
                listings.append(listing)
        return listings
    except Exception as exc:
        await emit_progress(
            on_progress,
            f"[Apify MCP] No se pudo completar vía Claude Remote MCP: {exc}",
        )
        return []
    finally:
        await client.close()


def _parse_mcp_jsonrpc_body(resp: httpx.Response) -> dict[str, Any]:
    """Parse either plain JSON or SSE-wrapped JSON-RPC payloads from an MCP endpoint."""
    content_type = resp.headers.get("content-type", "").lower()
    if "text/event-stream" in content_type:
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    try:
                        parsed = json.loads(payload)
                        if isinstance(parsed, dict):
                            return parsed
                    except json.JSONDecodeError:
                        continue
        return {}
    try:
        parsed = resp.json()
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


async def _probe_apify_mcp_http(
    client: httpx.AsyncClient,
    apify_mcp_url: str,
    apify_token: str,
    on_progress: Callable[..., Any] | None = None,
) -> list[str]:
    """Initialize Apify MCP over HTTP JSON-RPC and return available tool names."""
    headers = {
        "Authorization": f"Bearer {apify_token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    try:
        init_resp = await client.post(
            apify_mcp_url,
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "madrid-room-agent", "version": "0.1.0"},
                },
            },
        )
        if init_resp.status_code >= 400:
            return []
        session_id = init_resp.headers.get("mcp-session-id")
        if session_id:
            headers["mcp-session-id"] = session_id

        tools_resp = await client.post(
            apify_mcp_url,
            headers=headers,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        if tools_resp.status_code >= 400:
            return []
        data = _parse_mcp_jsonrpc_body(tools_resp)
        tools = ((data.get("result") or {}).get("tools") or [])
        names = [str(t.get("name")) for t in tools if isinstance(t, dict) and t.get("name")]
        if names:
            await emit_progress(
                on_progress,
                f"[Apify MCP] Endpoint HTTP activo ({len(names)} herramientas disponibles).",
            )
        return names
    except Exception:
        return []


def _looks_like_room_dataset_item(item: dict[str, Any]) -> bool:
    """Check whether an Apify dataset item looks like a Spanish room/housing listing."""
    if not isinstance(item, dict):
        return False
    blob = " ".join(
        str(item.get(k) or "")
        for k in ("url", "detailUrl", "link", "title", "location", "address", "description")
    ).lower()
    return any(kw in blob for kw in ("idealista.com", "fotocasa.es", "badi.com", "pisos.com"))


async def _fetch_recent_apify_datasets(
    client: httpx.AsyncClient,
    apify_token: str,
    max_budget: int,
) -> list[RoomListing]:
    """Read items from recent succeeded Apify runs related to room portals."""
    headers = {"Authorization": f"Bearer {apify_token}"}
    listings: list[RoomListing] = []
    seen_ids: set[str] = set()

    resp = await client.get(
        f"{_APIFY_API_BASE}/actor-runs",
        headers=headers,
        params={"status": "SUCCEEDED", "limit": 15, "desc": "true"},
    )
    if resp.status_code >= 400:
        return []

    runs = ((resp.json() or {}).get("data") or {}).get("items") or []
    for run in runs:
        if not isinstance(run, dict):
            continue
        dataset_id = run.get("defaultDatasetId")
        if not dataset_id:
            continue
        items_resp = await client.get(
            f"{_APIFY_API_BASE}/datasets/{dataset_id}/items",
            headers=headers,
            params={"clean": "true", "limit": 150},
        )
        if items_resp.status_code >= 400:
            continue
        items = items_resp.json()
        if not isinstance(items, list):
            continue
        for item in items:
            if not _looks_like_room_dataset_item(item):
                continue
            listing = normalize_listing_dict(item)
            if listing is None or not _within_budget(listing, max_budget):
                continue
            if listing.id not in seen_ids:
                seen_ids.add(listing.id)
                listings.append(listing)
    return listings


async def _run_configured_apify_actors(
    client: httpx.AsyncClient,
    apify_token: str,
    actor_ids: list[str],
    filters: dict[str, Any],
    max_budget: int,
    on_progress: Callable[..., Any] | None = None,
) -> list[RoomListing]:
    """Execute user-configured Apify actor IDs via REST API v2 sync dataset endpoint."""
    headers = {"Authorization": f"Bearer {apify_token}"}
    city = str(filters.get("city") or "Madrid")
    listings: list[RoomListing] = []
    seen_ids: set[str] = set()

    for actor_id in actor_ids:
        clean_id = str(actor_id).strip().replace("/", "~")
        if not clean_id:
            continue
        lower = clean_id.lower()
        if "fotocasa" in lower:
            payload: dict[str, Any] = {
                "location": city,
                "transactionType": "rent",
                "propertyType": "rooms",
                "maxPrice": max_budget,
                "maxItems": 60,
            }
            default_portal = "fotocasa"
        elif "badi" in lower:
            payload = {
                "city": city,
                "maxPrice": max_budget,
                "maxItems": 60,
            }
            default_portal = "badi"
        else:
            payload = {
                "location": city,
                "operation": "rent",
                "propertyType": "bedrooms",
                "maxPrice": max_budget,
                "maxItems": 60,
                "sort": "publicationDate",
            }
            default_portal = "idealista"

        try:
            resp = await client.post(
                f"{_APIFY_API_BASE}/acts/{clean_id}/run-sync-get-dataset-items",
                headers=headers,
                params={"clean": "true", "timeout": 45},
                json=payload,
                timeout=60.0,
            )
            if resp.status_code >= 400:
                await emit_progress(
                    on_progress,
                    f"[Apify REST] Actor '{clean_id}' devolvió HTTP {resp.status_code}.",
                )
                continue
            items = resp.json()
            if not isinstance(items, list):
                continue
            for item in items:
                listing = normalize_listing_dict(item, default_portal=default_portal)
                if listing is None or not _within_budget(listing, max_budget):
                    continue
                if listing.id not in seen_ids:
                    seen_ids.add(listing.id)
                    listings.append(listing)
        except Exception as exc:
            await emit_progress(
                on_progress,
                f"[Apify REST] Error ejecutando actor '{clean_id}': {exc}",
            )
    return listings


async def _search_apify_store_actors(
    client: httpx.AsyncClient,
    apify_token: str,
) -> list[str]:
    """Search Apify Store for public Idealista/Fotocasa/Badi actors for diagnostics."""
    headers = {"Authorization": f"Bearer {apify_token}"}
    found: list[str] = []
    for query in ("idealista", "fotocasa", "badi"):
        try:
            resp = await client.get(
                f"{_APIFY_API_BASE}/store",
                headers=headers,
                params={"search": query, "limit": 3},
            )
            if resp.status_code >= 400:
                continue
            items = ((resp.json() or {}).get("data") or {}).get("items") or []
            for item in items:
                if isinstance(item, dict) and item.get("username") and item.get("name"):
                    actor_ref = f"{item['username']}~{item['name']}"
                    if any(k in actor_ref.lower() for k in _TARGET_PORTAL_KEYWORDS):
                        found.append(actor_ref)
        except Exception:
            continue
    return list(dict.fromkeys(found))


async def fetch_via_apify(
    filters: dict[str, Any],
    settings: dict[str, Any],
    on_progress: Callable[..., Any] | None = None,
) -> list[RoomListing]:
    """Fetch Madrid room listings via Apify MCP (https://mcp.apify.com) and REST API v2."""
    env = get_env_settings()
    apify_token = (env.apify_api_token or "").strip()
    if not apify_token:
        return []

    market_cfg = settings.get("market_scraping") or {}
    apify_mcp_url = str(market_cfg.get("apify_mcp_url", "https://mcp.apify.com")).strip()
    max_budget = _get_max_budget(filters)

    collected: list[RoomListing] = []
    seen_ids: set[str] = set()

    def _add_unique(items: list[RoomListing]) -> int:
        added = 0
        for item in items:
            if item.id not in seen_ids:
                seen_ids.add(item.id)
                collected.append(item)
                added += 1
        return added

    await emit_progress(on_progress, "[Apify] Consultando Apify MCP y REST API v2...")

    # 1. Try Apify official MCP endpoint via Claude Remote MCP if Anthropic key is present
    if apify_mcp_url and _has_valid_anthropic_key(env.anthropic_api_key):
        mcp_items = await _fetch_via_apify_claude_mcp(
            apify_token=apify_token,
            apify_mcp_url=apify_mcp_url,
            anthropic_api_key=env.anthropic_api_key.strip(),
            filters=filters,
            settings=settings,
            on_progress=on_progress,
        )
        added = _add_unique(mcp_items)
        if added:
            await emit_progress(
                on_progress, f"[Apify MCP] +{added} anuncios obtenidos vía MCP."
            )

    # 2. Direct httpx fallback: MCP HTTP probe + Apify REST API v2 datasets/actors
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(25.0)) as client:
            if not collected and apify_mcp_url:
                await _probe_apify_mcp_http(
                    client, apify_mcp_url, apify_token, on_progress=on_progress
                )

            dataset_items = await _fetch_recent_apify_datasets(
                client, apify_token, max_budget=max_budget
            )
            ds_added = _add_unique(dataset_items)
            if ds_added:
                await emit_progress(
                    on_progress,
                    f"[Apify REST] +{ds_added} anuncios recuperados de datasets recientes.",
                )

            actor_ids = list(market_cfg.get("apify_actor_ids") or [])
            if actor_ids:
                actor_items = await _run_configured_apify_actors(
                    client,
                    apify_token,
                    actor_ids,
                    filters=filters,
                    max_budget=max_budget,
                    on_progress=on_progress,
                )
                act_added = _add_unique(actor_items)
                if act_added:
                    await emit_progress(
                        on_progress,
                        f"[Apify REST] +{act_added} anuncios de actores configurados.",
                    )
            elif not collected:
                store_actors = await _search_apify_store_actors(client, apify_token)
                if store_actors:
                    await emit_progress(
                        on_progress,
                        "[Apify Store] Actores disponibles encontrados "
                        f"({', '.join(store_actors[:4])}); añade `apify_actor_ids` en settings.yaml si quieres ejecutarlos.",
                    )
    except Exception as exc:
        await emit_progress(on_progress, f"[Apify] Error en REST API v2: {exc}")

    return collected
