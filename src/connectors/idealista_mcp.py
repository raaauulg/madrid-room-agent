"""Idealista Remote MCP and custom LangChain MCP server connectors."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Callable

import anthropic
from langchain.agents import create_agent
from langchain_anthropic import ChatAnthropic
from langchain_mcp_adapters.client import MultiServerMCPClient

from src.connectors import (
    canonicalize_url,
    emit_progress,
    extract_json_array,
    normalize_listing_dict,
    parse_float,
    parse_price_eur,
)
from src.core.config import get_env_settings
from src.core.models import RoomListing


def _has_valid_anthropic_key(api_key: str) -> bool:
    """Return True if an Anthropic API key is configured and non-placeholder."""
    cleaned = (api_key or "").strip()
    return bool(cleaned) and "TU_CLAVE" not in cleaned


def _get_target_zones(filters: dict[str, Any]) -> list[str]:
    """Collect preferred + acceptable Madrid zones, excluding excluded ones."""
    zones_cfg = filters.get("zones") or {}
    preferred = list(zones_cfg.get("preferred") or [])
    acceptable = list(zones_cfg.get("acceptable") or [])
    excluded = {str(z).strip().lower() for z in (zones_cfg.get("excluded") or [])}

    combined: list[str] = []
    seen: set[str] = set()
    for zone in [*preferred, *acceptable]:
        name = str(zone).strip()
        key = name.lower()
        if name and key not in excluded and key not in seen:
            seen.add(key)
            combined.append(name)

    return combined or [str(filters.get("city") or "Madrid")]


def _chunk_list(items: list[str], size: int) -> list[list[str]]:
    """Split a list into chunks of at most `size` items."""
    return [items[i : i + size] for i in range(0, len(items), size)]


def _get_max_budget(filters: dict[str, Any]) -> int:
    """Resolve the target maximum budget in EUR from filters."""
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


def _resolve_model_candidates(settings: dict[str, Any]) -> list[str]:
    """Return ordered Claude model IDs from settings (triage -> deep -> fallback)."""
    models_cfg = settings.get("models") or {}
    candidates = [
        models_cfg.get("triage_model"),
        models_cfg.get("deep_model"),
        models_cfg.get("fallback_model"),
        "claude-haiku-5-5",
    ]
    seen: set[str] = set()
    ordered: list[str] = []
    for model in candidates:
        if isinstance(model, str) and model.strip() and model.strip() not in seen:
            seen.add(model.strip())
            ordered.append(model.strip())
    return ordered


def _extract_response_text(response: Any) -> str:
    """Extract concatenated text blocks from an Anthropic Message response."""
    blocks = getattr(response, "content", None) or []
    parts: list[str] = []
    for block in blocks:
        block_type = getattr(block, "type", None)
        if block_type == "text" and getattr(block, "text", None):
            parts.append(block.text)
    return "\n".join(parts)


def _build_idealista_prompt(city: str, zones: list[str], max_budget: int) -> str:
    """Build a natural, direct query for Idealista MCP search_properties."""
    zones_str = ", ".join(zones)
    return (
        f"Busca habitaciones en alquiler en {zones_str}, {city} "
        f"con un precio máximo de {max_budget} euros al mes usando la herramienta `search_properties` "
        f"(operation='RENT', propertyType='ROOM', country='es', locale='es-ES'). "
        f"Después responde solo con 'OK'."
    )


def _extract_mcp_result_texts(response: Any) -> list[str]:
    """Extract raw text payloads from all mcp_tool_result blocks in an Anthropic response."""
    blocks = getattr(response, "content", None) or []
    texts: list[str] = []
    for block in blocks:
        if getattr(block, "type", None) != "mcp_tool_result":
            continue
        raw_content = getattr(block, "content", None)
        if isinstance(raw_content, str) and raw_content.strip():
            texts.append(raw_content)
        elif isinstance(raw_content, list):
            for part in raw_content:
                part_text = (
                    part.get("text")
                    if isinstance(part, dict)
                    else getattr(part, "text", None)
                )
                if isinstance(part_text, str) and part_text.strip():
                    texts.append(part_text)
    return texts


def _infer_zone_from_title(title: str, default_zone: str = "") -> str:
    """Infer Madrid district from Idealista title like '... - Chamberí'."""
    if " - " in title:
        tail = title.rsplit(" - ", 1)[-1].strip()
        if tail and len(tail) <= 45:
            return tail
    return default_zone


def _parse_mcp_tool_results(response: Any, default_zone: str = "") -> list[RoomListing]:
    """Parse structured Idealista MCP `search_properties` text blocks into RoomListing objects."""
    texts = _extract_mcp_result_texts(response)
    listings: list[RoomListing] = []
    seen_ids: set[str] = set()

    entry_header_re = re.compile(r"^(\d+)\.\s+(.+)$")
    prop_line_re = re.compile(r"^\s*-\s*([^:]+):\s*(.+)$")

    for text in texts:
        entries: list[tuple[str, dict[str, str]]] = []
        current_title: str | None = None
        current_props: dict[str, str] = {}

        for raw_line in text.splitlines():
            line = raw_line.rstrip()
            m_head = entry_header_re.match(line.strip())
            if m_head:
                if current_title is not None:
                    entries.append((current_title, current_props))
                current_title = m_head.group(2).strip()
                current_props = {}
                continue

            if current_title is not None:
                m_prop = prop_line_re.match(line)
                if m_prop:
                    k = m_prop.group(1).strip().lower()
                    v = m_prop.group(2).strip()
                    current_props[k] = v

        if current_title is not None:
            entries.append((current_title, current_props))

        for title, props in entries:
            ext_id = props.get("property code", "").strip()
            raw_url = props.get("url", "").strip()
            clean_url = canonicalize_url(raw_url)
            if not clean_url and ext_id.isdigit():
                clean_url = f"https://www.idealista.com/inmueble/{ext_id}/"
            if not ext_id and clean_url:
                m_id = re.search(r"/inmueble/(\d+)", clean_url)
                if m_id:
                    ext_id = m_id.group(1)
            if not ext_id or not clean_url:
                continue

            listing_id = f"idealista_{ext_id}"
            if listing_id in seen_ids:
                continue
            seen_ids.add(listing_id)

            price_eur = parse_price_eur(props.get("price"))
            size_m2 = parse_float(props.get("size"))
            rooms_val = props.get("rooms", "")
            num_rooms = int(m.group(1)) if (m := re.search(r"(\d+)", rooms_val)) else None
            floor = props.get("floor", "").strip()
            zone = _infer_zone_from_title(title, default_zone=default_zone)

            attrs: list[str] = ["source:idealista_mcp"]
            if props.get("features"):
                attrs.extend(s.strip() for s in props["features"].split(",") if s.strip())
            if props.get("tenant gender"):
                attrs.append(f"gender:{props['tenant gender'].strip().lower()}")
            if props.get("smoking allowed"):
                attrs.append(f"smoking:{props['smoking allowed'].strip().lower()}")
            if props.get("tenants"):
                attrs.append(f"tenants:{props['tenants'].strip()}")
            if props.get("bathrooms"):
                attrs.append(f"bathrooms:{props['bathrooms'].strip()}")

            desc_parts = [
                f"{k.capitalize()}: {v}"
                for k, v in props.items()
                if k not in ("property code", "url", "type") and v
            ]

            listings.append(
                RoomListing(
                    id=listing_id,
                    portal="idealista",
                    external_id=ext_id,
                    url=clean_url,
                    title=title,
                    price_eur=price_eur,
                    zone=zone,
                    size_m2=size_m2,
                    num_rooms=num_rooms,
                    floor=floor,
                    description=" · ".join(desc_parts),
                    raw_attributes=list(dict.fromkeys(attrs)),
                )
            )

    return listings


async def _call_remote_mcp_once(
    client: anthropic.AsyncAnthropic,
    model: str,
    mcp_url: str,
    prompt: str,
) -> Any:
    """Call Anthropic beta.messages.create prioritizing mcp-client-2025-11-20 then 2025-04-04."""
    server_def = {
        "type": "url",
        "url": mcp_url,
        "name": "idealista",
    }
    try:
        return await client.beta.messages.create(
            model=model,
            max_tokens=4096,
            betas=["mcp-client-2025-11-20"],
            mcp_servers=[server_def],
            tools=[{"type": "mcp_toolset", "mcp_server_name": "idealista"}],
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIStatusError as exc:
        if exc.status_code not in (400, 404, 422):
            raise
        return await client.beta.messages.create(
            model=model,
            max_tokens=4096,
            betas=["mcp-client-2025-04-04"],
            mcp_servers=[server_def],
            messages=[{"role": "user", "content": prompt}],
        )


async def fetch_via_claude_remote_mcp(
    filters: dict[str, Any],
    settings: dict[str, Any],
    on_progress: Callable[..., Any] | None = None,
) -> list[RoomListing]:
    """Query Idealista's remote MCP server via Anthropic's MCP client beta."""
    env = get_env_settings()
    if not _has_valid_anthropic_key(env.anthropic_api_key):
        await emit_progress(
            on_progress,
            "[Idealista MCP] ANTHROPIC_API_KEY no configurada; omitiendo MCP remoto.",
        )
        return []

    market_cfg = settings.get("market_scraping") or {}
    mcp_url = str(
        market_cfg.get(
            "idealista_remote_mcp_url",
            "https://mcp-app.idealista.com/claude/v1/mcp",
        )
    ).strip()
    if not mcp_url:
        return []

    city = str(filters.get("city") or "Madrid")
    max_budget = _get_max_budget(filters)
    zones = _get_target_zones(filters)
    batches = _chunk_list(zones, 1)
    model_candidates = _resolve_model_candidates(settings)
    primary_model = model_candidates[0]
    fallback_model = model_candidates[1] if len(model_candidates) > 1 else primary_model

    collected: list[RoomListing] = []
    seen_ids: set[str] = set()
    client = anthropic.AsyncAnthropic(api_key=env.anthropic_api_key.strip())
    semaphore = asyncio.Semaphore(4)
    collect_lock = asyncio.Lock()

    await emit_progress(
        on_progress,
        f"[Idealista MCP] Consultando {len(zones)} zonas en {len(batches)} lotes ({mcp_url})...",
    )

    async def _run_batch(idx: int, batch: list[str]) -> None:
        async with semaphore:
            prompt = _build_idealista_prompt(city, batch, max_budget)
            response = None
            last_error: Exception | None = None

            for model_name in dict.fromkeys((primary_model, fallback_model)):
                try:
                    response = await _call_remote_mcp_once(
                        client, model_name, mcp_url, prompt
                    )
                    last_error = None
                    break
                except anthropic.APIStatusError as exc:
                    last_error = exc
                    if exc.status_code in (404, 429, 529) and model_name != fallback_model:
                        continue
                    break
                except (anthropic.APIConnectionError, anthropic.APIError) as exc:
                    last_error = exc
                    break
                except Exception as exc:
                    last_error = exc
                    break

            if last_error is not None:
                status_note = (
                    f"HTTP {last_error.status_code}"
                    if isinstance(last_error, anthropic.APIStatusError)
                    else type(last_error).__name__
                )
                await emit_progress(
                    on_progress,
                    f"[Idealista MCP] Lote {idx}/{len(batches)} ({', '.join(batch)}) "
                    f"no disponible ({status_note}): {last_error}",
                )
                return

            parsed_items = _parse_mcp_tool_results(
                response, default_zone=batch[0] if len(batch) == 1 else ""
            )
            if not parsed_items:
                text = _extract_response_text(response)
                for raw_item in extract_json_array(text):
                    listing = normalize_listing_dict(
                        raw_item,
                        default_portal="idealista",
                        default_zone=batch[0] if len(batch) == 1 else "",
                    )
                    if listing is not None:
                        parsed_items.append(listing)

            batch_added = 0
            async with collect_lock:
                for listing in parsed_items:
                    if listing.id not in seen_ids:
                        seen_ids.add(listing.id)
                        collected.append(listing)
                        batch_added += 1

            await emit_progress(
                on_progress,
                f"[Idealista MCP] Lote {idx}/{len(batches)} ({', '.join(batch)}): "
                f"+{batch_added} anuncios.",
            )

    try:
        await asyncio.gather(*(_run_batch(i, b) for i, b in enumerate(batches, start=1)))
    finally:
        await client.close()

    return collected


def _parse_property_detail_texts(
    texts: list[str],
    listing_by_code: dict[str, RoomListing],
) -> list[RoomListing]:
    """Parse Idealista MCP `property_detail` text blocks into enriched RoomListing copies."""
    updated: list[RoomListing] = []
    block_split_re = re.compile(r"(?=Property\s+\d+\s+found:)", flags=re.IGNORECASE)

    for full_text in texts:
        chunks = [c.strip() for c in block_split_re.split(full_text) if c.strip()]
        for chunk in chunks:
            m_code = re.match(r"Property\s+(\d+)\s+found:\s*(.+)", chunk, flags=re.IGNORECASE)
            if not m_code:
                continue
            code = m_code.group(1).strip()
            base = listing_by_code.get(code)
            if base is None:
                continue

            attrs = list(base.raw_attributes or [])
            adv_type = base.advertiser_type
            exterior = base.exterior
            floor = base.floor
            size_m2 = base.size_m2
            num_rooms = base.num_rooms
            zone = base.zone

            # Extract key metadata lines and Characteristics section
            char_idx = chunk.find("Characteristics:")
            header_part = chunk[:char_idx] if char_idx >= 0 else chunk
            char_part = chunk[char_idx:] if char_idx >= 0 else ""

            for line in header_part.splitlines():
                m_kv = re.match(r"^\s*-\s*([^:]+):\s*(.+)$", line)
                if not m_kv:
                    continue
                k = m_kv.group(1).strip().lower()
                v = m_kv.group(2).strip()
                if k == "advertiser" and v:
                    adv_type = "particular" if "private" in v.lower() else v.lower()
                elif k == "location" and v and not zone:
                    zone = v
                elif k == "floor description" and v and not floor:
                    floor = v
                elif k == "size" and v and size_m2 is None:
                    size_m2 = parse_float(v)
                elif k == "rooms" and v and num_rooms is None:
                    m_r = re.search(r"(\d+)", v)
                    if m_r:
                        num_rooms = int(m_r.group(1))

            low_chunk = chunk.lower()
            if "exterior" in low_chunk or "ventana a la calle" in low_chunk:
                exterior = True
            elif "interior" in low_chunk and exterior is None:
                exterior = False

            # Capture high-signal attributes from Characteristics
            for line in char_part.splitlines():
                cleaned = line.strip().lstrip("-").strip()
                if not cleaned or cleaned.endswith(":"):
                    continue
                low_l = cleaned.lower()
                if any(
                    kw in low_l
                    for kw in (
                        "estancia mínima",
                        "cama ",
                        "baño",
                        "tamaño de la habitación",
                        "ventana",
                        "salón",
                        "garaje",
                        "aparcamiento",
                        "ambiente de la casa",
                        "visitas",
                        "estudian",
                        "fianza",
                        "entre ",
                        "terraza",
                        "aire acondicionado",
                    )
                ):
                    attrs.append(cleaned)

            full_desc = char_part.strip() or chunk.strip()
            merged_desc = (
                f"{base.description}\n\n{full_desc}".strip()
                if base.description and full_desc not in base.description
                else (full_desc or base.description)
            )

            updated.append(
                base.model_copy(
                    update={
                        "zone": zone,
                        "floor": floor,
                        "size_m2": size_m2,
                        "num_rooms": num_rooms,
                        "exterior": exterior,
                        "advertiser_type": adv_type,
                        "description": merged_desc,
                        "raw_attributes": list(dict.fromkeys(attrs)),
                        "details_enriched": True,
                    }
                )
            )

    return updated


async def enrich_listings_via_idealista_mcp(
    listings: list[RoomListing],
    settings: dict[str, Any],
    on_progress: Callable[..., Any] | None = None,
    stop_event: Any = None,
) -> list[RoomListing]:
    """Call Idealista MCP `property_detail` in batches of 4 to get stay rules, vibe, and specs."""
    if not listings:
        return []

    env = get_env_settings()
    if not _has_valid_anthropic_key(env.anthropic_api_key):
        return []

    market_cfg = settings.get("market_scraping") or {}
    mcp_url = str(
        market_cfg.get(
            "idealista_remote_mcp_url",
            "https://mcp-app.idealista.com/claude/v1/mcp",
        )
    ).strip()
    if not mcp_url:
        return []

    idealista_items = [
        item
        for item in listings
        if item.portal == "idealista" and (item.external_id or "").strip().isdigit()
    ]
    if not idealista_items:
        return []

    by_code = {item.external_id.strip(): item for item in idealista_items}
    codes = list(by_code.keys())
    batches = [codes[i : i + 2] for i in range(0, len(codes), 2)]
    model_candidates = _resolve_model_candidates(settings)
    primary_model = model_candidates[0]

    await emit_progress(
        on_progress,
        f"[Idealista MCP] Consultando `property_detail` para {len(codes)} candidatos en {len(batches)} lotes...",
    )

    client = anthropic.AsyncAnthropic(api_key=env.anthropic_api_key.strip())
    semaphore = asyncio.Semaphore(4)
    enriched: dict[str, RoomListing] = {}
    lock = asyncio.Lock()

    async def _run_detail_batch(idx: int, batch_codes: list[str]) -> None:
        if stop_event is not None and stop_event.is_set():
            return
        async with semaphore:
            if stop_event is not None and stop_event.is_set():
                return
            codes_str = ", ".join(batch_codes)
            prompt = (
                f"Usa la herramienta `property_detail` (country='es', locale='es-ES') "
                f"para obtener el detalle completo de estos propertyCode: {codes_str}. "
                f"Llama a `property_detail` para cada uno y responde brevemente 'OK'."
            )
            try:
                resp = await _call_remote_mcp_once(client, primary_model, mcp_url, prompt)
            except Exception as exc:
                await emit_progress(
                    on_progress,
                    f"[Idealista MCP] Error en property_detail lote {idx}/{len(batches)}: {exc}",
                )
                return

            texts = _extract_mcp_result_texts(resp)
            parsed = _parse_property_detail_texts(texts, by_code)
            async with lock:
                for item in parsed:
                    enriched[item.id] = item
            await emit_progress(
                on_progress,
                f"[Idealista MCP] Detalle lote {idx}/{len(batches)}: +{len(parsed)} enriquecidos.",
            )

    try:
        await asyncio.gather(*(_run_detail_batch(i, b) for i, b in enumerate(batches, start=1)))
    finally:
        await client.close()

    return list(enriched.values())


def _build_custom_mcp_connections(raw_servers: Any) -> dict[str, dict[str, Any]]:
    """Convert user-configured custom_mcp_servers into MultiServerMCPClient connections."""
    connections: dict[str, dict[str, Any]] = {}

    if isinstance(raw_servers, dict):
        items = [{"name": name, **cfg} for name, cfg in raw_servers.items() if isinstance(cfg, dict)]
    elif isinstance(raw_servers, list):
        items = [cfg for cfg in raw_servers if isinstance(cfg, dict)]
    else:
        return connections

    for idx, srv in enumerate(items, start=1):
        if srv.get("enabled") is False:
            continue
        name = str(srv.get("name") or f"custom_mcp_{idx}").strip()
        transport = str(srv.get("transport") or "").strip().lower()
        if not transport:
            transport = "stdio" if srv.get("command") else "streamable_http"
        if transport == "http":
            transport = "streamable_http"

        if transport == "stdio":
            command = str(srv.get("command") or "").strip()
            if not command:
                continue
            conn: dict[str, Any] = {
                "transport": "stdio",
                "command": command,
                "args": list(srv.get("args") or []),
            }
            if isinstance(srv.get("env"), dict):
                conn["env"] = dict(srv["env"])
            connections[name] = conn
        elif transport in ("streamable_http", "sse", "websocket"):
            url = str(srv.get("url") or "").strip()
            if not url:
                continue
            conn = {
                "transport": transport,
                "url": url,
            }
            if isinstance(srv.get("headers"), dict):
                conn["headers"] = dict(srv["headers"])
            connections[name] = conn

    return connections


def _extract_langchain_message_text(message: Any) -> str:
    """Extract text content from a LangChain message object or dict."""
    content = (
        message.get("content")
        if isinstance(message, dict)
        else getattr(message, "content", "")
    )
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("text"):
                parts.append(str(block["text"]))
        return "\n".join(parts)
    return str(content or "")


async def fetch_via_custom_mcp_servers(
    filters: dict[str, Any],
    settings: dict[str, Any],
    on_progress: Callable[..., Any] | None = None,
) -> list[RoomListing]:
    """Query user-configured stdio or streamable_http MCP servers via LangChain MCP adapters."""
    market_cfg = settings.get("market_scraping") or {}
    raw_servers = market_cfg.get("custom_mcp_servers") or []
    connections = _build_custom_mcp_connections(raw_servers)
    if not connections:
        return []

    env = get_env_settings()
    if not _has_valid_anthropic_key(env.anthropic_api_key):
        await emit_progress(
            on_progress,
            "[Custom MCP] ANTHROPIC_API_KEY no configurada; omitiendo servidores MCP personalizados.",
        )
        return []

    city = str(filters.get("city") or "Madrid")
    max_budget = _get_max_budget(filters)
    zones = _get_target_zones(filters)
    model_candidates = _resolve_model_candidates(settings)
    model_name = model_candidates[0]

    await emit_progress(
        on_progress,
        f"[Custom MCP] Conectando a {len(connections)} servidor(es) MCP personalizados...",
    )

    try:
        client = MultiServerMCPClient(connections)
        tools = await client.get_tools()
        if not tools:
            await emit_progress(
                on_progress,
                "[Custom MCP] No se encontraron herramientas disponibles en los servidores configurados.",
            )
            return []

        llm = ChatAnthropic(
            model=model_name,
            api_key=env.anthropic_api_key.strip(),
            max_tokens=4096,
        )
        agent = create_agent(
            model=llm,
            tools=tools,
            system_prompt=(
                "Eres un agente recolector de anuncios inmobiliarios. "
                "Usa las herramientas MCP disponibles para buscar habitaciones en alquiler "
                "y responde siempre con un array JSON estricto."
            ),
        )
        prompt = (
            f"Busca habitaciones en alquiler en {city} (zonas prioritarias: {', '.join(zones[:10])}) "
            f"con precio máximo de {max_budget} EUR/mes usando las herramientas MCP disponibles.\n"
            f"Devuelve ÚNICAMENTE un array JSON válido con objetos que incluyan: "
            f"url, external_id, title, price_eur, zone, size_m2, description, photo_urls, attributes."
        )
        result = await agent.ainvoke({"messages": [{"role": "user", "content": prompt}]})
        messages = result.get("messages") or []
        final_text = _extract_langchain_message_text(messages[-1]) if messages else ""
        raw_items = extract_json_array(final_text)

        listings: list[RoomListing] = []
        seen_ids: set[str] = set()
        for raw_item in raw_items:
            listing = normalize_listing_dict(raw_item, default_portal="idealista")
            if listing is not None and listing.id not in seen_ids:
                seen_ids.add(listing.id)
                listings.append(listing)

        await emit_progress(
            on_progress,
            f"[Custom MCP] Recolectados {len(listings)} anuncios de servidores personalizados.",
        )
        return listings
    except Exception as exc:
        await emit_progress(
            on_progress,
            f"[Custom MCP] Error consultando servidores personalizados: {exc}",
        )
        return []
