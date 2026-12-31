<#
.SYNOPSIS
  Wakes the owner's Roku TV from this PC and reports whether it is on.

.DESCRIPTION
  Mirrors the Android app's wake path (frontend/src/lib/tv.ts `wake()` and
  frontend/src/lib/wol.ts). When the TV answers on port 8060 it is only in
  standby, so the script sends the PowerOn keypress; when it does not answer it
  sends a Wake-on-LAN magic packet, polls for up to 15 s for the TV to come back
  on the network, then sends PowerOn. Finally it checks the TV reports
  `power-mode` PowerOn. A TV already on is left alone.

  The address is resolved from -TvIp, then `tv_ip` in the repo's config.toml,
  then %LOCALAPPDATA%/tvhub/tv.json. Whenever the TV answers, its ip and mac
  (from device-info) are saved there, so a machine without a config.toml can
  still wake the TV once it has been on once. With no MAC on record the TV must
  be turned on once first.

  Exits 0 when the TV is on, non-zero with a message when it is not.

.EXAMPLE
  pwsh frontend/scripts/wake-tv.ps1
.EXAMPLE
  pwsh frontend/scripts/wake-tv.ps1 -TvIp 10.0.0.9 -TvMac d8:31:34:aa:bb:cc
#>
[CmdletBinding()]
param(
  [string]$TvIp,
  [string]$TvMac
)
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'emulator-tv.ps1')

function Get-TvStatePath { Join-Path $env:LOCALAPPDATA 'tvhub/tv.json' }

function Read-TvState {
  param([string]$Path = (Get-TvStatePath))
  if (-not (Test-Path $Path)) { return $null }
  try { return Get-Content $Path -Raw | ConvertFrom-Json }
  catch { return $null }
}

# Saves the TV's ip and, when known, its mac. A probe that reports no MAC keeps
# the last one on record rather than wiping it.
function Save-TvState {
  param([string]$Ip, [string]$Mac, [string]$Path = (Get-TvStatePath))
  $existing = Read-TvState -Path $Path
  $mac = if ($Mac) { $Mac } elseif ($existing.mac) { $existing.mac } else { $null }
  $dir = Split-Path $Path -Parent
  if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
  $state = [ordered]@{ ip = $Ip }
  if ($mac) { $state.mac = $mac }
  $state | ConvertTo-Json | Set-Content -Path $Path
}

# The MAC of the interface the TV is using, read the way devices.ts `macFrom` does.
function Get-TvMac {
  param([System.Xml.XmlDocument]$Info)
  $d = $Info.'device-info'
  $netType = [string]$d.'network-type'
  $active = if ($netType -eq 'ethernet') { [string]$d.'ethernet-mac' } else { [string]$d.'wifi-mac' }
  $mac = ConvertTo-Mac $active
  if (-not $mac) { $mac = ConvertTo-Mac ([string]$d.'wifi-mac') }
  if (-not $mac) { $mac = ConvertTo-Mac ([string]$d.'ethernet-mac') }
  return $mac
}

function ConvertTo-Mac {
  param([string]$Raw)
  if (-not $Raw) { return $null }
  $m = [regex]::Match($Raw.Trim(), '^([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})$', 'IgnoreCase')
  if (-not $m.Success) { return $null }
  $parts = 1..6 | ForEach-Object { $m.Groups[$_].Value }
  return ($parts -join ':').ToLower()
}

function Send-PowerOn {
  param([string]$Ip)
  Invoke-WebRequest "http://${Ip}:8060/keypress/PowerOn" -Method Post -TimeoutSec 3 | Out-Null
}

# The Wake-on-LAN magic packet: six 0xFF bytes then the MAC sixteen times
# (wol.ts `magicPacket`). $Mac must be six colon-separated hex octets.
function Get-MagicPacket {
  param([string]$Mac)
  $bytes = @($Mac -split ':') | ForEach-Object { [Convert]::ToByte($_, 16) }
  $packet = New-Object 'System.Byte[]' 102
  for ($i = 0; $i -lt 6; $i++) { $packet[$i] = 0xFF }
  for ($i = 0; $i -lt 16; $i++) { [Array]::Copy($bytes, 0, $packet, 6 + ($i * 6), 6) }
  return $packet
}

# Sends the magic packet to the subnet broadcast, 255.255.255.255 and the TV
# itself (wol.ts `wakeTargets`), three rounds apart as UDP is lossy (wol.ts `sendWake`).
function Send-Wol {
  param([string]$Mac, [string]$Ip)
  $packet = Get-MagicPacket $Mac
  $prefix = (($Ip -split '\.')[0..2] -join '.')
  $targets = @("$prefix.255", '255.255.255.255', $Ip)
  $udp = [Net.Sockets.UdpClient]::new()
  try {
    $udp.EnableBroadcast = $true
    for ($round = 0; $round -lt 3; $round++) {
      if ($round -gt 0) { Start-Sleep -Milliseconds 300 }
      foreach ($target in $targets) { [void]$udp.Send($packet, 102, $target, 9) }
    }
  } finally { $udp.Dispose() }
}

# TV address order: the -TvIp/-TvMac options, then config.toml, then the saved
# state file.
function Resolve-TvConfig {
  param(
    [string]$TvIp,
    [string]$TvMac,
    [string]$StatePath,
    [string]$ConfigPath = (Join-Path $PSScriptRoot '../../config.toml')
  )
  $state = Read-TvState -Path $StatePath
  $ip = $TvIp
  if (-not $ip -and (Test-Path $ConfigPath)) {
    if ((Get-Content $ConfigPath -Raw) -match '(?m)^\s*tv_ip\s*=\s*"([^"]+)"') { $ip = $Matches[1] }
  }
  if (-not $ip) { $ip = $state.ip }
  $mac = $TvMac
  if (-not $mac) { $mac = $state.mac }
  [pscustomobject]@{ Ip = $ip; Mac = $mac }
}

function Wake-Tv {
  param(
    [string]$TvIp,
    [string]$TvMac,
    [string]$StatePath = (Get-TvStatePath),
    [string]$ConfigPath = (Join-Path $PSScriptRoot '../../config.toml')
  )

  # A user-supplied MAC arrives in any accepted form; normalize it and reject
  # anything that is not a MAC.
  $mac = $TvMac
  if ($mac) {
    $mac = ConvertTo-Mac $mac
    if (-not $mac) {
      Write-Host "Invalid -TvMac '$TvMac': expected six hex octets (e.g. d8:31:34:aa:bb:cc)." -ForegroundColor Red
      return $false
    }
  }

  $cfg = Resolve-TvConfig -TvIp $TvIp -TvMac $mac -StatePath $StatePath -ConfigPath $ConfigPath
  if (-not $cfg.Ip) {
    Write-Host 'No TV IP: pass -TvIp, set tv_ip in config.toml, or turn the TV on once so its address is saved.' -ForegroundColor Red
    return $false
  }

  try {
    $info = Test-TvConnection $cfg.Ip
    if ($info) {
      Save-TvState -Ip $cfg.Ip -Mac (Get-TvMac $info) -Path $StatePath
      if (-not (Test-TvOn $info)) {
        Write-Host "    TV in standby ($(Get-TvPowerMode $info)): turning it on" -ForegroundColor Yellow
        Send-PowerOn $cfg.Ip
      }
    } else {
      if (-not $cfg.Mac) {
        Write-Host 'No MAC address for the TV: run the script once while the TV is on so its address can be saved, then retry.' -ForegroundColor Red
        return $false
      }
      Write-Host "    TV unreachable at $($cfg.Ip): sending Wake-on-LAN" -ForegroundColor Yellow
      Send-Wol -Mac $cfg.Mac -Ip $cfg.Ip
      $deadline = (Get-Date).AddSeconds(15)
      $info = $null
      while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 1000
        $info = Test-TvConnection $cfg.Ip
        if ($info) { break }
      }
      if (-not $info) {
        Write-Host "The TV did not wake up at $($cfg.Ip)." -ForegroundColor Red
        return $false
      }
      Save-TvState -Ip $cfg.Ip -Mac (Get-TvMac $info) -Path $StatePath
      Send-PowerOn $cfg.Ip
    }

    # Check the TV reports it is on. Poll up to 10 s for an answer that says
    # PowerOn: a real TV can take a few seconds to change power-mode, or briefly
    # stop answering. Success requires an answer, never a silent one.
    $deadline = (Get-Date).AddSeconds(10)
    $on = $false
    while ((Get-Date) -lt $deadline) {
      $info = Test-TvConnection $cfg.Ip
      if ($info) {
        Save-TvState -Ip $cfg.Ip -Mac (Get-TvMac $info) -Path $StatePath
        if (Test-TvOn $info) { $on = $true; break }
      }
      Start-Sleep -Milliseconds 1000
    }
    if (-not $on) {
      Write-Host "The TV did not report it is on at $($cfg.Ip) within 10 s." -ForegroundColor Red
      return $false
    }
    Write-Host "TV is on at $($cfg.Ip)." -ForegroundColor Green
    return $true
  } catch {
    Write-Host "Waking the TV failed: $_" -ForegroundColor Red
    return $false
  }
}

# Run only when invoked as a script, not when dot-sourced by emulator-tv or a test.
if ($MyInvocation.InvocationName -ne '.') {
  if (Wake-Tv -TvIp $TvIp -TvMac $TvMac) { exit 0 }
  exit 1
}
