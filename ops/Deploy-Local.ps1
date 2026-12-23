<#
.SYNOPSIS
  Builds the monitor and runs it in a Kubernetes cluster on this computer.
.DESCRIPTION
  Needs Docker running, plus kind and kubectl. Safe to run again after a change.
  To remove everything: kind delete cluster --name transit
#>
param([switch]$SkipBuild)

$ErrorActionPreference = "Stop"
$cluster = "transit"
$context = "kind-$cluster"
$root = Split-Path $PSScriptRoot -Parent

function Invoke-Step([string]$What, [scriptblock]$Command) {
    # PowerShell does not stop when a program such as kubectl fails, so check each time.
    Write-Host "==> $What"
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$What failed" }
}

if (-not $SkipBuild) {
    Invoke-Step "Build the image" { docker build -t transit-monitor:local $root }
}
if (@(kind get clusters) -notcontains $cluster) {
    Invoke-Step "Create the cluster" { kind create cluster --name $cluster --config "$root/k8s/kind.yaml" }
}
Invoke-Step "Copy the image into the cluster" { kind load docker-image transit-monitor:local --name $cluster }
Invoke-Step "Create the namespace" { kubectl --context $context apply -f "$root/k8s/namespace.yaml" }

$secret = kubectl --context $context -n transit get secret database --ignore-not-found -o name
if (-not $secret) {
    $password = [guid]::NewGuid().ToString("N")
    Invoke-Step "Create a random database password" {
        kubectl --context $context -n transit create secret generic database "--from-literal=password=$password"
    }
}

Invoke-Step "Apply the settings" { kubectl --context $context apply -k "$root/k8s" }
Invoke-Step "Use the newest image" {
    kubectl --context $context -n transit rollout restart deployment/api deployment/collector deployment/simulator
}
Invoke-Step "Wait for the database" { kubectl --context $context -n transit rollout status statefulset/postgres --timeout=300s }
foreach ($name in "azurite", "simulator", "collector", "api") {
    Invoke-Step "Wait for $name" { kubectl --context $context -n transit rollout status "deployment/$name" --timeout=300s }
}
Write-Host "`nStatus page:  http://127.0.0.1:8080`nBreak things: http://127.0.0.1:9000"
