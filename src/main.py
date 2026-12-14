"""CLI entrypoint for madrid-room-agent (dashboard, run-night, login)."""

from __future__ import annotations

import argparse
import asyncio
import inspect
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

from src.core.config import get_env_settings
from src.core.database import get_db


def _get_host_port(host_override: str | None, port_override: int | None) -> tuple[str, int]:
    env = get_env_settings()
    if isinstance(env, dict):
        env_host = env.get("dashboard_host") or env.get("DASHBOARD_HOST") or "127.0.0.1"
        env_port = int(env.get("dashboard_port") or env.get("DASHBOARD_PORT") or 8000)
    else:
        env_host = getattr(env, "dashboard_host", None) or "127.0.0.1"
        env_port = int(getattr(env, "dashboard_port", None) or 8000)
    return (host_override or str(env_host), port_override or env_port)


def _open_browser_when_ready(host: str, port: int, url: str, timeout_s: float = 20.0) -> None:
    """Poll TCP port until uvicorn is listening (up to timeout_s), then open browser."""
    deadline = time.monotonic() + timeout_s
    connect_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((connect_host, port), timeout=0.25):
                break
        except OSError:
            time.sleep(0.2)
    webbrowser.open(url)


def cmd_dashboard(args: argparse.Namespace) -> int:
    """Start the FastAPI dashboard server with APScheduler."""
    host, port = _get_host_port(args.host, args.port)
    url = f"http://{host}:{port}"
    print(f"[Madrid Room Agent] Iniciando Dashboard en {url}")

    if not args.no_browser:
        threading.Thread(
            target=_open_browser_when_ready,
            args=(host, port, url),
            daemon=True,
        ).start()

    uvicorn.run("src.web.app:app", host=host, port=port, reload=False, log_level="info")
    return 0


def cmd_run_night(args: argparse.Namespace) -> int:
    """Execute one overnight/agent run directly from the CLI and wait until finished."""
    from src.agent.graph import get_run_manager

    db = get_db()
    manager = get_run_manager()
    print(f"[Madrid Room Agent] Ejecutando modo='{args.mode}' (dry_run={args.dry_run})...")

    async def _run_and_wait() -> str:
        run_id = await manager.start_run(mode=args.mode, dry_run=args.dry_run)
        await manager.wait_for_completion()
        return run_id

    run_id = asyncio.run(_run_and_wait())
    latest = db.get_latest_run() or {}
    print(
        f"[Madrid Room Agent] Ejecución finalizada ({run_id}): "
        f"estado={latest.get('status')}, capturados={latest.get('total_scraped', 0)}, "
        f"evaluados={latest.get('deep_evaluated', 0)}, enviados={latest.get('messages_sent', 0)}, "
        f"pendientes_1click={latest.get('messages_pending_1click', 0)}"
    )
    return 0


def cmd_login(_args: argparse.Namespace) -> int:
    """Open the persistent Chrome profile window to log into Idealista."""
    from src.sender.browser_session import open_interactive_login_window

    print("[Madrid Room Agent] Abriendo Chrome persistente para iniciar sesión en Idealista...")
    print("Inicia sesión manualmente en la ventana que se abrirá y ciérrala cuando hayas terminado.")
    if inspect.iscoroutinefunction(open_interactive_login_window):
        asyncio.run(open_interactive_login_window())
    else:
        open_interactive_login_window()
    print("[Madrid Room Agent] Sesión persistente guardada en data/browser_profile.")
    return 0


def cmd_seed_demo(args: argparse.Namespace) -> int:
    """Populate the local SQLite database with sanitized demo showcase data."""
    from src.core.demo_seed import seed_demo_database

    summary = seed_demo_database(reset=not args.no_reset)
    print(
        f"[Madrid Room Agent] Base de datos demo lista (run_id={summary['run_id']}): "
        f"total={summary['total_listings']}, evaluados={summary['evaluated_count']}, "
        f"visibles={summary['visible_listings']}, enviados={summary['messages_sent']}, "
        f"pendientes_1click={summary['pending_1click']}, favoritos={summary['favorites']}, "
        f"respuestas={summary['replies']}, eventos={summary['events_logged']}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="madrid-room-agent",
        description="Agente nocturno con LangGraph y Claude para buscar y contactar habitaciones en Madrid.",
    )
    subparsers = parser.add_subparsers(dest="command")

    # dashboard (default)
    p_dash = subparsers.add_parser("dashboard", help="Inicia el Dashboard Web local (por defecto).")
    p_dash.add_argument("--no-browser", action="store_true", help="No abrir el navegador automáticamente.")
    p_dash.add_argument("--host", default=None, help="Host de escucha (por defecto 127.0.0.1).")
    p_dash.add_argument("--port", type=int, default=None, help="Puerto HTTP (por defecto 8000).")

    # run-night
    p_night = subparsers.add_parser("run-night", help="Lanza el agente directamente desde consola.")
    p_night.add_argument(
        "--mode",
        choices=["full_night", "scrape_and_eval_only", "send_queued_only"],
        default="full_night",
        help="Modo de ejecución del agente.",
    )
    p_night.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula el envío de mensajes sin pulsar el botón final de enviar.",
    )

    # login
    subparsers.add_parser("login", help="Abre Chrome persistente para iniciar sesión en Idealista.")

    # seed-demo
    p_seed = subparsers.add_parser(
        "seed-demo",
        help="Puebla la base de datos SQLite con datos ficticios de demostración.",
    )
    p_seed.add_argument(
        "--no-reset",
        action="store_true",
        help="Mantiene los datos existentes si la base de datos ya contiene anuncios.",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()

    # Default to `dashboard` when invoked with no subcommand (or only dashboard flags)
    if not raw_argv or raw_argv[0].startswith("-"):
        raw_argv = ["dashboard", *raw_argv]

    args = parser.parse_args(raw_argv)

    if args.command == "dashboard":
        return cmd_dashboard(args)
    if args.command == "run-night":
        return cmd_run_night(args)
    if args.command == "login":
        return cmd_login(args)
    if args.command == "seed-demo":
        return cmd_seed_demo(args)

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
