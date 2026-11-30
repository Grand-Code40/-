param(
    [string]$AppRoot,
    [string]$ObsSource = (Join-Path $env:ProgramFiles 'obs-studio'),
    [string]$Python
)
$ErrorActionPreference = 'Stop'
$runsRoot = $env:TRANSCRIBE_RUNS_ROOT
if (-not $runsRoot) {
    $scriptParent = Split-Path -Parent $PSScriptRoot
    if ((Split-Path -Leaf $scriptParent) -eq 'app' -and
        (Test-Path -LiteralPath (Join-Path $scriptParent 'python-path.txt'))) {
        $runsRoot = [IO.Path]::GetFullPath((Join-Path $scriptParent '..\..'))
    } elseif (Test-Path -LiteralPath 'D:\DrawingAI_runs' -PathType Container) {
        $runsRoot = 'D:\DrawingAI_runs'
    } else {
        $runsRoot = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Transcription'
    }
}
if (-not $AppRoot) { $AppRoot = Join-Path $runsRoot 'transcriber-app-2026-11-01' }
if (-not $Python) { $Python = Join-Path $runsRoot 'pii-comparison-2026-11-01\.venv\Scripts\python.exe' }
$appPath = [IO.Path]::GetFullPath($AppRoot).TrimEnd('\')
if (-not $appPath.StartsWith(([IO.Path]::GetFullPath($runsRoot).TrimEnd('\') + '\'), [StringComparison]::OrdinalIgnoreCase)) {
    throw "Recorder runtime and temporary files must be under $runsRoot."
}
$sourcePath = [IO.Path]::GetFullPath($ObsSource).TrimEnd('\')
$sourceExe = Join-Path $sourcePath 'bin\64bit\obs64.exe'
if (-not (Test-Path -LiteralPath $sourceExe)) {
    throw 'Install OBS Studio 31 or newer first, then rerun tools\setup_recorder.ps1.'
}
if (-not (Test-Path -LiteralPath $Python)) { throw 'Run Setup.cmd to prepare the Python environment.' }
$recorderPath = Join-Path $appPath 'recorder'
$runtimePath = Join-Path $recorderPath 'obs-portable'
$depsPath = Join-Path $recorderPath 'deps'
$tempPath = Join-Path $appPath 'temp\recorder-setup'
foreach ($folder in @($recorderPath, $tempPath)) {
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
}
$ownerPath = Join-Path $recorderPath 'owner.lock'
$lease = [IO.File]::Open($ownerPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::ReadWrite)
try {
    if ($lease.Length -eq 0) { $lease.WriteByte(48); $lease.Flush() }
    $lease.Lock(0, 1)
} catch {
    $lease.Dispose()
    throw 'The recorder is in use. Stop recording and close the transcription app before installation.'
}
$savedTemp = $env:TEMP
$savedTmp = $env:TMP
try {
    if ((Test-Path -LiteralPath $runtimePath) -and -not (Test-Path -LiteralPath (Join-Path $runtimePath 'transcriber-runtime.txt'))) {
        throw 'The destination is not an owned transcription runtime; it will not be modified.'
    }
    New-Item -ItemType Directory -Path $runtimePath -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $runtimePath 'transcriber-runtime.txt'), 'Dedicated portable OBS runtime for the local transcriber.')
    foreach ($folder in @('bin', 'data', 'obs-plugins')) {
        Copy-Item -LiteralPath (Join-Path $sourcePath $folder) -Destination $runtimePath -Recurse -Force
    }
    [IO.File]::WriteAllText((Join-Path $runtimePath 'portable_mode.txt'), '')
    $env:TEMP = $tempPath
    $env:TMP = $tempPath
    & $Python -B -m pip install --disable-pip-version-check --no-cache-dir --no-compile --no-deps --upgrade --target $depsPath 'websocket-client==1.8.0'
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the small local OBS connection dependency.' }
    Write-Output ('Portable recorder installed: ' + $runtimePath)
    Write-Output 'No capture was started. Existing OBS profiles and scenes were not accessed.'
} finally {
    $env:TEMP = $savedTemp
    $env:TMP = $savedTmp
    $lease.Unlock(0, 1)
    $lease.Dispose()
}
