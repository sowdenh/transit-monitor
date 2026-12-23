<#
.SYNOPSIS
  A recovery drill: breaks the local cluster three ways and times how it recovers.
.DESCRIPTION
  This DELETES the database on purpose, so it only runs against the local
  "kind-transit" cluster. Run ops/Deploy-Local.ps1 first.
#>
param([string]$Url = "http://127.0.0.1:8080")

$ErrorActionPreference = "Stop"
$context = "kind-transit"

function Invoke-Kubectl {
    $output = kubectl --context $context -n transit @args
    if ($LASTEXITCODE -ne 0) { throw "kubectl $args failed" }
    $output
}

function Get-Status {
    try { (Invoke-RestMethod "$Url/api/status" -TimeoutSec 5).status } catch { "no answer" }
}

function Wait-Status([string]$Wanted, [int]$Seconds = 180) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while ((Get-Status) -ne $Wanted) {
        if ($timer.Elapsed.TotalSeconds -gt $Seconds) { throw "status never became '$Wanted'" }
        Start-Sleep -Milliseconds 500
    }
}

function Get-AlertCount { @(Invoke-RestMethod "$Url/api/alerts" -TimeoutSec 5 | ForEach-Object { $_ }).Count }

function Set-Scenario([string]$Name) {
    Invoke-Kubectl exec deploy/simulator '--' python -c "import requests; requests.post('http://127.0.0.1:9000/scenario/$Name').raise_for_status()" | Out-Null
}

Set-Scenario "normal"
Wait-Status "good"
$results = @()

Write-Host "==> 1. Delete one of the two web pods while asking for the status"
$pod = @(Invoke-Kubectl get pods -l app=api -o name)[0]
Invoke-Kubectl delete $pod --wait=false | Out-Null
$asked = 60; $failed = 0
foreach ($i in 1..$asked) {
    if ((Get-Status) -eq "no answer") { $failed++ }
    Start-Sleep -Milliseconds 250
}
Invoke-Kubectl rollout status deployment/api --timeout=120s | Out-Null
$results += [pscustomobject]@{ Drill = "Lose a web pod"; Result = "$failed of $asked requests failed" }

Write-Host "==> 2. Stop the collector and see whether the monitor admits it"
$timer = [Diagnostics.Stopwatch]::StartNew()
Invoke-Kubectl scale deployment/collector --replicas=0 | Out-Null
Wait-Status "unknown"
$noticed = [int]$timer.Elapsed.TotalSeconds
Invoke-Kubectl scale deployment/collector --replicas=1 | Out-Null
Wait-Status "good"
$results += [pscustomobject]@{ Drill = "Stop the collector"; Result = "said unknown after $noticed seconds" }

Write-Host "==> 3. Back up, destroy the database and its disk, then restore"
Set-Scenario "gap"; Wait-Status "problem"
Set-Scenario "normal"; Wait-Status "good" # leaves an alert in the history to look for later
$before = Get-AlertCount
$job = "backup-drill-$(Get-Date -Format 'HHmmss')"
Invoke-Kubectl create job --from=cronjob/backup $job | Out-Null
Invoke-Kubectl wait --for=condition=complete "job/$job" --timeout=120s | Out-Null

$timer = [Diagnostics.Stopwatch]::StartNew()
Invoke-Kubectl scale deployment/collector --replicas=0 | Out-Null
Invoke-Kubectl wait --for=delete pod -l app=collector --timeout=60s | Out-Null
Invoke-Kubectl scale statefulset/postgres --replicas=0 | Out-Null
Invoke-Kubectl wait --for=delete pod/postgres-0 --timeout=60s | Out-Null
Invoke-Kubectl delete pvc data-postgres-0 | Out-Null
Write-Host "    database gone; the status page says: $(Get-Status)"

Invoke-Kubectl scale statefulset/postgres --replicas=1 | Out-Null
Invoke-Kubectl rollout status statefulset/postgres --timeout=180s | Out-Null
$pod = @(Invoke-Kubectl get pods -l app=api -o name)[0]
Invoke-Kubectl exec $pod '--' python -m transit_monitor.backup restore latest --replace | ForEach-Object { Write-Host "    $_" }
$started = [Diagnostics.Stopwatch]::StartNew()
Invoke-Kubectl scale deployment/collector --replicas=1 | Out-Null
# The restored data can look healthy by itself, so wait for a poll made after the restore.
do {
    if ($started.Elapsed.TotalSeconds -gt 180) { throw "the collector did not start again" }
    Start-Sleep -Milliseconds 500
    try {
        $age = (Invoke-RestMethod "$Url/api/status" -TimeoutSec 5).collector_age_seconds
    } catch {
        $age = [int]::MaxValue # the web pods are not back yet, so keep waiting
    }
} while ($age -ge [Math]::Floor($started.Elapsed.TotalSeconds))
Wait-Status "good"
$seconds = [int]$timer.Elapsed.TotalSeconds
$after = Get-AlertCount
$results += [pscustomobject]@{ Drill = "Destroy the database"; Result = "restored in $seconds seconds; alerts before $before, after $after" }

Write-Host ""
foreach ($line in $results) { Write-Host "$($line.Drill): $($line.Result)" }
if ($failed -gt 0 -or $after -lt $before) { Write-Host "DRILL FAILED"; exit 1 }
Write-Host "All three drills passed."
