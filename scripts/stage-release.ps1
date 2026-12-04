<#
.SYNOPSIS
Stage clean, IP-safe public release directories for OptiForge's dual editions
(OptiForge Studio Desktop and OptiForge MCP Headless Server) using an explicit allowlist.

.DESCRIPTION
Enforces OptiForge AGENTS.md public-release hygiene:
- Strictly copies ONLY allowlisted runtime code, compiled frontend, desktop shell, and docs.
- Never includes output/, .venv/, node_modules/, .git/, .mcp.json, secrets, or scratch scripts.
- Defaults output outside the repository under %TEMP%\optiforge-releases.
#>
param(
    [ValidateSet('studio', 'mcp', 'all')]
    [string]$Edition = 'all',
    [string]$OutDir = (Join-Path ([System.IO.Path]::GetTempPath()) 'optiforge-releases'),
    [switch]$RebuildFrontend
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot

$SharedCoreDirs = @('core', 'domain', 'tools')
$SharedRootFiles = @(
    'LICENSE',
    'README.md',
    'README.zh-CN.md',
    'requirements.txt',
    'server.py',
    'mcp_bridge.py',
    'connect_agent.py'
)

$StudioExtraDirs = @('workbench_v2', 'assets', 'docs', 'scripts')
$StudioExtraRootFiles = @(
    'AGENTS.md',
    'GEMINI.md',
    'CLAUDE.md',
    'workbench.py',
    'workbench_v2.py',
    'start-desktop.ps1',
    'start-desktop.bat',
    'start-desktop-demo.bat',
    'start-workbench.ps1',
    'get-workbench-window.ps1'
)

$ExcludedSubdirNames = @('__pycache__', '.pytest_cache', 'node_modules', '.git', '.venv', 'output', 'scratch')
$ForbiddenExtensions = @('.zmx', '.zos', '.step', '.stp', '.sldprt', '.sldasm', '.dxf', '.sqlite3', '.env')

function Copy-CleanTree {
    param([string]$SourceDir, [string]$DestDir)
    if (-not (Test-Path $SourceDir)) { return }
    New-Item -ItemType Directory -Force -Path $DestDir | Out-Null
    foreach ($item in Get-ChildItem -LiteralPath $SourceDir -Force) {
        if ($item.PSIsContainer) {
            if ($ExcludedSubdirNames -contains $item.Name) { continue }
            Copy-CleanTree -SourceDir $item.FullName -DestDir (Join-Path $DestDir $item.Name)
        } else {
            if ($item.Extension -in @('.pyc', '.pyo', '.log', '.tmp')) { continue }
            Copy-Item -LiteralPath $item.FullName -Destination (Join-Path $DestDir $item.Name) -Force
        }
    }
}

function Stage-OneEdition {
    param([string]$Name)
    $Target = Join-Path $OutDir ("optiforge-" + $Name)
    if (Test-Path $Target) {
        Remove-Item -LiteralPath $Target -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $Target | Out-Null

    foreach ($dir in $SharedCoreDirs) {
        Copy-CleanTree -SourceDir (Join-Path $Root $dir) -DestDir (Join-Path $Target $dir)
    }
    foreach ($f in $SharedRootFiles) {
        $src = Join-Path $Root $f
        if (Test-Path $src) {
            Copy-Item -LiteralPath $src -Destination (Join-Path $Target $f) -Force
        }
    }

    if ($Name -eq 'studio') {
        $DistDir = Join-Path $Root 'frontend\dist'
        if ($RebuildFrontend -or -not (Test-Path (Join-Path $DistDir 'index.html'))) {
            Write-Host '[OptiForge Stage] Building frontend/dist...'
            & npm --prefix (Join-Path $Root 'frontend') run build
            if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed during release staging.' }
        }
        foreach ($dir in $StudioExtraDirs) {
            Copy-CleanTree -SourceDir (Join-Path $Root $dir) -DestDir (Join-Path $Target $dir)
        }
        Copy-CleanTree -SourceDir (Join-Path $Root 'desktop') -DestDir (Join-Path $Target 'desktop')
        Copy-CleanTree -SourceDir $DistDir -DestDir (Join-Path $Target 'frontend\dist')
        if (Test-Path (Join-Path $Root 'frontend\package.json')) {
            Copy-Item -LiteralPath (Join-Path $Root 'frontend\package.json') -Destination (Join-Path $Target 'frontend\package.json') -Force
        }
        foreach ($f in $StudioExtraRootFiles) {
            $src = Join-Path $Root $f
            if (Test-Path $src) {
                Copy-Item -LiteralPath $src -Destination (Join-Path $Target $f) -Force
            }
        }
        # Also bundle tests/demo_optics.py & workbench_v2 runtime dependencies cleanly
        $TestsOut = Join-Path $Target 'tests'
        New-Item -ItemType Directory -Force -Path $TestsOut | Out-Null
        Copy-Item -LiteralPath (Join-Path $Root 'tests\demo_optics.py') -Destination (Join-Path $TestsOut 'demo_optics.py') -Force
    }

    # Public hygiene audit on staged output
    $leaks = Get-ChildItem -LiteralPath $Target -Recurse -File -Force | Where-Object {
        ($ForbiddenExtensions -contains $_.Extension.ToLowerInvariant()) -or
        ($_.Name -eq '.mcp.json') -or
        ($_.FullName -match '[\\/](output|node_modules|\.venv)[\\/]')
    }
    if ($leaks) {
        $paths = ($leaks | Select-Object -ExpandProperty FullName) -join "`n  "
        throw "Hygiene check failed for edition '$Name':`n  $paths"
    }

    $allFiles = Get-ChildItem -LiteralPath $Target -Recurse -File
    $totalBytes = ($allFiles | Measure-Object -Property Length -Sum).Sum
    Write-Host ("[OptiForge Stage] Edition '{0}' ready at {1} ({2} files, {3:N2} MB, 0 hygiene issues)" -f $Name, $Target, $allFiles.Count, ($totalBytes / 1MB))
}

if ($Edition -eq 'all') {
    Stage-OneEdition -Name 'studio'
    Stage-OneEdition -Name 'mcp'
} else {
    Stage-OneEdition -Name $Edition
}
