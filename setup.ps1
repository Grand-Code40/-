param([string]$BuildTemp, [string]$RunsRoot)
$ErrorActionPreference = 'Stop'
try {
    & (Join-Path $PSScriptRoot 'build_app.ps1') @PSBoundParameters
    Write-Host 'Ready. Open the new desktop shortcut.'
    exit 0
} catch {
    Write-Error $_ -ErrorAction Continue
    exit 1
}
