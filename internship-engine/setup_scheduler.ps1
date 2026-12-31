# Registers a daily Windows Scheduled Task at 07:30 local time (IST) to run internship-engine.
param(
    [string]$TaskName = "InternshipEngineDaily",
    [string]$TriggerTime = "07:30"
)

$ErrorActionPreference = "Stop"
$EngineDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = (Get-Command python).Source

$Action = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "-m src.pipeline run" `
    -WorkingDirectory $EngineDir

$Trigger = New-ScheduledTaskTrigger -Daily -At $TriggerTime
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Daily internship aggregator, deterministic resume tailor, and morning digest." `
    -Force

Write-Host "Registered scheduled task '$TaskName' to run daily at $TriggerTime in $EngineDir"
