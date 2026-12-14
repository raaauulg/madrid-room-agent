$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    Write-Error "No se encontró el entorno virtual en '$PythonExe'. Ejecuta 'uv sync' primero."
    exit 1
}

Write-Host "[Madrid Room Agent] Lanzando ciclo nocturno..." -ForegroundColor Cyan
& $PythonExe -m src.main run-night @args
exit $LASTEXITCODE
