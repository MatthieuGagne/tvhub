# TV probe helpers for emulator.ps1. Kept in their own file so they can be
# unit-tested without running the emulator script (which installs the APK,
# reads the token, and drives the emulator and TV).

# Returns the device-info XML document, or $null when nothing answers at
# ${TvIp}:8060. Never throws: an unanswered TV is the caller's warning to give.
function Test-TvConnection {
  param([string]$TvIp)
  try { return [xml](Invoke-WebRequest "http://${TvIp}:8060/query/device-info" -TimeoutSec 3).Content }
  catch { return $null }
}

# Returns the TV's display name from device-info, falling back to the IP when
# the info is missing.
function Get-TvName {
  param([System.Xml.XmlDocument]$Info, [string]$TvIp)
  $d = $Info.'device-info'
  return @($d.'user-device-name', $d.'friendly-device-name', $d.'model-name', $TvIp) | Where-Object { $_ } | Select-Object -First 1
}

# The TV's power-mode from device-info, or '' when the field is absent.
function Get-TvPowerMode {
  param([System.Xml.XmlDocument]$Info)
  return [string]$Info.'device-info'.'power-mode'
}

# True when the TV reports it is on (power-mode PowerOn, or no power-mode field).
function Test-TvOn {
  param([System.Xml.XmlDocument]$Info)
  $mode = Get-TvPowerMode $Info
  return (-not $mode -or $mode -eq 'PowerOn')
}
