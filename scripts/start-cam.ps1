param(
    [string]$CameraId = "0",
    [string]$Size = "1920x1080",
    [int]$Fps = 30,
    [string]$BitRate = "6M",
    [string]$AeMode = "off",
    [long]$ExposureNs = 20000000,
    [int]$Iso = 200,
    [switch]$AeLock,
    [Nullable[int]]$AeComp = $null,
    [int]$FpsLock = 30,
    [string]$WindowTitle = "Phone-Cam",
    [switch]$HighSpeed,
    [switch]$Borderless,
    [ValidateSet("none", "mic", "output")]
    [string]$Audio = "none",
    [string]$Serial = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

$serverCandidates = @(
    (Join-Path $root "scrcpy-server-custom"),
    (Join-Path $root "dist\scrcpy-plus\_internal\bin\scrcpy-server-custom"),
    "D:\Tools\scrcpy-custom\scrcpy-server-custom"
)
$serverPath = $serverCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $serverPath) {
    throw "Custom scrcpy-server not found."
}

$adbArgs = @()
if (-not [string]::IsNullOrWhiteSpace($Serial)) {
    $adbArgs += @("-s", $Serial)
}

function Set-CamProp([string]$Key, [string]$Value) {
    & adb @adbArgs shell setprop $Key $Value | Out-Null
}

Set-CamProp "debug.scrcpy.fps_lock" $(if ($FpsLock -gt 0) { "$FpsLock" } else { '""' })
Set-CamProp "debug.scrcpy.ae_mode" $(if (-not [string]::IsNullOrWhiteSpace($AeMode)) { $AeMode } else { '""' })
Set-CamProp "debug.scrcpy.exposure_ns" $(if ($ExposureNs -gt 0) { "$ExposureNs" } else { '""' })
Set-CamProp "debug.scrcpy.iso" $(if ($Iso -gt 0) { "$Iso" } else { '""' })
Set-CamProp "debug.scrcpy.ae_lock" $(if ($AeLock) { "1" } else { '""' })
Set-CamProp "debug.scrcpy.ae_comp" $(if ($null -ne $AeComp) { "$AeComp" } else { '""' })

$env:SCRCPY_SERVER_PATH = $serverPath

$scrcpyArgs = @()
if (-not [string]::IsNullOrWhiteSpace($Serial)) {
    $scrcpyArgs += @("-s", $Serial)
}
$scrcpyArgs += @(
    "--video-source=camera",
    "--camera-id=$CameraId",
    "--camera-size=$Size",
    "--camera-fps=$Fps",
    "--video-bit-rate=$BitRate",
    "--window-title=$WindowTitle",
    "--print-fps"
)
if ($HighSpeed) { $scrcpyArgs += "--camera-high-speed" }
if ($Borderless) { $scrcpyArgs += "--window-borderless" }
switch ($Audio) {
    "mic"    { $scrcpyArgs += "--audio-source=mic" }
    "output" { $scrcpyArgs += "--audio-source=output" }
    default  { $scrcpyArgs += "--no-audio" }
}

Write-Host "Using server: $serverPath" -ForegroundColor Cyan
Write-Host ("Running: scrcpy " + ($scrcpyArgs -join " ")) -ForegroundColor Green
& scrcpy @scrcpyArgs
