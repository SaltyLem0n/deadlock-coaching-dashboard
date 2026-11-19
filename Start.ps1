param(
    [int]$Port = 8765,
    [int]$Match = 0,
    [switch]$NoOpen
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$expectedAppId = 'ict336-deadlock-coaching-dashboard'
$predictorPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $predictorPython)) {
    $fallbackPython = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'Deadlock Live Predictor\.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $fallbackPython) {
        Write-Warning 'Dedicated local .venv not found; temporarily falling back to the legacy standalone .venv. Run .\Setup.ps1 to create this project''s own .venv.'
        $predictorPython = $fallbackPython
    } else {
        throw 'Dedicated .venv not found. Run .\Setup.ps1 once to create the local Python environment.'
    }
}

function Test-LocalPortOpen {
    param([int]$TargetPort)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect('127.0.0.1', $TargetPort, $null, $null)
        if ($async.AsyncWaitHandle.WaitOne(350, $false)) {
            $client.EndConnect($async)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

if (Test-LocalPortOpen -TargetPort $Port) {
    $nextPort = $Port + 1
    $state = $null
    try {
        $state = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/state" -TimeoutSec 2 -ErrorAction Stop
    } catch {
        $state = $null
    }

    if ($null -ne $state -and $state.PSObject.Properties['app_id'] -and $state.app_id -eq $expectedAppId) {
        $rootInfo = if ($state.PSObject.Properties['project_root'] -and $state.project_root) { " ($($state.project_root))" } else { '' }
        [Console]::Error.WriteLine("ICT 336 Deadlock Coaching Dashboard is already running on http://127.0.0.1:$Port/$rootInfo.")
        [Console]::Error.WriteLine("Open http://127.0.0.1:$Port/ directly in your browser, or start a second instance with: .\Start.ps1 -Port $nextPort")
        exit 1
    }

    if ($null -ne $state -and $state.PSObject.Properties['model_verification'] -and $state.PSObject.Properties['checkpoints']) {
        [Console]::Error.WriteLine("Port $Port is occupied by the older standalone Deadlock Live Predictor, NOT this integrated ICT 336 Coaching Dashboard.")
        [Console]::Error.WriteLine("Refusing to open the older app or kill existing processes. Stop the older server yourself or start this dashboard on another port: .\Start.ps1 -Port $nextPort")
        exit 1
    }

    [Console]::Error.WriteLine("Port $Port is already occupied by another local process.")
    [Console]::Error.WriteLine("Refusing to kill unknown processes. Free port $Port manually or start this dashboard on another port: .\Start.ps1 -Port $nextPort")
    exit 1
}

$predictorArgs = @('-m', 'deadlock_live', 'serve', '--port', "$Port")
if (-not $NoOpen) { $predictorArgs += '--open' }
if ($Match -gt 0) { $predictorArgs += @('--match', "$Match") }
& $predictorPython @predictorArgs
exit $LASTEXITCODE
