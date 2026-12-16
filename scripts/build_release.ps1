param(
    [string]$Version = "v1.4.0",
    [string]$ScrcpyToolsDir = "C:\ProgramData\chocolatey\lib\scrcpy\tools",
    [string]$CustomServerPath = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($CustomServerPath)) {
    $CustomServerPath = Join-Path $root "scrcpy-server-custom"
}
$py = Join-Path $root ".build-venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    throw "Build venv not found at $py"
}

$binStage = Join-Path $root "bin"
New-Item -ItemType Directory -Force -Path $binStage | Out-Null

$requiredBins = @(
    "adb.exe",
    "AdbWinApi.dll",
    "AdbWinUsbApi.dll",
    "avcodec-61.dll",
    "avformat-61.dll",
    "avutil-59.dll",
    "libusb-1.0.dll",
    "scrcpy.exe",
    "SDL2.dll",
    "swresample-5.dll"
)
foreach ($f in $requiredBins) {
    $src = Join-Path $ScrcpyToolsDir $f
    if (-not (Test-Path $src)) { throw "Missing required binary: $src" }
    Copy-Item $src (Join-Path $binStage $f) -Force
}
if (-not (Test-Path $CustomServerPath)) { throw "Missing custom server: $CustomServerPath" }
Copy-Item $CustomServerPath (Join-Path $binStage "scrcpy-server-custom") -Force

$distDir = Join-Path $root "dist"
$workDir = Join-Path $root "build"
Remove-Item (Join-Path $distDir "scrcpy-plus") -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item $workDir -Recurse -Force -ErrorAction SilentlyContinue

& $py -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --noconsole `
    --name "scrcpy-plus" `
    --icon (Join-Path $root "app\ui\icon.ico") `
    --add-data "$(Join-Path $root 'app\ui');ui" `
    --add-data "${binStage};bin" `
    --paths (Join-Path $root "app") `
    --hidden-import scrcpy_bridge `
    --collect-all webview `
    --collect-all pythonnet `
    --collect-all clr_loader `
    --distpath $distDir `
    --workpath $workDir `
    --specpath $workDir `
    (Join-Path $root "app\scrcpy_plus.py")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$zipPath = Join-Path $distDir "scrcpy-plus-$Version-win64.zip"
Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $distDir "scrcpy-plus") -DestinationPath $zipPath -CompressionLevel Optimal
Get-Item $zipPath | Select-Object FullName, Length
