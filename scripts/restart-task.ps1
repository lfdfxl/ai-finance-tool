#Requires -Version 5.1
<#
.SYNOPSIS
    Restart/start/stop the backend via Windows Scheduled Task (for admin page service control).

.DESCRIPTION
    The admin process (8849) runs inside the Task Scheduler job object. Any uvicorn
    spawned directly from an HTTP worker gets cleaned up with that job object when
    the parent request ends (verified: 8848 briefly recovered then vanished).
    So this script does NOT spawn service processes. It stops/re-triggers the
    scheduled task, letting the Task Scheduler SERVICE (system-level) re-host both
    instances with a lifecycle decoupled from the HTTP request.

    This script is launched by the admin API via WMI (Win32_Process.Create), so its
    parent is the WMI provider, NOT the admin job object. Stop-ScheduledTask can
    kill the admin process and this script still continues to re-trigger the task.

.PARAMETER Action
    restart (default) / start / stop

.NOTES
    Author: WorkBuddy    Updated: 2026-11-22
    Encoding: ASCII-only on purpose (see service control docs).
#>
param(
    [ValidateSet('restart', 'start', 'stop')]
    [string]$Action = 'restart'
)

$ErrorActionPreference = 'Continue'
$taskName = 'AI-Finance-Tool-Backend'
$root = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $root 'logs'
if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$log = Join-Path $logDir 'service-control.log'

function Log([string]$m) {
    $line = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + ' action=' + $Action + ' ' + $m
    try { Add-Content -LiteralPath $log -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue } catch {}
}

Log "requested"
try {
    $t = Get-ScheduledTask -TaskName $taskName -ErrorAction Stop
    Log "task found state=$($t.State)"
    if ($Action -eq 'stop') {
        Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        Log "task stopped"
    } elseif ($Action -eq 'start') {
        Start-ScheduledTask -TaskName $taskName -ErrorAction Stop
        Log "task started"
    } else {
        Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 3
        Start-ScheduledTask -TaskName $taskName -ErrorAction Stop
        Log "task restarted OK"
    }
} catch {
    Log ("ERROR: " + $_.Exception.Message)
}
