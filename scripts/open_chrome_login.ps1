$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    Write-Error "No se encontró el entorno virtual en '$PythonExe'. Ejecuta 'uv sync' primero."
    exit 1
}

Write-Host "[Madrid Room Agent] Abriendo Google Chrome normal (puerto CDP 9222) con Idealista y Badi..." -ForegroundColor Cyan
& $PythonExe -c "import asyncio; from src.sender.browser_session import open_interactive_login_window; print(asyncio.run(open_interactive_login_window()))"
exit $LASTEXITCODE
