# Requires PowerShell 5+
$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot

$venvPy = Join-Path $PSScriptRoot ".venv/Scripts/python.exe"
$py = "python"

# Fallback to Python launcher if python isn't on PATH
try {
    $null = Get-Command python -ErrorAction Stop
} catch {
    $py = "py"
    $pyArgs = @("-3")
}

if (Test-Path $venvPy) {
    $py = $venvPy
    $pyArgs = @()
} else {
    Write-Host "[AI-Orchestrator] No venv detected. Running setup..."
    if ($py -eq "py") {
        & $py @($pyArgs) "setup.py" "--skip-key-setup" "--system-deps" "--ui-deps" "--yes"
    } else {
        & $py "setup.py" "--skip-key-setup" "--system-deps" "--ui-deps" "--yes"
    }
    if ($LASTEXITCODE -ne 0) { goto Fail }
    if (Test-Path $venvPy) {
        $py = $venvPy
        $pyArgs = @()
    }
}

Write-Host "[AI-Orchestrator] Launching orchestrator..."
# Default to classic mode unless user explicitly set a mode
$hasMode = $false
foreach ($a in $args) { if ($a -match "--hummingbird" -or $a -match "--classic") { $hasMode = $true; break } }
$finalArgs = @()
if (-not $hasMode) { $finalArgs += "--classic" }
$finalArgs += $args

if ($py -eq "py") {
    & $py @($pyArgs) "orchestrator.py" @finalArgs
} else {
    & $py "orchestrator.py" @finalArgs
}
if ($LASTEXITCODE -ne 0) { goto Fail }
exit 0

:Fail
Write-Host ""
Write-Host "Launch failed. Check the error above." -ForegroundColor Red
Read-Host "Press Enter to exit"
exit 1
