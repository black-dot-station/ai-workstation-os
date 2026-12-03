<#
.SYNOPSIS
    Builds the download for AI Workstation OS, an unofficial derivative of AtlasOS: the Atlas package, the local
    AI suite and Start-Here.cmd in one folder (and a .zip of it).
.DESCRIPTION
    The folder is what a user unpacks on a fresh Windows:
        Start-Here.cmd                         runs aisuite\windows\start.ps1
        Atlas-v0.6.2-ai-workstation.atlaspkg   the package (built here with Build-Package.ps1)
        aisuite\                               the AI suite source (no .venv; setup builds it)
        LICENSE, NOTICE.txt                    GPL-3.0 and what this build changes
    AtlasManager.exe isn't included unless -ManagerPath is given: start.ps1 downloads the
    official Atlas Manager 0.6.2 and checks its SHA-256.
.PARAMETER SuitePath
    The ai-suite folder. Default: ai-suite in the repository, else ai-suite beside it.
.PARAMETER OutputPath
    Where the folder and the zip go. Default: dist in the repository.
.PARAMETER Name
    The folder and zip name.
.PARAMETER ManagerPath
    An AtlasManager.exe to include; it must be the official 0.6.2 (checked by SHA-256).
.PARAMETER NoZip
    Only the folder.
#>
#requires -Version 7.0
param(
    [string]$SuitePath,
    [string]$OutputPath,
    [string]$Name = 'AI-Workstation-OS-0.6.2-unofficial',
    [string]$ManagerPath,
    [switch]$NoZip
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$managerSha256 = '26c1152dafaa5e500fbfc27f0e4305c4ad94c46ab0d847dfb6cb72b9fef35d81'
$packageName = 'Atlas-v0.6.2-ai-workstation'

if (-not $SuitePath) {
    $SuitePath = @((Join-Path $repo 'ai-suite'), (Join-Path (Split-Path -Parent $repo) 'ai-suite')) |
        Where-Object { Test-Path -LiteralPath (Join-Path $_ 'windows/start.ps1') } | Select-Object -First 1
    if (-not $SuitePath) { throw 'ai-suite was not found; pass -SuitePath.' }
}
if (-not $OutputPath) { $OutputPath = Join-Path $repo 'dist' }
$target = Join-Path $OutputPath $Name
if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
New-Item -ItemType Directory -Force -Path $target | Out-Null

# 1. The package, verified by Build-Package.ps1.
& (Join-Path $PSScriptRoot 'Build-Package.ps1') -FileName $packageName -NoExplorer -ReplaceExisting -OutputPath $target
if ($LASTEXITCODE -ne 0) { throw 'The package build failed.' }

# 2. The suite without anything a PC makes for itself.
$suiteTarget = Join-Path $target 'aisuite'
$skipDirs = @('.venv', 'lang', '__pycache__', '.pytest_cache', '.ruff_cache')
$source = (Resolve-Path -LiteralPath $SuitePath).Path
Get-ChildItem -LiteralPath $source -Recurse -File -Force | Where-Object {
    $relative = [IO.Path]::GetRelativePath($source, $_.FullName)
    $parts = $relative -split '[\\/]'
    -not ($parts | Where-Object { $skipDirs -contains $_ }) -and $_.Extension -ne '.pyc'
} | ForEach-Object {
    $relative = [IO.Path]::GetRelativePath($source, $_.FullName)
    $destination = Join-Path $suiteTarget $relative
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination) | Out-Null
    Copy-Item -LiteralPath $_.FullName -Destination $destination
}
if (-not (Test-Path -LiteralPath (Join-Path $suiteTarget 'uv.lock'))) { throw 'ai-suite has no uv.lock; run uv lock first.' }

# 3. The entry point, the licence and the notice.
Copy-Item -LiteralPath (Join-Path $suiteTarget 'windows/Start-Here.cmd') -Destination $target
Copy-Item -LiteralPath (Join-Path $repo 'LICENSE') -Destination $target
$notice = Join-Path $repo 'NOTICE-AI-WORKSTATION.txt'
if (Test-Path -LiteralPath $notice) { Copy-Item -LiteralPath $notice -Destination (Join-Path $target 'NOTICE.txt') }

if ($ManagerPath) {
    if ((Get-FileHash -LiteralPath $ManagerPath -Algorithm SHA256).Hash -ne $managerSha256) {
        throw "$ManagerPath is not the official Atlas Manager 0.6.2."
    }
    Copy-Item -LiteralPath $ManagerPath -Destination (Join-Path $target 'AtlasManager.exe')
}

if (-not $NoZip) {
    $zip = Join-Path $OutputPath "$Name.zip"
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    Compress-Archive -Path (Join-Path $target '*') -DestinationPath $zip
    $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLower()
    Set-Content -LiteralPath "$zip.sha256" -Value "$hash  $Name.zip" -NoNewline
    Write-Host "Built $zip ($hash)"
}
Write-Host "Built $target"
