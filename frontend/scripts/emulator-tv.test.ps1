# Tests for emulator-tv.ps1. Run: pwsh -File frontend/scripts/emulator-tv.test.ps1
# Touches no token, gcloud, adb, emulator or real TV: Invoke-WebRequest is mocked.

$ErrorActionPreference = 'Stop'
$script:Failures = @()

function Assert-True([bool]$Cond, [string]$What) {
  if ($Cond) { Write-Host "  ok   $What" }
  else { $script:Failures += $What; Write-Host "  FAIL $What" -ForegroundColor Red }
}

function Assert-Equal([object]$Got, [object]$Want, [string]$What) {
  if ("$Got" -ceq "$Want") { Write-Host "  ok   $What" }
  else { $script:Failures += "$What (got '$Got', want '$Want')"; Write-Host "  FAIL ${What}: got '$Got', want '$Want'" -ForegroundColor Red }
}

. (Join-Path $PSScriptRoot 'emulator-tv.ps1')

# TV on: device-info answers and the name is resolved.
function Invoke-WebRequest { param($Uri, $TimeoutSec) [pscustomobject]@{ Content = '<device-info><user-device-name>Living Room</user-device-name></device-info>' } }
$info = Test-TvConnection '10.0.0.9'
Assert-True ($null -ne $info) 'TV on: probe returns device-info'
Assert-True ((Get-TvName $info '10.0.0.9') -eq 'Living Room') 'TV on: name resolved from device-info'

# TV off: nothing answers; probe returns null instead of throwing.
function Invoke-WebRequest { param($Uri, $TimeoutSec) throw 'no answer' }
$info = Test-TvConnection '10.0.0.9'
Assert-True ($null -eq $info) 'TV off: probe returns null instead of throwing'
Assert-True ((Get-TvName $info '10.0.0.9') -eq '10.0.0.9') 'TV off: name falls back to the IP'

# Power-mode: on vs standby.
Assert-True (Test-TvOn ([xml]'<device-info><power-mode>PowerOn</power-mode></device-info>')) 'PowerOn reports on'
Assert-True (Test-TvOn ([xml]'<device-info></device-info>')) 'missing power-mode reports on'
Assert-True (-not (Test-TvOn ([xml]'<device-info><power-mode>DisplayOff</power-mode></device-info>'))) 'DisplayOff reports not on'
Assert-Equal (Get-TvPowerMode ([xml]'<device-info><power-mode>DisplayOff</power-mode></device-info>')) 'DisplayOff' 'power-mode read from device-info'
Assert-Equal (Get-TvPowerMode ([xml]'<device-info></device-info>')) '' 'power-mode absent reads empty'

# Malformed XML: probe returns null instead of throwing.
function Invoke-WebRequest { param($Uri, $TimeoutSec) [pscustomobject]@{ Content = 'not xml' } }
$info = Test-TvConnection '10.0.0.9'
Assert-True ($null -eq $info) 'malformed XML: probe returns null instead of throwing'

# Name resolution falls back to friendly-device-name, then model-name.
Assert-True ((Get-TvName ([xml]'<device-info><friendly-device-name>Bedroom</friendly-device-name></device-info>') '10.0.0.9') -eq 'Bedroom') 'name falls back to friendly-device-name'
Assert-True ((Get-TvName ([xml]'<device-info><model-name>Sharp Roku TV</model-name></device-info>') '10.0.0.9') -eq 'Sharp Roku TV') 'name falls back to model-name'

if ($script:Failures.Count -gt 0) {
  Write-Host "FAILED: $($script:Failures.Count) assertion(s)." -ForegroundColor Red
  exit 1
}
Write-Host 'All assertions passed.' -ForegroundColor Green
exit 0
