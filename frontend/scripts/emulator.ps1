<#
.SYNOPSIS
  Runs the latest released tvhub APK in an Android emulator, connected to the cloud backend and the TV.

.DESCRIPTION
  1. Downloads tvhub.apk from the newest android-v* GitHub release (cached per tag).
  2. Starts the AVD unless an emulator is already running, and waits for boot.
  3. Installs the APK over any previous copy and launches it.
  4. Writes the app's settings (server URL, app token, TV) straight into its
     localStorage over the WebView DevTools protocol, then checks the backend
     answers with that token and the app reports the TV connected.

  The TV is woken first when it is off or in standby (see wake-tv.ps1). If it
  still does not answer after that, the script warns and skips only that TV
  check: it still installs the APK, injects the settings and checks the backend,
  which still fails the run when it does not answer. The app still gets the TV
  IP so it connects once the TV is on.

  Step 4 needs a userdebug system image (Google APIs, not Google Play): those
  expose DevTools for every WebView, release builds included.

  The TV is set from tv_ip in the repo's config.toml (or -TvIp): mDNS discovery
  does not cross the emulator's NAT. The app token comes from $env:TVHUB_API_TOKEN,
  else from the `app-token` secret via gcloud; it is never printed.

.EXAMPLE
  pwsh frontend/scripts/emulator.ps1
.EXAMPLE
  pwsh frontend/scripts/emulator.ps1 -KeepToken   # leave the token already saved in the app
.EXAMPLE
  pwsh frontend/scripts/emulator.ps1 -Apk frontend/android/app/build/outputs/apk/debug/app-debug.apk
  # a local build instead of the release; switching between debug and release signatures reinstalls the app
#>
[CmdletBinding()]
param(
  [string]$Avd = 'tvhub_test',
  [switch]$KeepToken,
  [string]$ServerUrl = 'https://tvhub-452280614389.northamerica-northeast1.run.app',
  [string]$GcpProject = '452280614389',
  [string]$TvIp,
  [string]$Repo = 'MatthieuGagne/tvhub',
  [string]$Apk
)
$ErrorActionPreference = 'Stop'
$Package = 'ca.matthieugagne.tvhub'
$SettingsKey = 'tvhub.settings'

$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } elseif ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { Join-Path $env:LOCALAPPDATA 'Android/Sdk' }
$adbExe = (Get-Command adb -ErrorAction SilentlyContinue)?.Source ?? (Join-Path $sdk 'platform-tools/adb.exe')
$emulatorExe = Join-Path $sdk 'emulator/emulator.exe'
$script:Serial = $null

function Adb { & $adbExe -s $script:Serial @args }
function Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

function Wait-Until([scriptblock]$test, [int]$seconds, [string]$what) {
  $deadline = (Get-Date).AddSeconds($seconds)
  while ((Get-Date) -lt $deadline) {
    $r = & $test
    if ($r) { return $r }
    Start-Sleep -Milliseconds 500
  }
  throw "Timed out after ${seconds}s waiting for $what."
}

# --- WebView DevTools (CDP) -----------------------------------------------

function Connect-WebView {
  $appPid = Wait-Until { Adb shell pidof $Package } 20 'the app process'
  $socket = "webview_devtools_remote_$appPid"
  Wait-Until { (Adb shell cat /proc/net/unix) -match $socket } 20 'the WebView DevTools socket' | Out-Null
  $port = [int](Adb forward tcp:0 "localabstract:$socket")
  $page = Wait-Until { (Invoke-RestMethod "http://127.0.0.1:$port/json") | Where-Object type -eq 'page' | Select-Object -First 1 } 20 'the app page'
  $ws = [Net.WebSockets.ClientWebSocket]::new()
  $ws.ConnectAsync([uri]$page.webSocketDebuggerUrl, [Threading.CancellationToken]::None).Wait()
  [pscustomobject]@{ Ws = $ws; Port = $port; NextId = 0 }
}

# Evaluates $expression in the page (promises awaited) and returns its JSON value.
function Invoke-Js($cdp, [string]$expression) {
  $id = ++$cdp.NextId
  $msg = @{ id = $id; method = 'Runtime.evaluate'; params = @{ expression = $expression; awaitPromise = $true; returnByValue = $true } } | ConvertTo-Json -Compress -Depth 5
  $none = [Threading.CancellationToken]::None
  $cdp.Ws.SendAsync([ArraySegment[byte]][Text.Encoding]::UTF8.GetBytes($msg), 'Text', $true, $none).Wait()
  $buf = [byte[]]::new(65536)
  while ($true) {
    $text = [Text.StringBuilder]::new()
    do {
      $r = $cdp.Ws.ReceiveAsync([ArraySegment[byte]]$buf, $none).GetAwaiter().GetResult()
      [void]$text.Append([Text.Encoding]::UTF8.GetString($buf, 0, $r.Count))
    } while (-not $r.EndOfMessage)
    $reply = $text.ToString() | ConvertFrom-Json
    if ($reply.id -ne $id) { continue }
    if ($reply.result.exceptionDetails) { throw "JS error: $($reply.result.exceptionDetails.exception.description)" }
    return $reply.result.result.value
  }
}

function Disconnect-WebView($cdp) {
  $cdp.Ws.Dispose()
  Adb forward --remove "tcp:$($cdp.Port)" | Out-Null
}

# --- 1. Latest release ----------------------------------------------------

if ($Apk) {
  if (-not (Test-Path $Apk)) { throw "No APK at $Apk." }
  $apk = (Resolve-Path $Apk).Path
  $tag = 'local build'
} else {
  Step 'Finding the latest Android release'
  $tag = gh release list -R $Repo --limit 50 --json tagName,publishedAt `
    --jq '[.[] | select(.tagName | startswith("android-v"))] | sort_by(.publishedAt) | last | .tagName'
  if (-not $tag) { throw "No android-v* release found in $Repo." }
  $apkDir = Join-Path ([IO.Path]::GetTempPath()) "tvhub-apk/$tag"
  $apk = Join-Path $apkDir 'tvhub.apk'
  if (Test-Path $apk) {
    Write-Host "    $tag (cached)"
  } else {
    New-Item -ItemType Directory -Force $apkDir | Out-Null
    gh release download $tag -R $Repo -p tvhub.apk -D $apkDir --clobber
    if ($LASTEXITCODE) { throw "Download of $tag failed." }
    Write-Host "    $tag"
  }
}

# --- 2. Settings to inject ------------------------------------------------

if (-not $TvIp) {
  $config = Join-Path $PSScriptRoot '../../config.toml'
  if ((Test-Path $config) -and ((Get-Content $config -Raw) -match '(?m)^\s*tv_ip\s*=\s*"([^"]+)"')) { $TvIp = $Matches[1] }
  else { throw 'No TV IP: pass -TvIp or set tv_ip in config.toml.' }
}
. (Join-Path $PSScriptRoot 'emulator-tv.ps1')
Step "Checking the TV at $TvIp"
# Wake the TV if it is off or in standby; a TV already on is left alone. This
# also saves its MAC so a later run can wake it from a cold start.
& pwsh -NoProfile -File (Join-Path $PSScriptRoot 'wake-tv.ps1') -TvIp $TvIp
$info = Test-TvConnection $TvIp
$tvUnreachable = $false
if ($info -and (Test-TvOn $info)) {
  $tvName = Get-TvName $info $TvIp
  Write-Host "    $tvName"
} else {
  $tvUnreachable = $true
  $tvName = $TvIp
  Write-Host "    tv unreachable at $TvIp (off, or wrong address: check tv_ip in config.toml or -TvIp if the TV is on)" -ForegroundColor Yellow
}

$patch = [ordered]@{ baseUrl = $ServerUrl.TrimEnd('/'); tvIp = $TvIp; tvName = $tvName }
if (-not $KeepToken) {
  $token = $env:TVHUB_API_TOKEN
  if (-not $token) {
    Step 'Reading app-token from Secret Manager'
    $token = gcloud secrets versions access latest --secret=app-token --project=$GcpProject 2>$null
    if ($LASTEXITCODE -or -not $token) { throw 'gcloud could not read app-token. Run `gcloud auth login`, or set $env:TVHUB_API_TOKEN.' }
  }
  $patch.token = "$token".Trim()
  $token = $null
}

# --- 3. Emulator ----------------------------------------------------------

function Get-EmulatorSerial { (& $adbExe devices) -match '^emulator-\d+\s+device$' | ForEach-Object { ($_ -split '\s+')[0] } | Select-Object -First 1 }

$script:Serial = Get-EmulatorSerial
if ($script:Serial) {
  Step "Using running emulator $script:Serial"
} else {
  Step "Starting AVD $Avd"
  if (-not ((& $emulatorExe -list-avds) -contains $Avd)) { throw "AVD '$Avd' not found. Available: $((& $emulatorExe -list-avds) -join ', ')" }
  Start-Process -FilePath $emulatorExe -ArgumentList '-avd', $Avd, '-no-boot-anim'
  $script:Serial = Wait-Until { Get-EmulatorSerial } 120 'the emulator to appear in adb'
}
Wait-Until { (Adb shell getprop sys.boot_completed 2>$null) -eq '1' } 240 'Android to finish booting' | Out-Null
if ((Adb shell getprop ro.build.type) -ne 'userdebug') { throw "$Avd is not a userdebug image (use Google APIs, not Google Play): its WebView hides DevTools." }

# --- 4. Install, launch, inject -------------------------------------------

Step 'Installing'
$out = Adb install -r $apk 2>&1
if ($LASTEXITCODE -and "$out" -match 'INSTALL_FAILED_(UPDATE_INCOMPATIBLE|VERSION_DOWNGRADE)') {
  # Debug and release builds differ in signing key and version code: Android only accepts a fresh install.
  if ($KeepToken) { throw 'The installed app must be reinstalled, which loses its token: rerun without -KeepToken.' }
  Write-Host "    the installed app can't be updated by this APK ($($Matches[1])): reinstalling (app data is reset)"
  Adb uninstall $Package | Out-Null
  $out = Adb install $apk 2>&1
}
if ($LASTEXITCODE) { throw "adb install failed: $out" }
Adb shell am start -S -n "$Package/.MainActivity" | Out-Null

Step 'Writing settings into the app'
$cdp = Connect-WebView
try {
  Wait-Until { Invoke-Js $cdp "document.readyState === 'complete'" } 20 'the page to load' | Out-Null
  $patchJson = $patch | ConvertTo-Json -Compress
  $patch = $null
  Invoke-Js $cdp "(() => { const k = '$SettingsKey'; localStorage.setItem(k, JSON.stringify({ ...JSON.parse(localStorage.getItem(k) || '{}'), ...$patchJson })); })()" | Out-Null
  $patchJson = $null
  Invoke-Js $cdp 'location.reload()' | Out-Null
  Start-Sleep -Seconds 1
  Wait-Until { try { Invoke-Js $cdp "document.readyState === 'complete'" } catch { $false } } 20 'the app to reload' | Out-Null

  Step 'Checking connections'
  $status = Invoke-Js $cdp @"
(async () => {
  const s = JSON.parse(localStorage.getItem('$SettingsKey') || '{}');
  if (!s.token) return 'no token saved';
  const r = await fetch(s.baseUrl + '/api/health', { headers: { authorization: 'Bearer ' + s.token } });
  return r.status;
})()
"@
  if ($status -ne 200) { throw "Backend check failed: $status" }
  Write-Host "    backend: $ServerUrl answers with the saved token"
  if ($tvUnreachable) {
    Write-Host "    tv: unreachable ($TvIp)" -ForegroundColor Yellow
  } else {
    $tv = Wait-Until {
      $t = Invoke-Js $cdp "(document.body.innerText.match(/TV connected|TV unreachable|TV control disabled|No TV selected/) || [''])[0]"
      if ($t -and $t -ne 'TV unreachable') { $t }
    } 20 'the app to report the TV connected'
    if ($tv -ne 'TV connected') { throw "TV status in the app: $tv" }
    Write-Host "    tv: $tvName ($TvIp) connected"
  }
} finally {
  Disconnect-WebView $cdp
}
if ($tvUnreachable) { Step "Ready: $tag on $script:Serial (TV unreachable at $TvIp)" }
else { Step "Ready: $tag on $script:Serial" }
