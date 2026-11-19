param(
    [string]$Python = 'python',
    [string]$ResearchPath = 'D:\SCHOOL DOCs\ICT 324\Deadlock Project',
    [switch]$RebuildModels,
    [switch]$RebuildExample
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Host 'Creating dedicated project virtual environment (.venv)...'
    & $Python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the dedicated .venv Python environment.' }
}

Write-Host 'Installing verified runtime dependencies from requirements.txt...'
& $venvPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Could not install the required packages from requirements.txt.' }

if ($RebuildModels) {
    Write-Host 'Explicit -RebuildModels requested: re-exporting ICT 324 checkpoint models...'
    & $venvPython -m deadlock_live export-models --research-path $ResearchPath
    if ($LASTEXITCODE -ne 0) { throw 'Model export or parity verification failed.' }
} else {
    Write-Host 'Verifying existing frozen ICT 324 and ICT 336 model bundles in place (artifacts preserved unchanged)...'
    & $venvPython -m deadlock_live verify-models
    if ($LASTEXITCODE -ne 0) {
        throw 'Existing model bundle verification failed. Pass -RebuildModels only to intentionally re-export ICT 324 checkpoints.'
    }
}

if ($RebuildExample) {
    Write-Host 'Explicit -RebuildExample requested: rebuilding recorded research example...'
    & $venvPython scripts\build_example.py --research-path $ResearchPath
    if ($LASTEXITCODE -ne 0) { throw 'Could not rebuild the recorded research example.' }
} else {
    $examplePath = Join-Path $PSScriptRoot 'examples\research-match.json'
    if (-not (Test-Path -LiteralPath $examplePath)) {
        throw 'Missing examples\research-match.json. Pass -RebuildExample to regenerate it from the read-only ICT 324 archive.'
    }
}

Write-Host 'Setup and frozen-bundle verification complete. Existing model/example artifacts were preserved unchanged. Run .\Start.ps1 to open the dashboard.'
