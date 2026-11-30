$ErrorActionPreference = 'Stop'
# Rebuild this machine's already installed offline program with the selected model.
& (Join-Path $PSScriptRoot 'build_app.ps1')
if ($LASTEXITCODE -ne 0) { throw 'Could not rebuild the installed program.' }
Write-Host 'Ready. Open the desktop shortcut: Транскрипция.'
