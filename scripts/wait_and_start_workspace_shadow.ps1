param(
    [int]$IdleMinutes = 10,
    [int]$PollSeconds = 30
)

$ErrorActionPreference = "Stop"
$workspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
$composePath = Join-Path $workspaceRoot "docker-compose.shadow.yml"
$outputDir = Join-Path $workspaceRoot "user_data\data\shadow_control"
$logPath = Join-Path $outputDir "resource_supervisor.log"
New-Item -ItemType Directory -Force -Path $outputDir | Out-Null

function Write-SupervisorLog([string]$Message) {
    $timestamp = (Get-Date).ToUniversalTime().ToString("o")
    Add-Content -LiteralPath $logPath -Value "$timestamp $Message" -Encoding UTF8
}

$requiredIdle = [TimeSpan]::FromMinutes([Math]::Max(1, $IdleMinutes))
$poll = [Math]::Max(10, $PollSeconds)
$idleSince = $null
Write-SupervisorLog "waiting for research containers to remain absent for $IdleMinutes minute(s)"

while ($true) {
    $research = @(docker ps --filter "name=git-trader-run-" --format "{{.Names}}")
    if ($LASTEXITCODE -ne 0) {
        throw "docker ps failed"
    }
    if ($research.Count -eq 0) {
        if ($null -eq $idleSince) {
            $idleSince = Get-Date
            Write-SupervisorLog "workspace idle window started"
        }
        if (((Get-Date) - $idleSince) -ge $requiredIdle) {
            break
        }
    } else {
        if ($null -ne $idleSince) {
            Write-SupervisorLog "idle window reset by: $($research -join ',')"
        }
        $idleSince = $null
    }
    Start-Sleep -Seconds $poll
}

Write-SupervisorLog "starting isolated shadow FreqAI and risk monitor"
docker compose -f $composePath up -d shadow-collector shadow-freqai shadow-risk-monitor shadow-control-plane
if ($LASTEXITCODE -ne 0) {
    throw "shadow compose start failed"
}
Write-SupervisorLog "shadow stack start completed"
