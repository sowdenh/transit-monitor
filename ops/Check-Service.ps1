<#
.SYNOPSIS
  Asks the monitor how service is, for a person or a scheduled task.
.DESCRIPTION
  Exit code 0 is good, 1 is a service problem, and 2 means the status is unknown,
  including when the monitor itself does not answer.
.EXAMPLE
  .\ops\Check-Service.ps1
#>
param([string]$Url = "http://127.0.0.1:8080")

$ErrorActionPreference = "Stop"
try {
    $result = Invoke-RestMethod "$Url/api/status" -TimeoutSec 10
} catch {
    Write-Output "UNKNOWN: the monitor did not answer at $Url"
    exit 2
}

Write-Output "$($result.status.ToUpper()): $($result.reason)"
foreach ($wait in $result.waits) {
    $length = if ($null -eq $wait.minutes) { "no train due" } else { "$($wait.minutes) min" }
    Write-Output "  $($wait.subject): longest wait $length, at $($wait.station)"
}
switch ($result.status) {
    "good" { exit 0 }
    "problem" { exit 1 }
    default { exit 2 }
}
