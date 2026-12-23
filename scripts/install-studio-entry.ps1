<#
.SYNOPSIS
Build the native zero-console Windows launcher "OptiForge Studio.exe" (with custom icon)
and optionally install Desktop & Start Menu shortcuts so OptiForge Studio launches like a native app.
#>
param(
    [switch]$SkipShortcuts
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$LauncherCs = Join-Path $Root 'desktop\launcher.cs'
$IconPath = Join-Path $Root 'desktop\icon.ico'
$OutExe = Join-Path $Root 'OptiForge Studio.exe'

$Csc = Get-ChildItem 'C:\Windows\Microsoft.NET\Framework64\v*\csc.exe' -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $Csc) {
    throw 'Could not locate Windows .NET Framework csc.exe compiler.'
}

$cscArgs = @(
    '/nologo',
    '/optimize+',
    '/target:winexe',
    "/out:$OutExe",
    '/reference:System.Windows.Forms.dll'
)
if (Test-Path $IconPath) {
    $cscArgs += "/win32icon:$IconPath"
}
$cscArgs += $LauncherCs

& $Csc @cscArgs
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $OutExe)) {
    throw 'Failed to compile OptiForge Studio.exe'
}
$kb = [math]::Round((Get-Item $OutExe).Length / 1KB, 1)
Write-Host "[OptiForge] Built native launcher: $OutExe ($kb KB, zero console window)"

if (-not $SkipShortcuts) {
    $WshShell = New-Object -ComObject WScript.Shell
    $targets = @(
        (Join-Path ([Environment]::GetFolderPath('Desktop')) 'OptiForge Studio.lnk'),
        (Join-Path ([Environment]::GetFolderPath('Programs')) 'OptiForge Studio.lnk')
    )
    foreach ($lnkPath in $targets) {
        try {
            $sc = $WshShell.CreateShortcut($lnkPath)
            $sc.TargetPath = $OutExe
            $sc.WorkingDirectory = $Root
            $sc.Description = 'OptiForge Studio — AI-Native Optical Engineering Studio'
            if (Test-Path $IconPath) { $sc.IconLocation = "$IconPath,0" }
            $sc.Save()
            Write-Host "[OptiForge] Installed shortcut: $lnkPath"
        } catch {
            Write-Warning "Could not create shortcut at ${lnkPath}: $_"
        }
    }
}
