"""Helper CLI to open the persistent browser window and log in manually once."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.sender.browser_session import (
    BROWSER_PROFILE_DIR,
    open_interactive_login_window,
)


def main() -> None:
    print("=" * 68)
    print("  Madrid Room Agent - Inicio de sesión en navegador persistente")
    print("=" * 68)
    print(f"Perfil persistente: {BROWSER_PROFILE_DIR}")
    print()
    print("Instrucciones:")
    print("  1. Se abrirá una ventana visible de Chrome/Chromium en Idealista")
    print("     (y una segunda pestaña con Badi por si también quieres usarla).")
    print("  2. Inicia sesión normalmente en tu cuenta de Idealista.")
    print("  3. Si aparece alguna verificación humana, resuélvela tú mismo.")
    print("  4. Cuando termines y veas tu sesión iniciada, CIERRA la ventana")
    print("     del navegador (tiempo máximo de espera: 15 minutos).")
    print()

    result = asyncio.run(open_interactive_login_window())

    print()
    if result.get("closed_by_user"):
        print(
            f"Sesión guardada correctamente en {result['profile_dir']} "
            f"({result['elapsed_seconds']}s)."
        )
    else:
        print(
            f"Tiempo máximo alcanzado ({result['elapsed_seconds']}s). "
            f"Perfil guardado en {result['profile_dir']}."
        )


if __name__ == "__main__":
    main()
