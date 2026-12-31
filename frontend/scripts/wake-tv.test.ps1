# Tests for wake-tv.ps1. Run: pwsh -File frontend/scripts/wake-tv.test.ps1
# Touches no token, gcloud, adb, emulator, real TV or the real %LOCALAPPDATA%
# state file: Invoke-WebRequest, Send-Wol, Get-Date and Start-Sleep are faked,
# and state goes to a fresh temp folder.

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

# --- syntax check (ParseFile collects errors via its third [ref] argument) ---
foreach ($script in 'wake-tv.ps1', 'emulator-tv.ps1', 'emulator.ps1') {
  $tokens = $null; $errors = $null
  [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot $script), [ref]$tokens, [ref]$errors) | Out-Null
  Assert-True (($errors | Measure-Object).Count -eq 0) "$script parses with no errors"
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("tvhub-wake-test-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force $tmp | Out-Null
$StatePath = Join-Path $tmp 'tv.json'
$ConfigPath = Join-Path $tmp 'config.toml'

. (Join-Path $PSScriptRoot 'wake-tv.ps1')

# --- fakes ----------------------------------------------------------------

$script:InnerXml = ''            # device-info inner XML; '' means "no answer"
$script:PowerOnIps = @()         # each Send-PowerOn target URI
$script:WolArgs = @()            # each Send-Wol {Mac, Ip}
$script:WolWakes = $true         # whether a WoL brings the TV back
$script:Now = [datetime]'2026-01-01T00:00:00'

function Reset-Fakes {
  $script:InnerXml = ''
  $script:PowerOnIps = @()
  $script:WolArgs = @()
  $script:WolWakes = $true
  $script:Now = [datetime]'2026-01-01T00:00:00'
  if (Test-Path $StatePath) { Remove-Item $StatePath }
  if (Test-Path $ConfigPath) { Remove-Item $ConfigPath }
}

function Invoke-WebRequest {
  param($Uri, [string]$Method = 'Get', $TimeoutSec)
  if ($Method -eq 'Post' -and $Uri -match '/keypress/PowerOn$') {
    $script:PowerOnIps += $Uri
    $script:InnerXml = [regex]::Replace($script:InnerXml, '<power-mode>[^<]*</power-mode>', '<power-mode>PowerOn</power-mode>')
    return
  }
  if ($Uri -match '/query/device-info') {
    if ($script:InnerXml) { return [pscustomobject]@{ Content = "<device-info>$($script:InnerXml)</device-info>" } }
    throw 'no answer'
  }
  throw "unexpected request: $Uri"
}

function Send-Wol {
  param([string]$Mac, [string]$Ip)
  $script:WolArgs += [pscustomobject]@{ Mac = $Mac; Ip = $Ip }
  if ($script:WolWakes) {
    $script:InnerXml = '<power-mode>DisplayOff</power-mode><network-type>wifi</network-type><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac>'
  }
}

function Get-Date { return $script:Now }
function Start-Sleep { param([int]$Milliseconds, [int]$Seconds = 0) $script:Now = $script:Now.AddMilliseconds($Milliseconds + ($Seconds * 1000)) }

# --- already on -----------------------------------------------------------

Reset-Fakes
$script:InnerXml = '<power-mode>PowerOn</power-mode><network-type>wifi</network-type><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac>'
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True $ok 'already on: Wake-Tv returns true'
Assert-Equal $script:PowerOnIps.Count 0 'already on: no PowerOn keypress sent'
Assert-Equal $script:WolArgs.Count 0 'already on: no Wake-on-LAN sent'
$saved = Get-Content $StatePath -Raw | ConvertFrom-Json
Assert-Equal $saved.ip '10.0.0.9' 'already on: ip saved'
Assert-Equal $saved.mac 'd8:31:34:aa:bb:cc' 'already on: mac saved, normalized'

# --- standby --------------------------------------------------------------

Reset-Fakes
$script:InnerXml = '<power-mode>DisplayOff</power-mode><network-type>wifi</network-type><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac>'
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True $ok 'standby: Wake-Tv returns true'
Assert-Equal $script:PowerOnIps.Count 1 'standby: PowerOn sent once'
Assert-Equal $script:WolArgs.Count 0 'standby: no Wake-on-LAN (network was up)'

# --- asleep, then answers -------------------------------------------------

Reset-Fakes
Save-TvState -Ip '10.0.0.9' -Mac 'd8:31:34:aa:bb:cc' -Path $StatePath
$script:InnerXml = ''
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True $ok 'asleep then answers: Wake-Tv returns true'
Assert-Equal $script:WolArgs.Count 1 'asleep: Wake-on-LAN sent once'
Assert-Equal $script:WolArgs[0].Mac 'd8:31:34:aa:bb:cc' 'asleep: WoL uses the saved MAC'
Assert-Equal $script:WolArgs[0].Ip '10.0.0.9' 'asleep: WoL targets the TV IP'
Assert-Equal $script:PowerOnIps.Count 1 'asleep: PowerOn sent once it answered'

# --- never answers --------------------------------------------------------

Reset-Fakes
$script:WolWakes = $false
Save-TvState -Ip '10.0.0.9' -Mac 'd8:31:34:aa:bb:cc' -Path $StatePath
$script:InnerXml = ''
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True (-not $ok) 'never answers: Wake-Tv returns false'
Assert-Equal $script:WolArgs.Count 1 'never answers: WoL still sent'
Assert-Equal $script:PowerOnIps.Count 0 'never answers: no PowerOn'

# --- MAC unknown ----------------------------------------------------------

Reset-Fakes
$script:InnerXml = ''
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True (-not $ok) 'MAC unknown: Wake-Tv returns false'
Assert-Equal $script:WolArgs.Count 0 'MAC unknown: no Wake-on-LAN without a MAC'

# --- address lookup order -------------------------------------------------

Reset-Fakes
Set-Content -Path $ConfigPath -Value 'tv_ip = "10.0.0.1"'
Save-TvState -Ip '10.0.0.2' -Mac 'd8:31:34:aa:bb:cc' -Path $StatePath

$r = Resolve-TvConfig -TvIp '10.0.0.3' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-Equal $r.Ip '10.0.0.3' 'lookup: -TvIp wins over config.toml and state file'

$r = Resolve-TvConfig -StatePath $StatePath -ConfigPath $ConfigPath
Assert-Equal $r.Ip '10.0.0.1' 'lookup: config.toml tv_ip next'

$r = Resolve-TvConfig -StatePath $StatePath -ConfigPath (Join-Path $tmp 'missing.toml')
Assert-Equal $r.Ip '10.0.0.2' 'lookup: state file last'

$r = Resolve-TvConfig -TvMac 'ff:ee:dd:cc:bb:aa' -StatePath $StatePath -ConfigPath (Join-Path $tmp 'missing.toml')
Assert-Equal $r.Mac 'ff:ee:dd:cc:bb:aa' 'lookup: -TvMac wins'

$r = Resolve-TvConfig -StatePath $StatePath -ConfigPath (Join-Path $tmp 'missing.toml')
Assert-Equal $r.Mac 'd8:31:34:aa:bb:cc' 'lookup: mac from state file'

# --- MAC field (devices.ts macFrom) ---------------------------------------

Assert-Equal (Get-TvMac ([xml]'<device-info><network-type>wifi</network-type><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac></device-info>')) 'd8:31:34:aa:bb:cc' 'mac: wifi-mac when network-type is wifi'
Assert-Equal (Get-TvMac ([xml]'<device-info><network-type>ethernet</network-type><ethernet-mac>00-11-22-33-44-55</ethernet-mac><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac></device-info>')) '00:11:22:33:44:55' 'mac: ethernet-mac when network-type is ethernet'
Assert-Equal (Get-TvMac ([xml]'<device-info><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac></device-info>')) 'd8:31:34:aa:bb:cc' 'mac: falls back to wifi-mac'
Assert-Equal (Get-TvMac ([xml]'<device-info><wifi-mac>garbage</wifi-mac></device-info>')) '' 'mac: invalid MAC rejected'

if ($script:Failures.Count -gt 0) {
  Write-Host "FAILED: $($script:Failures.Count) assertion(s)." -ForegroundColor Red
  exit 1
}
Write-Host 'All assertions passed.' -ForegroundColor Green
exit 0
