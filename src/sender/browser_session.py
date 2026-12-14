"""Persistent visible browser session management and human-verification detection.

Uses the user's real persistent browser profile in ``headless=False`` mode and
strictly aborts on any CAPTCHA or anti-bot verification challenge without ever
attempting to bypass, spoof, or solve it.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import shutil
import subprocess
import time
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Callable
from urllib.parse import urlparse

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

try:
    from src.core.config import DATA_DIR, load_yaml_section
except ImportError:
    DATA_DIR = Path(__file__).resolve().parents[2] / "data"
    load_yaml_section = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# Single global lock ensuring only one Playwright session accesses the persistent
# profile directory at any time.
BROWSER_LOCK = asyncio.Lock()

BROWSER_PROFILE_DIR = Path(DATA_DIR) / "browser_profile"
CHROME_NORMAL_PROFILE_DIR = Path(DATA_DIR) / "chrome_normal_profile"
DEFAULT_CDP_URL = "http://127.0.0.1:9222"

DEFAULT_VIEWPORT = {"width": 1366, "height": 900}

# Ordered markers checked in URL, title, visible DOM/iframes, and visible text.
HUMAN_VERIFICATION_MARKERS: tuple[str, ...] = (
    "captcha-delivery.com",
    "datadome",
    "g-recaptcha",
    "cf-turnstile",
    "verifica que eres humano",
    "acceso bloqueado",
    "unusual traffic",
    "demasiadas peticiones",
)

IFRAME_DOM_MARKERS: tuple[str, ...] = (
    "captcha-delivery.com",
    "datadome",
    "g-recaptcha",
    "cf-turnstile",
)


class CaptchaDetectedError(Exception):
    """Raised immediately when a CAPTCHA or human-verification screen is detected."""

    def __init__(self, reason: str, partial_listings: list[Any] | None = None) -> None:
        self.reason = reason
        self.partial_listings = partial_listings or []
        super().__init__(reason)


def is_stopped(stop_event: Any) -> bool:
    """Return True if a threading/asyncio Event or callable indicates stop."""
    if stop_event is None:
        return False
    if hasattr(stop_event, "is_set"):
        return bool(stop_event.is_set())
    if callable(stop_event):
        return bool(stop_event())
    return False


async def interruptible_sleep(
    seconds: float,
    stop_event: Any = None,
    *,
    step_seconds: float = 1.0,
) -> bool:
    """Sleep in short slices, returning True immediately if stop_event triggers."""
    remaining = max(0.0, float(seconds))
    while remaining > 0:
        if is_stopped(stop_event):
            return True
        step = min(remaining, step_seconds)
        await asyncio.sleep(step)
        remaining -= step
    return is_stopped(stop_event)


async def emit_progress(
    on_progress: Callable[..., Any] | None,
    message: str,
    **extra: Any,
) -> None:
    """Invoke sync or async progress callbacks with either str or dict payload."""
    if on_progress is None:
        return
    payload: Any = {"message": message, **extra}
    try:
        sig = inspect.signature(on_progress)
        params = list(sig.parameters.values())
        if params:
            first = params[0]
            if first.annotation is str or first.name in {"msg", "message", "text", "status"}:
                payload = message
    except Exception:
        pass

    try:
        result = on_progress(payload)
        if inspect.isawaitable(result):
            await result
    except Exception as exc:
        logger.debug("on_progress callback failed: %s", exc)


async def detect_human_verification(page: Page) -> str | None:
    """Inspect title, URL, visible DOM/iframes, and text for CAPTCHA/block screens.

    Returns a descriptive reason string if any human-verification or block marker
    is detected, or ``None`` if the page looks clean.
    """
    if page is None or page.is_closed():
        return None

    url_lower = (page.url or "").lower()
    for marker in HUMAN_VERIFICATION_MARKERS:
        if marker in url_lower:
            return f"Verificación humana detectada en URL ({marker}): {page.url}"

    try:
        title_lower = (await page.title() or "").lower()
    except Exception:
        title_lower = ""

    for marker in HUMAN_VERIFICATION_MARKERS:
        if marker in title_lower:
            return f"Verificación humana detectada en título ({marker})"

    try:
        dom_hit: str | None = await page.evaluate(
            """
            ([allMarkers, iframeMarkers]) => {
                const isVisible = (el) => {
                    if (!el) return false;
                    const style = window.getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
                        return false;
                    }
                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                };

                // 1. Check iframes (DataDome/captcha-delivery even when overlayed, plus visible turnstile/recaptcha)
                const iframes = Array.from(document.querySelectorAll('iframe'));
                for (const frame of iframes) {
                    const meta = [
                        frame.getAttribute('src') || '',
                        frame.getAttribute('title') || '',
                        frame.id || '',
                        typeof frame.className === 'string' ? frame.className : '',
                    ].join(' ').toLowerCase();

                    for (const marker of iframeMarkers) {
                        if (meta.includes(marker)) {
                            if (marker === 'captcha-delivery.com' || marker === 'datadome' || isVisible(frame)) {
                                return `iframe:${marker}`;
                            }
                        }
                    }
                }

                // 2. Check visible challenge containers in DOM
                const challengeEls = Array.from(
                    document.querySelectorAll(
                        '.g-recaptcha, .cf-turnstile, [id*="datadome"], [class*="datadome"], [src*="captcha-delivery.com"]'
                    )
                );
                for (const el of challengeEls) {
                    if (!isVisible(el)) continue;
                    const meta = [
                        el.id || '',
                        typeof el.className === 'string' ? el.className : '',
                        el.getAttribute('src') || '',
                    ].join(' ').toLowerCase();
                    for (const marker of iframeMarkers) {
                        if (meta.includes(marker)) {
                            return `dom:${marker}`;
                        }
                    }
                }

                // 3. Check visible text on page
                const bodyText = (document.body && document.body.innerText ? document.body.innerText : '').toLowerCase();
                for (const marker of allMarkers) {
                    if (bodyText.includes(marker)) {
                        return `text:${marker}`;
                    }
                }

                return null;
            }
            """,
            [list(HUMAN_VERIFICATION_MARKERS), list(IFRAME_DOM_MARKERS)],
        )
    except Exception:
        dom_hit = None

    if dom_hit:
        return f"Verificación humana detectada en página ({dom_hit})"

    return None


async def ensure_no_captcha(page: Page) -> None:
    """Raise ``CaptchaDetectedError`` immediately if verification is detected."""
    reason = await detect_human_verification(page)
    if reason:
        raise CaptchaDetectedError(reason)


def _get_browser_settings() -> tuple[bool, str, str]:
    """Read browser CDP settings from settings.yaml with safe defaults."""
    if load_yaml_section is None:
        return True, DEFAULT_CDP_URL, ""
    try:
        cfg = load_yaml_section("settings")
        browser_cfg = cfg.get("browser") or {}
        use_cdp = bool(browser_cfg.get("use_normal_chrome_cdp", True))
        cdp_url = str(browser_cfg.get("cdp_url") or DEFAULT_CDP_URL).strip() or DEFAULT_CDP_URL
        exe = str(browser_cfg.get("chrome_executable") or "").strip()
        return use_cdp, cdp_url, exe
    except Exception:
        return True, DEFAULT_CDP_URL, ""


def find_system_chrome_executable(configured_path: str = "") -> str | None:
    """Locate the user's normal Google Chrome executable if installed."""
    candidates: list[str] = []
    if configured_path:
        candidates.append(configured_path)
    for env_var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(env_var)
        if base:
            candidates.append(str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"))
    for bin_name in ("chrome", "google-chrome", "google-chrome-stable"):
        found = shutil.which(bin_name)
        if found:
            candidates.append(found)

    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
    return None


def _extract_cdp_port(cdp_url: str) -> int:
    parsed = urlparse(cdp_url)
    return parsed.port or 9222


def _is_cdp_endpoint_ready(cdp_url: str = DEFAULT_CDP_URL) -> bool:
    """Check if Chrome's DevTools HTTP endpoint responds on cdp_url."""
    target = cdp_url.rstrip("/") + "/json/version"
    try:
        with urllib.request.urlopen(target, timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def launch_normal_chrome_for_cdp(
    urls: list[str] | None = None,
    *,
    cdp_url: str = DEFAULT_CDP_URL,
    configured_exe: str = "",
) -> dict[str, Any]:
    """Launch standard Google Chrome (without automation flags) with remote debugging."""
    chrome_exe = find_system_chrome_executable(configured_exe)
    if not chrome_exe:
        raise FileNotFoundError("Google Chrome no está instalado en el sistema.")

    CHROME_NORMAL_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    port = _extract_cdp_port(cdp_url)
    already_running = _is_cdp_endpoint_ready(cdp_url)

    popen_kwargs: dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )

    target_urls = [u for u in (urls or []) if u]
    if not already_running:
        cmd = [
            chrome_exe,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={CHROME_NORMAL_PROFILE_DIR}",
            "--no-first-run",
            "--no-default-browser-check",
            *target_urls,
        ]
        subprocess.Popen(cmd, **popen_kwargs)
    elif target_urls:
        # Open requested tabs inside the already-running normal Chrome profile
        cmd = [
            chrome_exe,
            f"--user-data-dir={CHROME_NORMAL_PROFILE_DIR}",
            *target_urls,
        ]
        subprocess.Popen(cmd, **popen_kwargs)

    deadline = time.monotonic() + 12.0
    ready = _is_cdp_endpoint_ready(cdp_url)
    while not ready and time.monotonic() < deadline:
        time.sleep(0.3)
        ready = _is_cdp_endpoint_ready(cdp_url)

    return {
        "status": "ok" if ready else "pending",
        "cdp_ready": ready,
        "already_running": already_running,
        "chrome_executable": chrome_exe,
        "cdp_url": cdp_url,
        "profile_dir": str(CHROME_NORMAL_PROFILE_DIR),
    }


async def launch_persistent_browser(
    playwright: Playwright,
    *,
    headless: bool = False,
) -> BrowserContext:
    """Launch persistent Chromium context preferring installed Google Chrome.

    Falls back to Playwright's bundled Chromium (``channel=None``) when Google
    Chrome is not available on the machine.
    """
    BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    common_kwargs: dict[str, Any] = {
        "user_data_dir": str(BROWSER_PROFILE_DIR),
        "headless": headless,
        "viewport": DEFAULT_VIEWPORT,
        "locale": "es-ES",
    }

    try:
        return await playwright.chromium.launch_persistent_context(
            channel="chrome",
            **common_kwargs,
        )
    except Exception as chrome_exc:
        logger.info(
            "Google Chrome channel unavailable (%s); falling back to bundled Chromium.",
            chrome_exc,
        )
        return await playwright.chromium.launch_persistent_context(
            channel=None,
            **common_kwargs,
        )


@asynccontextmanager
async def persistent_browser_session(
    *,
    headless: bool = False,
) -> AsyncIterator[BrowserContext]:
    """Acquire ``BROWSER_LOCK`` and yield a persistent BrowserContext.

    When ``browser.use_normal_chrome_cdp`` is enabled and Google Chrome is available,
    connects over CDP to the user's normal Chrome session without closing their window
    on exit. Falls back to Playwright persistent context otherwise.
    """
    use_cdp, cdp_url, configured_exe = _get_browser_settings()
    async with BROWSER_LOCK:
        async with async_playwright() as pw:
            if use_cdp and not headless:
                if not _is_cdp_endpoint_ready(cdp_url):
                    chrome_exe = find_system_chrome_executable(configured_exe)
                    if chrome_exe:
                        try:
                            await asyncio.to_thread(
                                launch_normal_chrome_for_cdp,
                                [],
                                cdp_url=cdp_url,
                                configured_exe=configured_exe,
                            )
                        except Exception as exc:
                            logger.warning("No se pudo arrancar Chrome normal CDP: %s", exc)

                if _is_cdp_endpoint_ready(cdp_url):
                    try:
                        browser = await pw.chromium.connect_over_cdp(cdp_url)
                        context = (
                            browser.contexts[0]
                            if browser.contexts
                            else await browser.new_context(
                                viewport=DEFAULT_VIEWPORT, locale="es-ES"
                            )
                        )
                        try:
                            yield context
                        finally:
                            # Do NOT close the user's normal Chrome window; just disconnect.
                            pass
                        return
                    except Exception as cdp_exc:
                        logger.warning(
                            "Fallo conectando vía CDP a %s (%s); usando perfil Playwright.",
                            cdp_url,
                            cdp_exc,
                        )

            context = await launch_persistent_browser(pw, headless=headless)
            try:
                yield context
            finally:
                try:
                    await context.close()
                except Exception:
                    pass


async def open_interactive_login_window(
    target_url: str = "https://www.idealista.com/login",
    *,
    timeout_seconds: int = 900,
) -> dict[str, Any]:
    """Open normal Google Chrome (preferred) or Playwright so the user can log into Idealista & Badi.

    Launching normal Chrome directly avoids Playwright's automation flags so Google
    Sign-In ("Continuar con Google") works cleanly for both Idealista and Badi.
    """
    use_cdp, cdp_url, configured_exe = _get_browser_settings()
    if use_cdp:
        chrome_exe = find_system_chrome_executable(configured_exe)
        if chrome_exe:
            async with BROWSER_LOCK:
                info = await asyncio.to_thread(
                    launch_normal_chrome_for_cdp,
                    [target_url, "https://badi.com/es/"],
                    cdp_url=cdp_url,
                    configured_exe=configured_exe,
                )
            return {
                **info,
                "mode": "normal_chrome_cdp",
                "closed_by_user": False,
            }

    started = time.monotonic()
    closed_event = asyncio.Event()

    async with BROWSER_LOCK:
        async with async_playwright() as pw:
            context = await launch_persistent_browser(pw, headless=False)
            context.on("close", lambda *_: closed_event.set())

            idealista_page = (
                context.pages[0] if context.pages else await context.new_page()
            )
            try:
                await idealista_page.goto(
                    target_url, wait_until="domcontentloaded", timeout=45_000
                )
            except Exception as exc:
                logger.warning("Failed to load initial login URL %s: %s", target_url, exc)

            # Open secondary Badi tab as a convenience without stealing focus.
            try:
                badi_page = await context.new_page()
                await badi_page.goto(
                    "https://badi.com/es/", wait_until="domcontentloaded", timeout=30_000
                )
            except Exception as exc:
                logger.debug("Optional Badi tab failed to load: %s", exc)

            try:
                await idealista_page.bring_to_front()
            except Exception:
                pass

            closed_by_user = False
            while not closed_event.is_set():
                elapsed = time.monotonic() - started
                if elapsed >= timeout_seconds:
                    break

                # If user closed all open tabs, consider the login session finished.
                try:
                    if not context.pages:
                        closed_by_user = True
                        break
                except Exception:
                    closed_by_user = True
                    break

                try:
                    await asyncio.wait_for(closed_event.wait(), timeout=1.0)
                    closed_by_user = True
                    break
                except asyncio.TimeoutError:
                    continue

            if closed_event.is_set():
                closed_by_user = True

            if not closed_by_user:
                try:
                    await context.close()
                except Exception:
                    pass

    elapsed_total = round(time.monotonic() - started, 1)
    return {
        "status": "ok" if closed_by_user else "timeout",
        "closed_by_user": closed_by_user,
        "profile_dir": str(BROWSER_PROFILE_DIR),
        "elapsed_seconds": elapsed_total,
    }
