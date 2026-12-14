"""Scaled overnight auto-messenger with strict CAPTCHA abort and 1-Click fallback."""

from __future__ import annotations

import asyncio
import inspect
import logging
import random
from datetime import datetime, timezone
from typing import Any, Callable

from playwright.async_api import Locator, Page

from src.sender.browser_session import (
    detect_human_verification,
    emit_progress,
    interruptible_sleep,
    is_stopped,
    persistent_browser_session,
)

logger = logging.getLogger(__name__)

HARD_MAX_MESSAGES_PER_NIGHT = 50

DEACTIVATED_MARKERS: tuple[str, ...] = (
    "este anuncio ya no está publicado",
    "anuncio dado de baja",
    "este inmueble ya no está disponible",
    "no encontramos lo que buscas",
)


async def _safe_update_status(
    db: Any,
    listing_id: str,
    status: str,
    *,
    sent_at: str | None = None,
    error: str | None = None,
) -> None:
    """Update listing message status in ``db`` tolerating minor signature variants."""
    if db is None or not listing_id:
        return
    fn = getattr(db, "update_message_status", None)
    if fn is None:
        return

    kwargs: dict[str, Any] = {}
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        has_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
        if sent_at is not None and ("sent_at" in params or has_var_kw):
            kwargs["sent_at"] = sent_at
        if error is not None:
            for key in ("error", "reason", "error_message", "message_error", "notes"):
                if key in params or has_var_kw:
                    kwargs[key] = error
                    break
    except Exception:
        if sent_at is not None:
            kwargs["sent_at"] = sent_at
        if error is not None:
            kwargs["error"] = error

    result = fn(listing_id, status, **kwargs)
    if inspect.isawaitable(result):
        await result


async def _is_listing_deactivated(page: Page) -> bool:
    try:
        body_lower: str = await page.evaluate(
            "() => (document.body && document.body.innerText ? document.body.innerText : '').toLowerCase()"
        )
    except Exception:
        return False
    return any(marker in body_lower for marker in DEACTIVATED_MARKERS)


async def _is_login_required(page: Page) -> bool:
    url_lower = (page.url or "").lower()
    if "/login" in url_lower or "iniciar-sesion" in url_lower:
        return True
    try:
        return await page.evaluate(
            """
            () => {
                const pwd = document.querySelector('input[type="password"]');
                if (!pwd) return false;
                const style = window.getComputedStyle(pwd);
                const rect = pwd.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
            }
            """
        )
    except Exception:
        return False


async def _find_first_visible(page: Page, selectors: tuple[str, ...]) -> Locator | None:
    for selector in selectors:
        loc = page.locator(selector).first
        try:
            if await loc.count() > 0 and await loc.is_visible():
                return loc
        except Exception:
            continue
    return None


async def _fill_if_visible_and_empty(
    page: Page,
    selectors: tuple[str, ...],
    value: str,
) -> None:
    if not value:
        return
    loc = await _find_first_visible(page, selectors)
    if loc is None:
        return
    try:
        current = (await loc.input_value() or "").strip()
        if not current:
            await loc.fill(value)
    except Exception:
        pass


async def _locate_contact_textarea(page: Page) -> Locator | None:
    textarea_selectors = (
        'textarea[name="contact-message"]',
        "textarea#contact-message",
        'textarea[name*="message"]',
        'textarea[name*="comment"]',
        'form[class*="contact"] textarea',
        'textarea[placeholder*="mensaje" i]',
        'textarea[placeholder*="preséntate" i]',
        'textarea[placeholder*="presentate" i]',
        'textarea[placeholder*="habitación" i]',
        "main textarea",
    )
    textarea = await _find_first_visible(page, textarea_selectors)
    if textarea is not None:
        return textarea

    # Click contact / chat trigger button if the form is collapsed behind a CTA (Idealista & Badi).
    trigger_selectors = (
        'button:has-text("Contactar por chat")',
        'button:has-text("Solicitar")',
        'button:has-text("Enviar solicitud")',
        'button:has-text("Contactar")',
        'a:has-text("Contactar")',
        'button:has-text("Enviar mensaje")',
        'button:has-text("Chat")',
        "#contact-chat-button",
        '[data-testid*="contact"]',
    )
    trigger = await _find_first_visible(page, trigger_selectors)
    if trigger is not None:
        try:
            await trigger.click()
            await asyncio.sleep(2.0)
        except Exception:
            pass
        textarea = await _find_first_visible(page, textarea_selectors)
        if textarea is None:
            textarea = await _find_first_visible(page, ("textarea",))
    return textarea


async def _locate_submit_button(page: Page) -> Locator | None:
    submit_selectors = (
        'form[class*="contact"] button[type="submit"]',
        '#contact-form button[type="submit"]',
        'button:has-text("Enviar solicitud")',
        'button:has-text("Enviar mensaje")',
        'button:has-text("Contactar por chat")',
        'button:has-text("Enviar")',
        'button[type="submit"]',
    )
    return await _find_first_visible(page, submit_selectors)


async def dispatch_night_messages(
    candidates: list[dict[str, Any]],
    settings: dict[str, Any],
    profile: dict[str, Any],
    db: Any,
    run_id: str = "",
    dry_run: bool = False,
    on_progress: Callable[..., Any] | None = None,
    stop_event: Any = None,
) -> dict[str, Any]:
    """Dispatch up to 50 personalized messages overnight with human pacing.

    Immediately aborts and marks remaining candidates as ``pending_1click`` if a
    CAPTCHA / human verification screen or login requirement is detected.
    """
    messaging_cfg = settings.get("messaging", {}) if isinstance(settings, dict) else {}
    max_messages = min(
        max(0, int(messaging_cfg.get("max_messages_per_night", HARD_MAX_MESSAGES_PER_NIGHT))),
        HARD_MAX_MESSAGES_PER_NIGHT,
    )
    mode = str(messaging_cfg.get("mode", "auto_hybrid"))
    min_delay = max(1.0, float(messaging_cfg.get("min_delay_seconds", 95)))
    max_delay = max(min_delay, float(messaging_cfg.get("max_delay_seconds", 210)))
    batch_size = max(1, int(messaging_cfg.get("batch_size_before_rest", 10)))
    batch_rest = max(0.0, float(messaging_cfg.get("batch_rest_seconds", 420)))

    sorted_candidates = sorted(
        candidates or [],
        key=lambda c: float(c.get("deep_score") or 0),
        reverse=True,
    )
    queued = sorted_candidates[:max_messages]

    stats: dict[str, Any] = {
        "run_id": run_id,
        "mode": mode,
        "dry_run": dry_run,
        "max_messages": max_messages,
        "queued_count": len(queued),
        "sent_count": 0,
        "pending_1click_count": 0,
        "not_sendable_count": 0,
        "failed_count": 0,
        "captcha_paused": False,
        "captcha_reason": None,
        "login_required": False,
        "stopped": False,
    }

    if not queued:
        return stats

    async def _mark_remaining_pending(
        remaining: list[dict[str, Any]], reason: str | None = None
    ) -> None:
        for item in remaining:
            cid = str(item.get("id") or item.get("listing_id") or "")
            if not cid:
                continue
            await _safe_update_status(db, cid, "pending_1click", error=reason)
            stats["pending_1click_count"] += 1

    if mode == "manual_1click" or dry_run:
        await _mark_remaining_pending(queued)
        await emit_progress(
            on_progress,
            f"Cola lista en modo 1-Click ({stats['pending_1click_count']} mensajes pendientes).",
            stage="dispatch_1click",
            **stats,
        )
        return stats

    profile_name = str(profile.get("name") or "") if isinstance(profile, dict) else ""
    profile_phone = str(profile.get("contact_phone") or "") if isinstance(profile, dict) else ""
    profile_email = str(profile.get("email") or "") if isinstance(profile, dict) else ""

    async with persistent_browser_session(headless=False) as context:
        page = await context.new_page()
        try:
            await _dispatch_loop_on_page(
                page=page,
                queued=queued,
                stats=stats,
                db=db,
                profile_name=profile_name,
                profile_phone=profile_phone,
                profile_email=profile_email,
                max_messages=max_messages,
                min_delay=min_delay,
                max_delay=max_delay,
                batch_size=batch_size,
                batch_rest=batch_rest,
                on_progress=on_progress,
                stop_event=stop_event,
                mark_remaining_pending=_mark_remaining_pending,
            )
        finally:
            try:
                if not page.is_closed():
                    await page.close()
            except Exception:
                pass

    return stats


async def _dispatch_loop_on_page(
    *,
    page: Page,
    queued: list[dict[str, Any]],
    stats: dict[str, Any],
    db: Any,
    profile_name: str,
    profile_phone: str,
    profile_email: str,
    max_messages: int,
    min_delay: float,
    max_delay: float,
    batch_size: int,
    batch_rest: float,
    on_progress: Callable[..., Any] | None,
    stop_event: Any,
    mark_remaining_pending: Callable[..., Any],
) -> None:
        for idx, candidate in enumerate(queued):
            if is_stopped(stop_event):
                stats["stopped"] = True
                await mark_remaining_pending(queued[idx:], reason="Detenido por el usuario")
                break

            cid = str(candidate.get("id") or candidate.get("listing_id") or "")
            url = str(candidate.get("url") or "").strip()
            draft = str(candidate.get("draft_message") or "").strip()
            title = str(candidate.get("title") or cid)[:60]

            if not cid or not url or not draft:
                if cid:
                    await _safe_update_status(
                        db, cid, "failed", error="Falta URL o mensaje borrador"
                    )
                stats["failed_count"] += 1
                continue

            await emit_progress(
                on_progress,
                f"[{idx + 1}/{len(queued)}] Abriendo anuncio: {title}",
                stage="dispatch_opening",
                current=idx + 1,
                total=len(queued),
                listing_id=cid,
            )

            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
                await interruptible_sleep(random.uniform(1.5, 2.5), stop_event)
            except Exception as exc:
                logger.warning("Failed to navigate to %s: %s", url, exc)
                await _safe_update_status(
                    db, cid, "not_sendable", error=f"Error abriendo anuncio: {exc}"
                )
                stats["not_sendable_count"] += 1
                await emit_progress(
                    on_progress,
                    f"Marcado como no enviable (error al abrir): {title}",
                    stage="dispatch_not_sendable",
                    listing_id=cid,
                )
                continue

            # Check CAPTCHA immediately after loading listing page.
            captcha_reason = await detect_human_verification(page)
            if captcha_reason:
                logger.warning("CAPTCHA detected before sending (%s). Pausing safely.", captcha_reason)
                stats["captcha_paused"] = True
                stats["captcha_reason"] = captcha_reason
                await mark_remaining_pending(queued[idx:], reason=captcha_reason)
                break

            if await _is_listing_deactivated(page):
                await _safe_update_status(
                    db, cid, "not_sendable", error="Anuncio dado de baja"
                )
                stats["not_sendable_count"] += 1
                await emit_progress(
                    on_progress,
                    f"Marcado como no enviable (anuncio dado de baja): {title}",
                    stage="dispatch_not_sendable",
                    listing_id=cid,
                )
                await interruptible_sleep(random.uniform(1.5, 3.0), stop_event)
                continue

            if await _is_login_required(page):
                logger.warning("Portal login required. Stopping auto-send safely.")
                stats["login_required"] = True
                await mark_remaining_pending(
                    queued[idx:], reason="Sesión no iniciada en el portal"
                )
                break

            textarea = await _locate_contact_textarea(page)

            # Re-check CAPTCHA or login gate after clicking Contactar/Solicitar.
            captcha_reason = await detect_human_verification(page)
            if captcha_reason:
                logger.warning("CAPTCHA detected after opening contact form (%s).", captcha_reason)
                stats["captcha_paused"] = True
                stats["captcha_reason"] = captcha_reason
                await mark_remaining_pending(queued[idx:], reason=captcha_reason)
                break

            if await _is_login_required(page):
                logger.warning("Login modal/redirect triggered after clicking Contactar.")
                stats["login_required"] = True
                await mark_remaining_pending(
                    queued[idx:], reason="Sesión no iniciada en el portal"
                )
                break

            if textarea is None:
                await _safe_update_status(
                    db,
                    cid,
                    "not_sendable",
                    error="Sin formulario de contacto (solo teléfono / Reserva Online)",
                )
                stats["not_sendable_count"] += 1
                await emit_progress(
                    on_progress,
                    f"Marcado como no enviable (sin formulario de contacto): {title}",
                    stage="dispatch_not_sendable",
                    listing_id=cid,
                )
                await interruptible_sleep(random.uniform(1.5, 3.0), stop_event)
                continue

            try:
                await textarea.click()
                await textarea.fill(draft)
                await _fill_if_visible_and_empty(
                    page,
                    ('input[name="name"]', 'input[name="contact-name"]', 'input[name*="userName"]'),
                    profile_name,
                )
                await _fill_if_visible_and_empty(
                    page,
                    ('input[name="phone"]', 'input[name="contact-phone"]', 'input[type="tel"]'),
                    profile_phone,
                )
                await _fill_if_visible_and_empty(
                    page,
                    ('input[name="email"]', 'input[type="email"]'),
                    profile_email,
                )

                submit_btn = await _locate_submit_button(page)
                if submit_btn is None:
                    await _safe_update_status(
                        db, cid, "not_sendable", error="Botón de envío no encontrado"
                    )
                    stats["not_sendable_count"] += 1
                    await emit_progress(
                        on_progress,
                        f"Marcado como no enviable (botón de envío no encontrado): {title}",
                        stage="dispatch_not_sendable",
                        listing_id=cid,
                    )
                    await interruptible_sleep(random.uniform(1.5, 3.0), stop_event)
                    continue

                await submit_btn.click()
            except Exception as exc:
                logger.warning("Failed filling/submitting form for %s: %s", url, exc)
                await _safe_update_status(
                    db, cid, "not_sendable", error=f"No se pudo enviar: {exc}"
                )
                stats["not_sendable_count"] += 1
                await emit_progress(
                    on_progress,
                    f"Marcado como no enviable (error en formulario): {title}",
                    stage="dispatch_not_sendable",
                    listing_id=cid,
                )
                await interruptible_sleep(random.uniform(1.5, 3.0), stop_event)
                continue

            # Wait 3-5s to confirm submission and catch any post-submit challenge.
            await interruptible_sleep(random.uniform(3.0, 5.0), stop_event)

            captcha_reason = await detect_human_verification(page)
            if captcha_reason:
                logger.warning("Post-submit CAPTCHA detected (%s). Pausing safely.", captcha_reason)
                stats["captcha_paused"] = True
                stats["captcha_reason"] = captcha_reason
                await mark_remaining_pending(queued[idx:], reason=captcha_reason)
                break

            if await _is_login_required(page):
                logger.warning("Post-submit login redirect detected. Stopping safely.")
                stats["login_required"] = True
                await mark_remaining_pending(
                    queued[idx:], reason="Sesión no iniciada en el portal"
                )
                break

            sent_at = datetime.now(timezone.utc).isoformat()
            await _safe_update_status(db, cid, "sent", sent_at=sent_at)
            stats["sent_count"] += 1

            await emit_progress(
                on_progress,
                f"Enviado {stats['sent_count']}/{len(queued)}: {title}",
                stage="dispatch_sent",
                listing_id=cid,
                sent_count=stats["sent_count"],
            )

            # Scaled overnight pacing between sent messages.
            remaining_after = queued[idx + 1 :]
            if not remaining_after or stats["sent_count"] >= max_messages:
                break

            if batch_size > 0 and stats["sent_count"] % batch_size == 0:
                wait_seconds = batch_rest
                wait_label = f"Pausa larga de descanso ({int(wait_seconds)}s tras {stats['sent_count']} envíos)"
            else:
                wait_seconds = random.uniform(min_delay, max_delay)
                wait_label = f"Esperando {int(wait_seconds)}s antes del siguiente mensaje..."

            await emit_progress(
                on_progress,
                wait_label,
                stage="dispatch_wait",
                wait_seconds=round(wait_seconds, 1),
                sent_count=stats["sent_count"],
            )

            if await interruptible_sleep(wait_seconds, stop_event):
                stats["stopped"] = True
                await mark_remaining_pending(
                    remaining_after, reason="Detenido por el usuario"
                )
                break
