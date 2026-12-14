"""FastAPI backend + APScheduler for the madrid-room-agent Morning & Night Control Center."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.agent.graph import get_run_manager
from src.core.config import PROJECT_ROOT, get_env_settings, load_all_config, save_yaml_section
from src.core.database import get_db
from src.sender.browser_session import open_interactive_login_window

STATIC_DIR = Path(__file__).resolve().parent / "static"
ENV_PATH = PROJECT_ROOT / ".env"
ENV_EXAMPLE_PATH = PROJECT_ROOT / ".env.example"
BROWSER_PROFILE_DIR = PROJECT_ROOT / "data" / "browser_profile"
CHROME_NORMAL_PROFILE_DIR = PROJECT_ROOT / "data" / "chrome_normal_profile"

_scheduler: AsyncIOScheduler | None = None
_login_task_lock = asyncio.Lock()
_login_window_active = False


def _deep_merge(base: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge updates into base, replacing lists and scalar values."""
    merged = dict(base)
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _get_env_value(env_obj: Any, attr_name: str, default: str = "") -> str:
    """Read a field safely from either a Pydantic settings object or a dict."""
    if env_obj is None:
        return os.environ.get(attr_name.upper(), default) or default
    if isinstance(env_obj, dict):
        val = env_obj.get(attr_name) or env_obj.get(attr_name.upper())
    else:
        val = getattr(env_obj, attr_name, None)
    if val:
        return str(val)
    return os.environ.get(attr_name.upper(), default) or default


def _is_valid_anthropic_key(key: str) -> bool:
    cleaned = (key or "").strip()
    if not cleaned:
        return False
    placeholder_tokens = ("TU_CLAVE_AQUI", "YOUR_KEY", "sk-ant-api03-TU_CLAVE")
    return not any(tok in cleaned for tok in placeholder_tokens)


def _mask_secret(secret: str) -> str:
    cleaned = (secret or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 10:
        return "*" * len(cleaned)
    return f"{cleaned[:7]}...{cleaned[-4:]}"


def _read_dotenv_raw() -> dict[str, str]:
    """Read key-value pairs from .env if present (without executing anything)."""
    values: dict[str, str] = {}
    if not ENV_PATH.exists():
        return values
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def _upsert_dotenv(updates: dict[str, str]) -> None:
    """Update or insert keys in .env while preserving existing comments and entries."""
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    elif ENV_EXAMPLE_PATH.exists():
        lines = ENV_EXAMPLE_PATH.read_text(encoding="utf-8").splitlines()
    else:
        lines = []

    remaining = dict(updates)
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(line)
            continue
        key, _ = stripped.split("=", 1)
        key_clean = key.strip()
        if key_clean in remaining:
            new_lines.append(f"{key_clean}={remaining.pop(key_clean)}")
        else:
            new_lines.append(line)

    for key_clean, val in remaining.items():
        new_lines.append(f"{key_clean}={val}")

    ENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def _browser_profile_ready() -> bool:
    """Return True when normal Chrome CDP or persistent browser profile has session data."""
    try:
        from src.sender.browser_session import _is_cdp_endpoint_ready

        if _is_cdp_endpoint_ready():
            return True
    except Exception:
        pass

    for profile_dir in (CHROME_NORMAL_PROFILE_DIR, BROWSER_PROFILE_DIR):
        if profile_dir.exists() and profile_dir.is_dir():
            try:
                if any(profile_dir.iterdir()):
                    return True
            except OSError:
                pass
    return False


def _normalize_listing(row: dict[str, Any]) -> dict[str, Any]:
    """Ensure JSON-encoded list columns are returned cleanly as Python lists."""
    item = dict(row)
    for field in ("photos", "photo_urls", "images", "pros", "cons", "red_flags", "alerts", "vision_tags", "photo_tags", "tags"):
        val = item.get(field)
        if isinstance(val, str):
            trimmed = val.strip()
            if trimmed.startswith("["):
                try:
                    parsed = json.loads(trimmed)
                    if isinstance(parsed, list):
                        item[field] = parsed
                except json.JSONDecodeError:
                    pass
    return item


async def _scheduled_night_job() -> None:
    """APScheduler job that runs the overnight cycle if not already active."""
    manager = get_run_manager()
    if manager.is_running:
        return
    db = get_db()
    db.log_event("INFO", "scheduler", "Inicio automático programado del ciclo nocturno (full_night).")
    await manager.start_run(mode="full_night", dry_run=False)


def _sync_scheduler_from_config(cfg: dict[str, Any] | None = None) -> None:
    """Create or reschedule the overnight cron job based on settings.yaml."""
    global _scheduler
    if _scheduler is None:
        return
    all_cfg = cfg if cfg is not None else load_all_config()
    schedule_cfg = all_cfg.get("settings", {}).get("schedule", {})
    hour = schedule_cfg.get("auto_start_cron_hour")
    minute = schedule_cfg.get("auto_start_cron_minute", 30)

    existing = _scheduler.get_job("night_auto_run")
    if existing is not None:
        existing.remove()

    if hour is not None and str(hour).strip() != "":
        try:
            hour_int = int(hour)
            minute_int = int(minute or 0)
        except (TypeError, ValueError):
            return
        if 0 <= hour_int <= 23 and 0 <= minute_int <= 59:
            _scheduler.add_job(
                _scheduled_night_job,
                trigger=CronTrigger(hour=hour_int, minute=minute_int),
                id="night_auto_run",
                replace_existing=True,
            )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize database access and configure APScheduler on startup."""
    global _scheduler
    get_db()
    _scheduler = AsyncIOScheduler()
    _sync_scheduler_from_config()
    _scheduler.start()
    try:
        yield
    finally:
        if _scheduler is not None:
            _scheduler.shutdown(wait=False)
            _scheduler = None


app = FastAPI(
    title="Madrid Room Agent Dashboard",
    description="Centro de control nocturno y matutino para búsqueda de habitación en Madrid.",
    version="0.1.0",
    lifespan=lifespan,
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# --- Pydantic Schemas ---


class ListingPatchRequest(BaseModel):
    is_favorite: bool | None = None
    is_discarded: bool | None = None
    got_reply: bool | None = None
    draft_message: str | None = None
    message_status: str | None = None


class ApiKeyUpdateRequest(BaseModel):
    anthropic_api_key: str | None = None
    apify_api_token: str | None = None


class RunStartRequest(BaseModel):
    mode: Literal["full_night", "scrape_and_eval_only", "send_queued_only"] = "full_night"
    dry_run: bool = False


class CustomSearchRequest(BaseModel):
    prompt_text: str = ""
    zones: list[str] = Field(default_factory=list)
    max_price_eur: int | None = None
    extra_requirements: list[str] = Field(default_factory=list)
    custom_urls: list[str] = Field(default_factory=list)
    max_pages_per_zone: int = Field(default=3, ge=1, le=10)
    send_messages: bool = False


# --- Routes ---


@app.get("/", include_in_schema=False)
async def serve_dashboard() -> FileResponse:
    """Serve the local Morning & Night Control Center HTML."""
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Dashboard frontend not found.")
    return FileResponse(index_path)


@app.get("/api/status")
async def get_status() -> dict[str, Any]:
    """Return live KPIs, run state, API key readiness, and browser session status."""
    db = get_db()
    manager = get_run_manager()
    env_settings = get_env_settings()
    dotenv_vals = _read_dotenv_raw()

    anthropic_key = dotenv_vals.get("ANTHROPIC_API_KEY") or _get_env_value(env_settings, "anthropic_api_key")
    apify_token = dotenv_vals.get("APIFY_API_TOKEN") or _get_env_value(env_settings, "apify_api_token")
    demo_mode = os.getenv("DEMO_MODE", "").strip().lower() in ("1", "true", "yes")

    kpis = db.get_kpis()
    cfg = load_all_config()
    max_messages = cfg.get("settings", {}).get("messaging", {}).get("max_messages_per_night", 50)
    schedule_cfg = cfg.get("settings", {}).get("schedule", {})

    return {
        "kpis": kpis,
        "is_running": bool(manager.is_running),
        "env_configured": True if demo_mode else _is_valid_anthropic_key(anthropic_key),
        "apify_configured": bool((apify_token or "").strip()),
        "browser_profile_ready": True if demo_mode else _browser_profile_ready(),
        "login_window_active": _login_window_active,
        "demo_mode": demo_mode,
        "max_messages_per_night": max_messages,
        "schedule": {
            "auto_start_cron_hour": schedule_cfg.get("auto_start_cron_hour"),
            "auto_start_cron_minute": schedule_cfg.get("auto_start_cron_minute"),
        },
    }


@app.get("/api/listings")
async def list_listings(
    min_score: int = Query(default=0, ge=0, le=100),
    status: str | None = Query(default=None),
    zone: str | None = Query(default=None),
    portal: str | None = Query(default=None),
    only_favorites: bool = Query(default=False),
    include_discarded: bool = Query(default=False),
    limit: int = Query(default=300, ge=1, le=1000),
) -> dict[str, Any]:
    """Fetch evaluated and discovered room listings filtered by query parameters."""
    db = get_db()
    rows = db.get_listings(
        min_score=min_score,
        status=status or None,
        zone=zone or None,
        portal=portal or None,
        only_favorites=only_favorites,
        include_discarded=include_discarded,
        limit=limit,
    )
    items = [_normalize_listing(row) for row in rows]
    return {"listings": items, "count": len(items)}


@app.patch("/api/listings/{listing_id}")
async def patch_listing(listing_id: str, payload: ListingPatchRequest) -> dict[str, Any]:
    """Update user flags, draft message, or 1-click sent status for a listing."""
    db = get_db()
    existing = db.get_listing(listing_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Anuncio '{listing_id}' no encontrado.")

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return {"listing": _normalize_listing(existing)}

    db.update_user_flags(listing_id, **updates)
    updated = db.get_listing(listing_id)
    if updates.get("message_status") == "sent":
        db.log_event("INFO", "dashboard", f"Marcado manualmente como enviado (1-Click): {listing_id}")
    return {"listing": _normalize_listing(updated or existing)}


@app.get("/api/config")
async def get_config() -> dict[str, Any]:
    """Return YAML configuration sections plus masked secret status."""
    cfg = load_all_config()
    env_settings = get_env_settings()
    dotenv_vals = _read_dotenv_raw()

    anthropic_key = dotenv_vals.get("ANTHROPIC_API_KEY") or _get_env_value(env_settings, "anthropic_api_key")
    apify_token = dotenv_vals.get("APIFY_API_TOKEN") or _get_env_value(env_settings, "apify_api_token")

    return {
        "settings": cfg.get("settings", {}),
        "filters": cfg.get("filters", {}),
        "profile": cfg.get("profile", {}),
        "env_status": {
            "anthropic_configured": _is_valid_anthropic_key(anthropic_key),
            "anthropic_masked": _mask_secret(anthropic_key) if _is_valid_anthropic_key(anthropic_key) else "",
            "apify_configured": bool((apify_token or "").strip()),
            "apify_masked": _mask_secret(apify_token),
        },
    }


@app.put("/api/config/apikey")
async def update_api_keys(payload: ApiKeyUpdateRequest) -> dict[str, Any]:
    """Persist ANTHROPIC_API_KEY and optional APIFY_API_TOKEN into .env."""
    updates: dict[str, str] = {}

    if payload.anthropic_api_key is not None:
        key_clean = payload.anthropic_api_key.strip()
        if key_clean:
            updates["ANTHROPIC_API_KEY"] = key_clean

    if payload.apify_api_token is not None:
        updates["APIFY_API_TOKEN"] = payload.apify_api_token.strip()

    if updates:
        _upsert_dotenv(updates)
        for env_k, env_v in updates.items():
            os.environ[env_k] = env_v
        if hasattr(get_env_settings, "cache_clear"):
            get_env_settings.cache_clear()
        get_db().log_event("INFO", "config", "Claves de API actualizadas en .env desde el Dashboard.")

    dotenv_vals = _read_dotenv_raw()
    env_settings = get_env_settings()
    anthropic_key = dotenv_vals.get("ANTHROPIC_API_KEY") or _get_env_value(env_settings, "anthropic_api_key")
    apify_token = dotenv_vals.get("APIFY_API_TOKEN") or _get_env_value(env_settings, "apify_api_token")

    return {
        "ok": True,
        "env_configured": _is_valid_anthropic_key(anthropic_key),
        "anthropic_masked": _mask_secret(anthropic_key) if _is_valid_anthropic_key(anthropic_key) else "",
        "apify_configured": bool((apify_token or "").strip()),
        "apify_masked": _mask_secret(apify_token),
    }


@app.put("/api/config/{section}")
async def update_config_section(
    section: Literal["settings", "filters", "profile"],
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Update one of the YAML configuration files (settings, filters, or profile)."""
    current = load_all_config().get(section, {})
    merged = _deep_merge(current, payload)
    save_yaml_section(section, merged)

    if section == "settings":
        _sync_scheduler_from_config({"settings": merged})

    get_db().log_event("INFO", "config", f"Configuración '{section}.yaml' guardada desde el Dashboard.")
    return {"ok": True, "section": section, "data": load_all_config().get(section, merged)}


@app.post("/api/run/start")
async def start_run(payload: RunStartRequest) -> dict[str, Any]:
    """Launch an agent run in the background."""
    manager = get_run_manager()
    if manager.is_running:
        raise HTTPException(status_code=409, detail="Ya hay una ejecución del agente en curso.")

    env_settings = get_env_settings()
    dotenv_vals = _read_dotenv_raw()
    anthropic_key = dotenv_vals.get("ANTHROPIC_API_KEY") or _get_env_value(env_settings, "anthropic_api_key")
    if payload.mode in ("full_night", "scrape_and_eval_only") and not _is_valid_anthropic_key(anthropic_key):
        raise HTTPException(
            status_code=400,
            detail="Falta configurar ANTHROPIC_API_KEY antes de iniciar el análisis con Claude.",
        )

    run_id = await manager.start_run(mode=payload.mode, dry_run=payload.dry_run)
    return {"ok": True, "started": True, "run_id": run_id, "mode": payload.mode, "dry_run": payload.dry_run}


@app.post("/api/run/custom-search")
async def start_custom_search(payload: CustomSearchRequest) -> dict[str, Any]:
    """Launch an ad-hoc custom search without modifying filters.yaml."""
    manager = get_run_manager()
    if manager.is_running:
        raise HTTPException(status_code=409, detail="Ya hay una ejecución del agente en curso.")

    env_settings = get_env_settings()
    dotenv_vals = _read_dotenv_raw()
    anthropic_key = dotenv_vals.get("ANTHROPIC_API_KEY") or _get_env_value(env_settings, "anthropic_api_key")
    if not _is_valid_anthropic_key(anthropic_key):
        raise HTTPException(
            status_code=400,
            detail="Falta configurar ANTHROPIC_API_KEY antes de iniciar el análisis con Claude.",
        )

    mode = "full_night" if payload.send_messages else "scrape_and_eval_only"
    run_id = await manager.start_run(
        mode=mode,
        dry_run=False,
        custom_search=payload.model_dump(),
    )
    return {"ok": True, "started": True, "run_id": run_id, "mode": mode, "custom_search": True}


@app.post("/api/run/stop")
async def stop_run() -> dict[str, Any]:
    """Request a graceful stop of the active agent run."""
    manager = get_run_manager()
    if not manager.is_running:
        return {"ok": True, "was_running": False}
    manager.request_stop()
    get_db().log_event("WARNING", "dashboard", "Parada solicitada por el usuario desde el Dashboard.")
    return {"ok": True, "was_running": True}


@app.post("/api/browser/login")
async def launch_browser_login(background_tasks: BackgroundTasks) -> dict[str, Any]:
    """Open the persistent Chrome window so the user can log into Idealista."""
    global _login_window_active
    if _login_window_active:
        return {"ok": True, "already_open": True, "message": "La ventana de Chrome ya está abierta."}

    async def _open_window() -> None:
        global _login_window_active
        async with _login_task_lock:
            _login_window_active = True
            db = get_db()
            db.log_event("INFO", "browser", "Abriendo tu Google Chrome normal para iniciar sesión en Idealista y Badi...")
            try:
                if inspect.iscoroutinefunction(open_interactive_login_window):
                    result = await open_interactive_login_window()
                else:
                    result = await asyncio.to_thread(open_interactive_login_window)
                mode = result.get("mode") if isinstance(result, dict) else ""
                if mode == "normal_chrome_cdp":
                    db.log_event(
                        "INFO",
                        "browser",
                        "Google Chrome normal abierto en puerto 9222 (Idealista + Badi). Inicia sesión ahí y déjalo abierto o ciérralo cuando acabes.",
                    )
                else:
                    db.log_event("INFO", "browser", "Ventana de sesión cerrada; cookies guardadas.")
            except Exception as exc:
                db.log_event("ERROR", "browser", f"Error en ventana de inicio de sesión: {exc}")
            finally:
                _login_window_active = False

    background_tasks.add_task(_open_window)
    return {"ok": True, "already_open": False, "message": "Abriendo Chrome para iniciar sesión en Idealista."}


@app.get("/api/events")
async def get_events(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
    """Return recent live log events from SQLite."""
    db = get_db()
    events = db.get_recent_events(limit)
    return {"events": events}
