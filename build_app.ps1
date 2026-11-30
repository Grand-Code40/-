param([string]$BuildTemp)
$ErrorActionPreference='Stop'
$appRoot='D:\DrawingAI_runs\transcriber-app-2026-11-01'
$appDir=Join-Path $appRoot 'app'
$python='C:\Users\pavel_f8y7ysk\AppData\Local\Programs\Python\Python311\pythonw.exe'
$compiler='C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Python 3.11 is not installed.' }
if (-not (Test-Path -LiteralPath $compiler)) { throw 'Windows C# compiler is not available.' }
foreach ($folder in @($appDir,(Join-Path $appRoot 'temp'),(Join-Path $appRoot 'results'),(Join-Path $appRoot 'Транскрипции'),(Join-Path $appRoot 'reports'))) {
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
}
$buildScratch = if ($BuildTemp) { [IO.Path]::GetFullPath($BuildTemp) } else { Join-Path $appRoot 'temp' }
if (-not $buildScratch.StartsWith('D:\DrawingAI_runs\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Build temporary files must stay inside D:\DrawingAI_runs.'
}
New-Item -ItemType Directory -Path $buildScratch -Force | Out-Null
$env:TEMP=$buildScratch
$env:TMP=$env:TEMP
& ($python -replace 'pythonw.exe$','python.exe') -B (Join-Path $PSScriptRoot 'tools\prepare_fonts.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the application font.' }
& ($python -replace 'pythonw.exe$','python.exe') -B (Join-Path $PSScriptRoot 'tools\install_gigaam.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the verified GigaAM runtime.' }
& ($python -replace 'pythonw.exe$','python.exe') -B (Join-Path $PSScriptRoot 'tools\setup_vad.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the offline speech activity model.' }
& ($python -replace 'pythonw.exe$','python.exe') -B (Join-Path $PSScriptRoot 'tools\setup_english.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare offline English transcription.' }
& ($python -replace 'pythonw.exe$','python.exe') -B (Join-Path $PSScriptRoot 'tools\setup_youtube.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the YouTube downloader.' }
& ($python -replace 'pythonw.exe$','python.exe') -B (Join-Path $PSScriptRoot 'tools\setup_coach.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the live meeting assistant.' }
foreach ($filename in @('app.py','processing_progress.py','progress_window.py','speech_activity.py','gigaam_asr.py','youtube_input.py','pipeline.py','privacy.py','worker.py','windows_job.py','process_bootstrap.py','transcribe.py','text_output.py','result_exports.py','preferences.py','recorder.py','google_auth.py','drive_api.py','diarization.py','session_store.py','meeting_flow.py','APP-README.txt')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $filename) -Destination (Join-Path $appDir $filename) -Force
}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'whisper_asr.py') -Destination (Join-Path $appDir 'whisper_asr.py') -Force
foreach ($filename in @('coach_types.py','coach_state.py','coach_budget.py','coach_context.py','coach_backend.py','coach_knowledge.py','coach_store.py','live_privacy.py','live_audio.py','live_worker.py','live_workers.py','live_coach.py','coach_runtime.py','coach_services.py','coach_overlay.py','win32_overlay.py','coach_window.py')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $filename) -Destination (Join-Path $appDir $filename) -Force
}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'ui_controls.py') -Destination (Join-Path $appDir 'ui_controls.py') -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'home_view.py') -Destination (Join-Path $appDir 'home_view.py') -Force
$coachingAssets=Join-Path $appDir 'assets\coaching'
New-Item -ItemType Directory -Path $coachingAssets -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'assets\coaching\mom_test.ru.json') -Destination $coachingAssets -Force
$appTools=Join-Path $appDir 'tools'
New-Item -ItemType Directory -Path $appTools -Force | Out-Null
foreach ($filename in @('setup_recorder.ps1','setup_vad.py','setup_youtube.py','setup_coach.py')) {
    $source=Join-Path (Join-Path $PSScriptRoot 'tools') $filename
    if (Test-Path -LiteralPath $source) { Copy-Item -LiteralPath $source -Destination (Join-Path $appTools $filename) -Force }
}
foreach ($relative in @('drive_sync.py','tools\setup_drive.ps1')) {
    $obsolete=Join-Path $appDir $relative
    if (Test-Path -LiteralPath $obsolete -PathType Leaf) { Remove-Item -LiteralPath $obsolete }
}
[System.IO.File]::WriteAllText((Join-Path $appDir 'python-path.txt'),$python)
Add-Type -AssemblyName System.Drawing
$bitmap=New-Object System.Drawing.Bitmap 64,64
$graphics=[System.Drawing.Graphics]::FromImage($bitmap)
$graphics.Clear([System.Drawing.Color]::FromArgb(16,20,25))
$brush=New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::White)
foreach ($row in @(17,29,41)) { $graphics.FillRectangle($brush,14,$row,36,5) }
$icon=[System.Drawing.Icon]::FromHandle($bitmap.GetHicon())
$iconPath=Join-Path $appDir 'app.ico'
$stream=[System.IO.File]::Create($iconPath)
$icon.Save($stream)
$stream.Dispose(); $icon.Dispose(); $brush.Dispose(); $graphics.Dispose(); $bitmap.Dispose()
$exe=Join-Path $appDir 'Транскрипция.exe'
& $compiler /nologo /target:winexe /optimize+ /codepage:65001 '/reference:System.Windows.Forms.dll' ('/win32icon:'+$iconPath) ('/out:'+$exe) (Join-Path $PSScriptRoot 'Launcher.cs')
if ($LASTEXITCODE -ne 0) { throw 'Could not build launcher.' }
$shell=New-Object -ComObject WScript.Shell
$desktop=[Environment]::GetFolderPath('Desktop')
$shortcutPath=Join-Path $desktop 'Транскрипция.lnk'
$shortcut=$shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath=$exe
$shortcut.WorkingDirectory=$appDir
$shortcut.IconLocation=$iconPath
$shortcut.Description='Запись встречи, транскрипция и обезличивание; Google Диск по кнопке'
$shortcut.Save()
$oldExe=Join-Path $appDir 'Локальная расшифровка.exe'
$oldShortcutPath=Join-Path $desktop 'Локальная расшифровка.lnk'
if (Test-Path -LiteralPath $oldShortcutPath) {
    $oldShortcut=$shell.CreateShortcut($oldShortcutPath)
    if ($oldShortcut.TargetPath -eq $oldExe) {
        Remove-Item -LiteralPath $oldShortcutPath
    }
}
if (Test-Path -LiteralPath $oldExe) { Remove-Item -LiteralPath $oldExe }
Write-Output "Application: $exe"
Write-Output "Shortcut: $shortcutPath"
