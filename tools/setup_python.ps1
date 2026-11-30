function Initialize-TranscriberVCRuntime([string]$Scratch) {
    $system = Join-Path $env:WINDIR 'System32'
    $required = @('msvcp140.dll', 'msvcp140_1.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'vcruntime140_threads.dll')
    $missing = $required | Where-Object { -not (Test-Path -LiteralPath (Join-Path $system $_) -PathType Leaf) }
    if (-not $missing) { return }

    $installer = Join-Path $Scratch 'vc_redist.x64.exe'
    Write-Host 'Installing Microsoft Visual C++ Runtime for Windows x64...'
    & curl.exe --fail --location --silent --show-error --proto '=https' --proto-redir '=https' --retry 3 --connect-timeout 20 --output $installer 'https://aka.ms/vc14/vc_redist.x64.exe'
    if ($LASTEXITCODE -ne 0) { throw 'Could not download the Microsoft Visual C++ Runtime.' }
    $signature = Get-AuthenticodeSignature -LiteralPath $installer
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'CN=Microsoft Corporation(?:,|$)') {
        throw 'The Visual C++ Runtime installer could not be verified as signed by Microsoft.'
    }
    $process = Start-Process -FilePath $installer -ArgumentList '/install', '/quiet', '/norestart' -Wait -PassThru -WindowStyle Hidden
    if ($process.ExitCode -notin @(0, 3010, 1638)) {
        throw "Microsoft Visual C++ Runtime installation failed: $($process.ExitCode)."
    }
    $missing = $required | Where-Object { -not (Test-Path -LiteralPath (Join-Path $system $_) -PathType Leaf) }
    if ($missing) {
        throw 'Microsoft Visual C++ Runtime is still unavailable. Restart Windows and run Setup.cmd again.'
    }
}

function Initialize-TranscriberPython([string]$RunsRoot, [string]$Scratch) {
    $workerRoot = Join-Path $RunsRoot 'pii-comparison-2026-11-01\.venv'
    $worker = Join-Path $workerRoot 'Scripts\python.exe'
    $workerGui = Join-Path $workerRoot 'Scripts\pythonw.exe'
    if ((Test-Path -LiteralPath $worker) -and (Test-Path -LiteralPath $workerGui)) {
        $savedPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            & $worker -B -c 'import pip, sys, tkinter; sys.exit(sys.version_info[:2] != (3, 11) or sys.maxsize < 2**32)' 2>$null
            if ($LASTEXITCODE -eq 0) { return $worker }
        } finally {
            $ErrorActionPreference = $savedPreference
        }
    }

    $managed = Join-Path $RunsRoot 'transcriber-python-3.11.18'
    $base = Join-Path $managed 'python.exe'
    if (-not (Test-Path -LiteralPath $base)) {
        $name = 'cpython-3.11.18+20261124-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'
        $url = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261124/' + $name
        $digest = 'ae1f5a86e700982f23eefec97fd71622a5719b5b7b952c0a43bad94c63a47825'
        $archive = Join-Path $Scratch $name
        $unpack = Join-Path $Scratch 'python-unpack'
        Write-Host 'Downloading Python 3.11 for Windows x64...'
        & curl.exe --fail --location --silent --show-error --proto '=https' --proto-redir '=https' --retry 3 --connect-timeout 20 --speed-time 60 --speed-limit 1024 --output $archive $url
        if ($LASTEXITCODE -ne 0) { throw 'Could not download Python from GitHub.' }
        if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $digest) {
            throw 'Python download failed SHA-256 verification.'
        }
        New-Item -ItemType Directory -Path $unpack | Out-Null
        & tar.exe -xzf $archive -C $unpack
        if ($LASTEXITCODE -ne 0) { throw 'Could not extract Python.' }
        Move-Item -LiteralPath (Join-Path $unpack 'python') -Destination $managed
    }
    & $base -B -m venv $workerRoot
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }
    & $worker -B -c 'import pip, tkinter'
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $workerGui)) {
        throw 'Python environment is missing pip or Tk.'
    }
    return $worker
}
