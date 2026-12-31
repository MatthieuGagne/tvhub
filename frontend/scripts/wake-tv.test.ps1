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

# The real Send-Wol, captured before the fake below shadows it, so its send
# loop can be exercised with a faked Send-WolDatagram.
$realSendWol = ${function:Send-Wol}

# --- fakes ----------------------------------------------------------------

# The TV's behaviour. $script:Answer is a scriptblock called with the 1-based
# probe number and returning the device-info inner XML, or $null for "no answer".
# PowerOn keypresses and WoL sends are recorded so the answer can react to them.
$script:OnXml = '<power-mode>PowerOn</power-mode><network-type>wifi</network-type><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac>'
$script:StandbyXml = '<power-mode>DisplayOff</power-mode><network-type>wifi</network-type><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac>'
$script:PowerOnIps = @()
$script:WolArgs = @()
$script:Datagrams = @()
$script:ProbeCount = 0
$script:Answer = $null
$script:Now = [datetime]'2026-01-01T00:00:00'

function Reset-Fakes {
  $script:PowerOnIps = @()
  $script:WolArgs = @()
  $script:Datagrams = @()
  $script:ProbeCount = 0
  $script:Answer = $null
  $script:Now = [datetime]'2026-01-01T00:00:00'
  if (Test-Path $StatePath) { Remove-Item $StatePath }
  if (Test-Path $ConfigPath) { Remove-Item $ConfigPath }
}

function Invoke-WebRequest {
  param($Uri, [string]$Method = 'Get', $TimeoutSec)
  if ($Method -eq 'Post' -and $Uri -match '/keypress/PowerOn$') { $script:PowerOnIps += $Uri; return }
  if ($Uri -match '/query/device-info') {
    $script:ProbeCount++
    $inner = if ($script:Answer) { & $script:Answer $script:ProbeCount } else { $null }
    if ($inner) { return [pscustomobject]@{ Content = "<device-info>$inner</device-info>" } }
    throw 'no answer'
  }
  throw "unexpected request: $Uri"
}

function Send-Wol {
  param([string]$Mac, [string]$Ip)
  $script:WolArgs += [pscustomobject]@{ Mac = $Mac; Ip = $Ip }
}

function Send-WolDatagram {
  param([byte[]]$Packet, [string]$Target, [int]$Port, [switch]$Broadcast)
  $script:Datagrams += [pscustomobject]@{ Len = $Packet.Length; Target = $Target; Port = $Port; Broadcast = $Broadcast.IsPresent }
}

function Get-Date { return $script:Now }
function Start-Sleep { param([int]$Milliseconds, [int]$Seconds = 0) $script:Now = $script:Now.AddMilliseconds($Milliseconds + ($Seconds * 1000)) }

# --- already on -----------------------------------------------------------

Reset-Fakes
$script:Answer = { param($n) $script:OnXml }
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True $ok 'already on: Wake-Tv returns true'
Assert-Equal $script:PowerOnIps.Count 0 'already on: no PowerOn keypress sent'
Assert-Equal $script:WolArgs.Count 0 'already on: no Wake-on-LAN sent'
$saved = Get-Content $StatePath -Raw | ConvertFrom-Json
Assert-Equal $saved.ip '10.0.0.9' 'already on: ip saved'
Assert-Equal $saved.mac 'd8:31:34:aa:bb:cc' 'already on: mac saved, normalized'

# --- standby (turns on straight after PowerOn) ----------------------------

Reset-Fakes
$script:Answer = { param($n) if ($script:PowerOnIps.Count -gt 0) { $script:OnXml } else { $script:StandbyXml } }
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True $ok 'standby: Wake-Tv returns true'
Assert-Equal $script:PowerOnIps.Count 1 'standby: PowerOn sent once'
Assert-Equal $script:WolArgs.Count 0 'standby: no Wake-on-LAN (network was up)'

# --- needs several polls to report on --------------------------------------

Reset-Fakes
$script:Answer = { param($n) if ($n -lt 4) { $script:StandbyXml } else { $script:OnXml } }
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True $ok 'needs several polls: Wake-Tv returns true'
Assert-True ($script:ProbeCount -ge 4) 'needs several polls: polled more than once'
Assert-Equal $script:PowerOnIps.Count 1 'needs several polls: PowerOn sent once'

# --- drops out briefly, then comes back ------------------------------------

Reset-Fakes
$script:Answer = { param($n) if ($n -eq 1) { $script:StandbyXml } elseif ($n -le 3) { $null } else { $script:OnXml } }
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True $ok 'drops out then recovers: Wake-Tv returns true'
Assert-Equal $script:PowerOnIps.Count 1 'drops out then recovers: PowerOn sent once'

# --- never turns on --------------------------------------------------------

Reset-Fakes
$script:Answer = { param($n) $script:StandbyXml }
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True (-not $ok) 'never turns on: Wake-Tv returns false'
Assert-Equal $script:PowerOnIps.Count 1 'never turns on: PowerOn sent once'

# --- final probe never answers (must not claim success) --------------------

Reset-Fakes
$script:Answer = { param($n) if ($n -eq 1) { $script:StandbyXml } else { $null } }
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True (-not $ok) 'final probe silent: Wake-Tv returns false (no false success)'
Assert-Equal $script:PowerOnIps.Count 1 'final probe silent: PowerOn sent once'

# --- asleep, then answers --------------------------------------------------

Reset-Fakes
Save-TvState -Ip '10.0.0.9' -Mac 'd8:31:34:aa:bb:cc' -Path $StatePath
$script:Answer = {
  param($n)
  if ($script:WolArgs.Count -eq 0) { return $null }
  if ($script:PowerOnIps.Count -eq 0) { return $script:StandbyXml }
  return $script:OnXml
}
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True $ok 'asleep then answers: Wake-Tv returns true'
Assert-Equal $script:WolArgs.Count 1 'asleep: Wake-on-LAN sent once'
Assert-Equal $script:WolArgs[0].Mac 'd8:31:34:aa:bb:cc' 'asleep: WoL uses the saved MAC'
Assert-Equal $script:WolArgs[0].Ip '10.0.0.9' 'asleep: WoL targets the TV IP'
Assert-Equal $script:PowerOnIps.Count 1 'asleep: PowerOn sent once it answered'

# --- never answers ---------------------------------------------------------

Reset-Fakes
Save-TvState -Ip '10.0.0.9' -Mac 'd8:31:34:aa:bb:cc' -Path $StatePath
$script:Answer = { param($n) $null }
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True (-not $ok) 'never answers: Wake-Tv returns false'
Assert-Equal $script:WolArgs.Count 1 'never answers: WoL still sent'
Assert-Equal $script:PowerOnIps.Count 0 'never answers: no PowerOn'

# --- MAC unknown -----------------------------------------------------------

Reset-Fakes
$script:Answer = { param($n) $null }
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True (-not $ok) 'MAC unknown: Wake-Tv returns false'
Assert-Equal $script:WolArgs.Count 0 'MAC unknown: no Wake-on-LAN without a MAC'

# --- -TvMac normalized and validated ---------------------------------------

Reset-Fakes
$script:Answer = { param($n) $null }
$ok = Wake-Tv -TvIp '10.0.0.9' -TvMac 'D8-31-34-AA-BB-CC' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-Equal $script:WolArgs.Count 1 '-TvMac normalized: WoL sent once'
Assert-Equal $script:WolArgs[0].Mac 'd8:31:34:aa:bb:cc' '-TvMac normalized: MAC passed to WoL in colon form'

Reset-Fakes
$script:Answer = { param($n) $null }
$ok = Wake-Tv -TvIp '10.0.0.9' -TvMac 'not-a-mac' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True (-not $ok) 'invalid -TvMac: Wake-Tv returns false'
Assert-Equal $script:WolArgs.Count 0 'invalid -TvMac: no Wake-on-LAN sent'

# --- address lookup order --------------------------------------------------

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

$r = Resolve-TvConfig -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath (Join-Path $tmp 'missing.toml')
Assert-True ($null -eq $r.Mac) 'lookup: saved MAC not reused when the resolved IP differs'

# --- a saved MAC belongs to the IP it was saved with -----------------------

Reset-Fakes
Save-TvState -Ip '10.0.0.2' -Mac 'd8:31:34:aa:bb:cc' -Path $StatePath
Save-TvState -Ip '10.0.0.2' -Path $StatePath   # no new MAC reported
$s = Get-Content $StatePath -Raw | ConvertFrom-Json
Assert-Equal $s.mac 'd8:31:34:aa:bb:cc' 'save: old MAC kept when the IP is unchanged'

Reset-Fakes
Save-TvState -Ip '10.0.0.2' -Mac 'd8:31:34:aa:bb:cc' -Path $StatePath
Save-TvState -Ip '10.0.0.9' -Path $StatePath   # IP changed, no new MAC
$s = Get-Content $StatePath -Raw | ConvertFrom-Json
Assert-True ($null -eq $s.mac) 'save: old MAC dropped when the IP changes'
Assert-Equal $s.ip '10.0.0.9' 'save: new IP saved'

Reset-Fakes
Save-TvState -Ip '10.0.0.2' -Mac 'd8:31:34:aa:bb:cc' -Path $StatePath
$script:Answer = { param($n) $null }
$ok = Wake-Tv -TvIp '10.0.0.9' -StatePath $StatePath -ConfigPath $ConfigPath
Assert-True (-not $ok) 'IP changed: Wake-Tv fails when the TV is off and no MAC is saved for this IP'
Assert-Equal $script:WolArgs.Count 0 'IP changed: no Wake-on-LAN (the saved MAC is for another IP)'

# --- MAC field (devices.ts macFrom) ----------------------------------------

Assert-Equal (Get-TvMac ([xml]'<device-info><network-type>wifi</network-type><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac></device-info>')) 'd8:31:34:aa:bb:cc' 'mac: wifi-mac when network-type is wifi'
Assert-Equal (Get-TvMac ([xml]'<device-info><network-type>ethernet</network-type><ethernet-mac>00-11-22-33-44-55</ethernet-mac><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac></device-info>')) '00:11:22:33:44:55' 'mac: ethernet-mac when network-type is ethernet'
Assert-Equal (Get-TvMac ([xml]'<device-info><wifi-mac>D8:31:34:AA:BB:CC</wifi-mac></device-info>')) 'd8:31:34:aa:bb:cc' 'mac: falls back to wifi-mac'
Assert-True ($null -eq (Get-TvMac ([xml]'<device-info><wifi-mac>garbage</wifi-mac></device-info>'))) 'mac: invalid MAC rejected'

# --- magic packet (wol.ts magicPacket) -------------------------------------

$pkt = Get-MagicPacket 'd8:31:34:aa:bb:cc'
Assert-Equal $pkt.Length 102 'packet: 102 bytes'
$prefixOk = $true
for ($i = 0; $i -lt 6; $i++) { if ($pkt[$i] -ne 0xFF) { $prefixOk = $false } }
Assert-True $prefixOk 'packet: first six bytes are 0xFF'
$macBytes = @(0xD8, 0x31, 0x34, 0xAA, 0xBB, 0xCC)
$bodyOk = $true
for ($i = 0; $i -lt 16; $i++) {
  for ($j = 0; $j -lt 6; $j++) { if ($pkt[6 + ($i * 6) + $j] -ne $macBytes[$j]) { $bodyOk = $false } }
}
Assert-True $bodyOk 'packet: MAC repeated 16 times'

# --- ADR 0007: the app owns the WoL rule; this script's copy must agree -----

$wolTs = Get-Content (Join-Path $PSScriptRoot '../src/lib/wol.ts') -Raw
Assert-Equal ([regex]::Match($wolTs, 'WOL_PORT\s*=\s*(\d+)').Groups[1].Value) "$WolPort" 'wol.ts agrees: UDP port'
Assert-Equal ([regex]::Match($wolTs, 'REPEATS\s*=\s*(\d+)').Groups[1].Value) "$WolRounds" 'wol.ts agrees: round count'
Assert-Equal ([regex]::Match($wolTs, 'REPEAT_GAP_MS\s*=\s*(\d+)').Groups[1].Value) "$WolRoundGapMs" 'wol.ts agrees: gap in ms'
Assert-Equal ((Get-WolTargets '10.0.0.9') -join '|') '10.0.0.255|255.255.255.255|10.0.0.9' 'wol.ts agrees: subnet broadcast, global broadcast, unicast'
$wakeTargets = [regex]::Match($wolTs, 'export function wakeTargets[\s\S]*?\n\}').Value
Assert-True ($wakeTargets.Contains('255.255.255.255')) 'wol.ts wakeTargets still sends the global broadcast'
Assert-True ($wakeTargets.Contains('.255')) 'wol.ts wakeTargets still sends the subnet broadcast'

# The app owns MAC selection too (devices.ts macFrom); Get-TvMac copies it.
$devicesTs = Get-Content (Join-Path $PSScriptRoot '../src/lib/devices.ts') -Raw
$macFrom = [regex]::Match($devicesTs, 'export function macFrom[\s\S]*?\n\}').Value
Assert-True ($macFrom.Contains("'network-type'") -and $macFrom.Contains("'ethernet'") -and $macFrom.Contains("'ethernet-mac'") -and $macFrom.Contains("'wifi-mac'")) 'devices.ts macFrom still picks ethernet-mac vs wifi-mac by network-type'

# --- Send-Wol sends the packet to each target, each round (wol.ts sendWake) --

Reset-Fakes
& $realSendWol -Mac 'd8:31:34:aa:bb:cc' -Ip '10.0.0.9'
Assert-Equal $script:Datagrams.Count 9 'send: three rounds x three targets = nine datagrams'
$portsOk = $true; $broadcastOk = $true; $lenOk = $true
foreach ($d in $script:Datagrams) {
  if ($d.Port -ne 9) { $portsOk = $false }
  if (-not $d.Broadcast) { $broadcastOk = $false }
  if ($d.Len -ne 102) { $lenOk = $false }
}
Assert-True $portsOk 'send: every datagram is on port 9'
Assert-True $broadcastOk 'send: broadcast enabled on every datagram'
Assert-True $lenOk 'send: every datagram is the 102-byte packet'
$expectedTargets = @('10.0.0.255', '255.255.255.255', '10.0.0.9')
$targetsOk = $true
for ($round = 0; $round -lt 3; $round++) {
  for ($i = 0; $i -lt 3; $i++) {
    if ($script:Datagrams[$round * 3 + $i].Target -ne $expectedTargets[$i]) { $targetsOk = $false }
  }
}
Assert-True $targetsOk 'send: each round targets subnet broadcast, global broadcast, then the TV'

if ($script:Failures.Count -gt 0) {
  Write-Host "FAILED: $($script:Failures.Count) assertion(s)." -ForegroundColor Red
  exit 1
}
Write-Host 'All assertions passed.' -ForegroundColor Green
exit 0
