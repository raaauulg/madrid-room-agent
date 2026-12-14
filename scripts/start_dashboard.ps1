$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    Write-Error "No se encontró el entorno virtual en '$PythonExe'. Ejecuta 'uv sync' primero."
    exit 1
}

Write-Host "[Madrid Room Agent] Arrancando Dashboard Web en http://127.0.0.1:8000 ..." -ForegroundColor Cyan
& $PythonExe -m src.main dashboard @args
exit $LASTEXITCODE
