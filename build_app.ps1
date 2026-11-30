param([string]$BuildTemp, [string]$RunsRoot)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'tools\setup_python.ps1')

if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw 'Run Setup.cmd on Windows 10 22H2 or Windows 11 using x64 PowerShell.'
}
if (-not (Get-Command curl.exe -ErrorAction SilentlyContinue) -or
    -not (Get-Command tar.exe -ErrorAction SilentlyContinue)) {
    throw 'The Windows curl.exe and tar.exe tools are required. Update Windows and run Setup.cmd again.'
}
if (-not $RunsRoot) { $RunsRoot = $env:TRANSCRIBE_RUNS_ROOT }
if (-not $RunsRoot) {
    $RunsRoot = if (Test-Path -LiteralPath 'D:\DrawingAI_runs' -PathType Container) {
        'D:\DrawingAI_runs'
    } else {
        Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Transcription'
    }
}
$RunsRoot = [IO.Path]::GetFullPath($RunsRoot)
$appRoot = Join-Path $RunsRoot 'transcriber-app-2026-11-01'
$appDir = Join-Path $appRoot 'app'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw 'Windows C# compiler is not available.' }

$scratchParent = if ($BuildTemp) { [IO.Path]::GetFullPath($BuildTemp) } else { Join-Path $appRoot 'temp' }
$buildScratch = Join-Path $scratchParent ('setup-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $RunsRoot -Force | Out-Null
try {
    $setupLock = [IO.File]::Open((Join-Path $RunsRoot 'transcriber-setup.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
} catch [IO.IOException] {
    throw "Could not lock the installation. Close other Setup windows and check access to $RunsRoot."
}

$savedEnvironment = @{}
foreach ($name in @('TRANSCRIBE_RUNS_ROOT', 'TEMP', 'TMP', 'PYTHONUTF8', 'PYTHONDONTWRITEBYTECODE')) {
    $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name)
}
try {
    New-Item -ItemType Directory -Path $buildScratch -Force | Out-Null
    $env:TRANSCRIBE_RUNS_ROOT = $RunsRoot
    $env:TEMP = $buildScratch
    $env:TMP = $buildScratch
    $env:PYTHONUTF8 = '1'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    Write-Host "Installing in $RunsRoot"

    Initialize-TranscriberVCRuntime $buildScratch
    $python = Initialize-TranscriberPython $RunsRoot $buildScratch
    $pythonGui = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
    $steps = @('setup_core.py', 'setup_vad.py', 'prepare_fonts.py', 'setup_diarization.py',
               'setup_youtube.py', 'setup_coach.py', 'setup_english.py')
    foreach ($step in $steps) {
        Write-Host "Preparing $step"
        & $python -B (Join-Path $PSScriptRoot "tools\$step")
        if ($LASTEXITCODE -ne 0) {
            throw "Installation failed at $step. Run Setup.cmd again after fixing the error above."
        }
    }

    foreach ($folder in @($appDir, (Join-Path $appRoot 'temp'), (Join-Path $appRoot 'results'),
                         (Join-Path $appRoot 'Транскрипции'), (Join-Path $appRoot 'reports'))) {
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
    }
    $obsolete = @('drive_sync.py')
    Get-ChildItem -LiteralPath $PSScriptRoot -File -Filter '*.py' |
        Where-Object Name -NotIn $obsolete | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $appDir $_.Name) -Force
        }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'APP-README.txt') -Destination $appDir -Force
    $coachingAssets = Join-Path $appDir 'assets\coaching'
    New-Item -ItemType Directory -Path $coachingAssets -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'assets\coaching\mom_test.ru.json') -Destination $coachingAssets -Force
    $appTools = Join-Path $appDir 'tools'
    New-Item -ItemType Directory -Path $appTools -Force | Out-Null
    foreach ($filename in @('setup_recorder.ps1', 'setup_vad.py', 'setup_youtube.py', 'setup_artifacts.py',
                           'setup_coach.py')) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot "tools\$filename") -Destination $appTools -Force
    }
    [IO.File]::WriteAllText((Join-Path $appDir 'python-path.txt'), $pythonGui)
    & $python -B (Join-Path $appDir 'app.py') --help | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'The installed application failed its startup check.' }

    Add-Type -AssemblyName System.Drawing
    $bitmap = New-Object System.Drawing.Bitmap 64,64
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    $graphics.Clear([System.Drawing.Color]::FromArgb(16,20,25))
    $brush = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::White)
    foreach ($row in @(17,29,41)) { $graphics.FillRectangle($brush,14,$row,36,5) }
    $icon = [System.Drawing.Icon]::FromHandle($bitmap.GetHicon())
    $iconPath = Join-Path $appDir 'app.ico'
    $stream = [IO.File]::Create($iconPath)
    try { $icon.Save($stream) } finally {
        $stream.Dispose()
        $icon.Dispose()
        $brush.Dispose()
        $graphics.Dispose()
        $bitmap.Dispose()
    }

    $exe = Join-Path $appDir 'Транскрипция.exe'
    $stagedExe = Join-Path $buildScratch 'Transcription.exe'
    & $compiler /nologo /target:winexe /optimize+ /codepage:65001 '/reference:System.Windows.Forms.dll' ("/win32icon:$iconPath") ("/out:$stagedExe") (Join-Path $PSScriptRoot 'Launcher.cs')
    if ($LASTEXITCODE -ne 0) { throw 'Could not build launcher.' }
    Copy-Item -LiteralPath $stagedExe -Destination $exe -Force

    $shell = New-Object -ComObject WScript.Shell
    $desktop = [Environment]::GetFolderPath('DesktopDirectory')
    $shortcutPath = Join-Path $desktop 'Транскрипция.lnk'
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $exe
    $shortcut.WorkingDirectory = $appDir
    $shortcut.IconLocation = $iconPath
    $shortcut.Description = 'Запись встречи, транскрипция и обезличивание'
    $shortcut.Save()

    Write-Output "Application: $exe"
    Write-Output "Shortcut: $shortcutPath"
} finally {
    $setupLock.Dispose()
    foreach ($name in $savedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name])
    }
    $resolvedScratch = [IO.Path]::GetFullPath($buildScratch)
    if ((Split-Path -Parent $resolvedScratch).TrimEnd('\') -eq [IO.Path]::GetFullPath($scratchParent).TrimEnd('\') -and
        (Split-Path -Leaf $resolvedScratch) -match '^setup-[a-f0-9]{32}$' -and
        (Test-Path -LiteralPath $resolvedScratch -PathType Container)) {
        $bytes = (Get-ChildItem -LiteralPath $resolvedScratch -File -Recurse -Force | Measure-Object -Property Length -Sum).Sum
        Remove-Item -LiteralPath $resolvedScratch -Recurse -Force
        Write-Host ("Temporary setup files removed: {0:N1} MiB" -f ($bytes / 1MB))
    }
}
