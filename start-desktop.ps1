param(
    [switch]$Demo,
    [string]$Model,
    [ValidateSet('optiland', 'zemax')]
    [string]$Engine = 'optiland',
    [string[]]$AgfDir,
    [switch]$WorkflowOnly,
    [switch]$SkipBuild,
    [switch]$SmokeTest,
    [switch]$AllowShell,
    [string]$CaptureDir
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$DesktopDir = Join-Path $Root 'desktop'
$DistIndex = Join-Path $Root 'frontend\dist\index.html'

if (-not $SkipBuild -or -not (Test-Path $DistIndex)) {
    Write-Host '[OptiForge] Building Studio v2 frontend...'
    & npm --prefix (Join-Path $Root 'frontend') run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
}

$ElectronExe = Join-Path $DesktopDir 'node_modules\electron\dist\electron.exe'
if (-not (Test-Path $ElectronExe)) {
    Write-Host '[OptiForge] Installing Electron desktop runtime...'
    & npm --prefix $DesktopDir install -D electron --no-audit --no-fund
    if (-not (Test-Path $ElectronExe)) {
        if (-not $env:ELECTRON_MIRROR) {
            $env:ELECTRON_MIRROR = 'https://npmmirror.com/mirrors/electron/'
        }
        $InstallJs = Join-Path $DesktopDir 'node_modules\electron\install.js'
        if (Test-Path $InstallJs) {
            & node $InstallJs
        }
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $ElectronExe)) { throw 'Electron installation failed.' }
}

$ElectronArgs = @($DesktopDir)
$HasExtra = ($Demo -or $WorkflowOnly -or $Model -or $SmokeTest -or $AllowShell -or $CaptureDir -or ($Engine -ne 'optiland') -or ($AgfDir -and $AgfDir.Count -gt 0))
if ($HasExtra) {
    $ElectronArgs += '--'
    if ($Engine -and $Engine -ne 'optiland') { $ElectronArgs += @('--engine', $Engine) }
    if ($AllowShell) { $ElectronArgs += '--allow-shell' }
    if ($AgfDir) {
        foreach ($d in $AgfDir) {
            if (-not [string]::IsNullOrWhiteSpace($d)) { $ElectronArgs += @('--agf-dir', $d) }
        }
    }
    if ($Demo) { $ElectronArgs += '--demo' }
    if ($WorkflowOnly) { $ElectronArgs += '--workflow-only' }
    if ($Model) { $ElectronArgs += @('--model', $Model) }
    if ($SmokeTest) { $ElectronArgs += '--smoke-test' }
    if ($CaptureDir) { $ElectronArgs += @('--capture-dir', $CaptureDir) }
}

Write-Host '[OptiForge] Launching OptiForge Studio Desktop...'
if ($SmokeTest) {
    $OutLog = Join-Path ([System.IO.Path]::GetTempPath()) ("optiforge-smoke-out-" + [guid]::NewGuid().ToString('N') + ".log")
    $ErrLog = Join-Path ([System.IO.Path]::GetTempPath()) ("optiforge-smoke-err-" + [guid]::NewGuid().ToString('N') + ".log")
    try {
        $proc = Start-Process -FilePath $ElectronExe -ArgumentList $ElectronArgs -WorkingDirectory $DesktopDir -Wait -PassThru -NoNewWindow -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog
        if (Test-Path $OutLog) { Get-Content $OutLog }
        if (Test-Path $ErrLog) {
            $errText = Get-Content $ErrLog -Raw
            if ($errText) { Write-Host $errText }
        }
        exit $proc.ExitCode
    } finally {
        Remove-Item $OutLog, $ErrLog -Force -ErrorAction SilentlyContinue
    }
} else {
    $proc = Start-Process -FilePath $ElectronExe -ArgumentList $ElectronArgs -WorkingDirectory $DesktopDir -Wait -PassThru
    exit $proc.ExitCode
}
